"""JobManager: single-slot supervisor of job subprocesses with SSE replay buffers."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import signal
from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from src.core.config import Settings, write_atomic
from src.core.errors import NotFoundError, ValidationError
from src.schemas.common import BatchStatus
from src.schemas.llm import LlmSelection
from src.services.evaluation.batch import new_job_id
from src.services.evaluation.jobs.base import FINISHED, JobConflictError, JobKind, _Job
from src.services.evaluation.jobs.batch import BatchJobKind
from src.services.evaluation.jobs.calibration import CalibrationJobKind
from src.services.evaluation.jobs.training import TrainingJobKind
from src.services.llm.providers import selection_env

logger = logging.getLogger(__name__)

DEFAULT_POLL_INTERVAL_S = 0.25
DEFAULT_KILL_GRACE_S = 5.0

# (job_id, spec_file, events_file) -> argv of the job process (never run through a shell)
CommandFactory = Callable[[str, Path, Path], Sequence[str]]
# Current LLM selection at spawn time (None: the subprocess resolves its own).
SelectionProvider = Callable[[], LlmSelection | None]

JOB_KINDS: dict[str, JobKind] = {
    kind.name: kind for kind in (BatchJobKind(), TrainingJobKind(), CalibrationJobKind())
}


class JobManager:
    """Single-slot job subprocess supervisor (all kinds) with SSE replay buffers."""

    def __init__(
        self,
        settings: Settings,
        *,
        kinds: Mapping[str, JobKind] | None = None,
        command_factory: CommandFactory | None = None,
        command_factories: Mapping[str, CommandFactory] | None = None,
        poll_interval_s: float = DEFAULT_POLL_INTERVAL_S,
        kill_grace_s: float = DEFAULT_KILL_GRACE_S,
        cwd: Path | None = None,
        llm_selection: SelectionProvider | None = None,
    ) -> None:
        self._settings = settings
        self._kinds = dict(kinds if kinds is not None else JOB_KINDS)
        self._command_factory = command_factory
        self._command_factories = dict(command_factories or {})
        self._llm_selection = llm_selection
        self._poll_interval_s = poll_interval_s
        self._kill_grace_s = kill_grace_s
        self._cwd = cwd
        self._jobs: dict[tuple[str, str], _Job] = {}
        self._active: _Job | None = None
        self._tasks: set[asyncio.Task[None]] = set()
        self._start_lock = asyncio.Lock()

    # --- lookup ------------------------------------------------------------------------

    def _kind(self, name: str) -> JobKind:
        kind = self._kinds.get(name)
        if kind is None:
            raise ValidationError(f"Unknown job kind: {name!r}")
        return kind

    def _kind_for_spec(self, spec: BaseModel) -> JobKind:
        for kind in self._kinds.values():
            if isinstance(spec, kind.spec_type):
                return kind
        raise ValidationError(f"No job kind accepts {type(spec).__name__}")

    @property
    def active_job_id(self) -> str | None:
        job = self._active
        return job.job_id if job is not None and not job.done else None

    @property
    def active_kind(self) -> str | None:
        job = self._active
        return job.kind.name if job is not None and not job.done else None

    def _argv(self, kind: JobKind, job_id: str, spec_file: Path, events_file: Path) -> list[str]:
        factory = self._command_factories.get(kind.name) or self._command_factory
        if factory is None:
            return kind.default_command(job_id, spec_file, events_file)
        return list(factory(job_id, spec_file, events_file))

    def _child_env(self) -> dict[str, str] | None:
        """Inherited environment plus EVOSKILL_LLM_* for the API's current LLM selection."""
        selection = self._llm_selection() if self._llm_selection is not None else None
        if selection is None:
            return None
        return {**os.environ, **selection_env(selection)}

    # --- lifecycle ---------------------------------------------------------------------

    async def start(self, spec: BaseModel) -> str:
        """Spawn the job process for an already-validated spec and return its job id."""
        kind = self._kind_for_spec(spec)
        async with self._start_lock:
            if self.active_job_id is not None:
                raise JobConflictError(
                    f"{self.active_kind} job {self.active_job_id} is still running"
                )
            job_id = new_job_id()
            job = _Job(job_id=job_id, kind=kind, spec=spec, started_at=datetime.now(UTC))
            spec_file = kind.spec_path(self._settings, job_id)
            events_file = kind.events_path(self._settings, job_id)
            write_atomic(spec_file, spec.model_dump_json(indent=2).encode("utf-8"))
            events_file.unlink(missing_ok=True)
            kind.write_report(
                kind.report_path(self._settings, job_id),
                kind.running_report(job_id, spec, job.started_at),
            )
            argv = self._argv(kind, job_id, spec_file, events_file)
            log_file = kind.log_path(self._settings, job_id).open("ab")
            try:
                job.process = await asyncio.create_subprocess_exec(
                    *argv,
                    stdin=asyncio.subprocess.DEVNULL,
                    stdout=log_file,
                    stderr=log_file,
                    start_new_session=True,  # own process group: cancel kills its children too
                    cwd=self._cwd,
                    env=self._child_env(),
                )
            finally:
                log_file.close()
            self._jobs[(kind.name, job_id)] = job
            self._active = job
            task = asyncio.create_task(self._supervise(job, events_file))
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)
            logger.info("Started %s job %s (pid %s): %s", kind.name, job_id, job.process.pid, argv)
            return job_id

    async def _publish(self, job: _Job, event: Any) -> None:
        job.events.append(event)
        async with job.cond:
            job.cond.notify_all()

    async def _drain(self, job: _Job, events_file: Path, offset: int) -> int:
        """Publish every complete JSONL line past offset; return the new offset."""
        try:
            with events_file.open("rb") as fh:
                fh.seek(offset)
                chunk = fh.read()
        except FileNotFoundError:
            return offset
        end = chunk.rfind(b"\n")
        if end < 0:
            return offset
        for line in chunk[: end + 1].splitlines():
            if not line.strip():
                continue
            try:
                event = job.kind.parse_event(line)
            except ValueError as exc:
                logger.warning("Ignoring malformed event line for %s: %s", job.job_id, exc)
                continue
            await self._publish(job, job.kind.rebind(event, job.job_id))
        return offset + end + 1

    async def _supervise(self, job: _Job, events_file: Path) -> None:
        assert job.process is not None
        offset = 0
        try:
            wait_task = asyncio.create_task(job.process.wait())
            while not wait_task.done():
                await asyncio.wait({wait_task}, timeout=self._poll_interval_s)
                offset = await self._drain(job, events_file, offset)
            job.returncode = wait_task.result()
            await self._drain(job, events_file, offset)
            await self._finalize(job)
        except asyncio.CancelledError:
            await self._terminate(job)
            raise
        finally:
            job.done = True
            if self._active is job:
                self._active = None
            async with job.cond:
                job.cond.notify_all()

    async def _finalize(self, job: _Job) -> None:
        """Make sure a terminal report and FINISHED event exist after the process exits."""
        kind = job.kind
        report_path = kind.report_path(self._settings, job.job_id)
        try:
            report: Any | None = kind.read_report(report_path)
        except (NotFoundError, OSError, ValueError):
            report = None
        if report is None or report.status is BatchStatus.RUNNING:
            status = BatchStatus.CANCELLED if job.cancel_requested else BatchStatus.FAILED
            error = (
                None
                if status is BatchStatus.CANCELLED
                else f"{kind.name} process exited with code {job.returncode} without a final report"
            )
            report = kind.terminal_report(job, report, status, error)
            kind.write_report(report_path, report)
        if not any(e.type == FINISHED for e in job.events):
            seq = (job.events[-1].seq + 1) if job.events else 1
            await self._publish(
                job, kind.make_event(job.job_id, seq, kind.finished_payload(report))
            )

    async def _terminate(self, job: _Job) -> None:
        """SIGTERM the whole process group, then SIGKILL it if it outlives the grace period."""
        proc = job.process
        if proc is None or proc.returncode is not None:
            return
        with contextlib.suppress(ProcessLookupError):
            os.killpg(proc.pid, signal.SIGTERM)
        try:
            await asyncio.wait_for(proc.wait(), timeout=self._kill_grace_s)
        except TimeoutError:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(proc.pid, signal.SIGKILL)
            await proc.wait()
        # Grandchildren may still be alive in the group after the leader exits.
        with contextlib.suppress(ProcessLookupError):
            os.killpg(proc.pid, signal.SIGKILL)

    async def cancel(self, job_id: str, kind: str = "batch") -> None:
        job = self._jobs.get((self._kind(kind).name, job_id))
        if job is None:
            raise NotFoundError(f"{kind.capitalize()} not running: {job_id}")
        if job.done:
            raise ValidationError(f"{kind.capitalize()} {job_id} has already finished")
        job.cancel_requested = True
        await self._terminate(job)

    # --- reports and events ------------------------------------------------------------

    def get_report(self, job_id: str, kind: str = "batch") -> Any:
        job_kind = self._kind(kind)
        return job_kind.read_report(job_kind.report_path(self._settings, job_id))

    def list_reports(self, kind: str = "batch") -> list[Any]:
        return self._kind(kind).list_reports(self._settings)

    def _events_from_file(self, job_kind: JobKind, job_id: str) -> list[Any]:
        path = job_kind.events_path(self._settings, job_id)
        if not path.is_file():
            return []
        events: list[Any] = []
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                with contextlib.suppress(ValueError):
                    events.append(job_kind.parse_event(line))
        return events

    async def stream_events(self, job_id: str, kind: str = "batch") -> AsyncIterator[Any]:
        """Replay then follow a live job; for a past job replay its events file."""
        job_kind = self._kind(kind)
        job = self._jobs.get((job_kind.name, job_id))
        if job is None:
            self.get_report(job_id, kind)  # NotFoundError for unknown ids
            for event in self._events_from_file(job_kind, job_id):
                yield event
            return
        cursor = 0
        while True:
            while cursor < len(job.events):
                event = job.events[cursor]
                cursor += 1
                yield event
                if event.type == FINISHED:
                    return
            if job.done:
                return
            async with job.cond:
                while cursor >= len(job.events) and not job.done:
                    await job.cond.wait()

    async def aclose(self) -> None:
        """Stop a running job (its report is finalized as cancelled) and the supervisors."""
        active = self._active
        if active is not None and not active.done:
            active.cancel_requested = True
            await self._terminate(active)
        tasks = list(self._tasks)
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)


def default_batch_command(batch_id: str, spec_file: Path, events_file: Path) -> list[str]:
    return JOB_KINDS["batch"].default_command(batch_id, spec_file, events_file)
