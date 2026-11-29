"""JobManager: runs `python -m src.main <job command> ...` subprocesses and streams their events.

One manager supervises every job kind (batch tests, prompt trainings, score calibrations).
A ``JobKind`` (Strategy, looked up in the ``JOB_KINDS`` registry) describes the subcommand,
its reports directory, and its report/event types. The API process never scores anything
itself (and so never imports torch): it spawns the job command without a shell in its own
process group, tails the JSONL events file it writes, and replays the events to SSE
subscribers. Only one job of any kind runs at a time; cancel terminates the whole process
group (SIGTERM, then SIGKILL after a grace period). Children inherit the API's current LLM
selection.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import signal
import sys
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, ClassVar

from pydantic import BaseModel

from src.core.config import Settings, write_atomic
from src.core.errors import NotFoundError, ValidationError
from src.schemas.batch import BatchEvent, BatchItemResult, BatchReport, BatchSpec, BatchSummary
from src.schemas.calibration import CalibrationReport, CalibrationSpec
from src.schemas.common import BatchEventType, BatchItemStatus, BatchStatus
from src.schemas.llm import LlmSelection
from src.schemas.training import TrainingEvent, TrainingReport, TrainingSpec, TrainingSummary
from src.services.evaluation.batch import (
    NOT_EVALUATED,
    batch_events_path,
    batch_report_path,
    compute_batch_metrics,
    list_reports,
    new_job_id,
    read_report,
    write_report,
)
from src.services.evaluation.calibration import (
    calibration_events_path,
    calibration_finished_payload,
    calibration_report_path,
    list_calibration_reports,
    read_calibration_report,
    write_calibration_report,
)
from src.services.evaluation.prompt_training import (
    list_training_reports,
    read_training_report,
    training_events_path,
    training_finished_payload,
    training_report_path,
    write_training_report,
)
from src.services.llm.providers import selection_env

logger = logging.getLogger(__name__)

DEFAULT_POLL_INTERVAL_S = 0.25
DEFAULT_KILL_GRACE_S = 5.0
FINISHED = BatchEventType.FINISHED.value  # == TrainingEventType.FINISHED

# (job_id, spec_file, events_file) -> argv of the job process (never run through a shell)
CommandFactory = Callable[[str, Path, Path], Sequence[str]]
# Current LLM selection at spawn time (None: the subprocess resolves its own).
SelectionProvider = Callable[[], LlmSelection | None]


class JobConflictError(ValidationError):
    """Raised when a job is started while another one (of any kind) is still running."""


@dataclass
class _Job:
    job_id: str
    kind: JobKind
    spec: BaseModel
    started_at: datetime
    events: list[Any] = field(default_factory=list)
    cond: asyncio.Condition = field(default_factory=asyncio.Condition)
    done: bool = False
    cancel_requested: bool = False
    process: asyncio.subprocess.Process | None = None
    returncode: int | None = None


# --- job kinds (Strategy + Registry) ---------------------------------------------------------


class JobKind(ABC):
    """What one kind of job runs, where its files live, and how its report/events look."""

    name: ClassVar[str]
    command: ClassVar[str]  # src.main subcommand
    id_flag: ClassVar[str]
    spec_type: ClassVar[type[BaseModel]]
    event_type: ClassVar[type[BaseModel]]
    id_field: ClassVar[str]

    @abstractmethod
    def reports_dir(self, settings: Settings) -> Path: ...

    @abstractmethod
    def report_path(self, settings: Settings, job_id: str) -> Path: ...

    @abstractmethod
    def events_path(self, settings: Settings, job_id: str) -> Path: ...

    @abstractmethod
    def read_report(self, path: Path) -> Any: ...

    @abstractmethod
    def write_report(self, path: Path, report: Any) -> None: ...

    @abstractmethod
    def list_reports(self, settings: Settings) -> list[Any]: ...

    @abstractmethod
    def running_report(self, job_id: str, spec: BaseModel, started_at: datetime) -> Any: ...

    @abstractmethod
    def terminal_report(
        self, job: _Job, previous: Any | None, status: BatchStatus, error: str | None
    ) -> Any:
        """Final report for a process that exited without writing one."""

    @abstractmethod
    def finished_payload(self, report: Any) -> dict[str, Any]: ...

    def spec_path(self, settings: Settings, job_id: str) -> Path:
        return self.reports_dir(settings) / f"{job_id}.spec.json"

    def log_path(self, settings: Settings, job_id: str) -> Path:
        return self.reports_dir(settings) / f"{job_id}.log"

    def default_command(self, job_id: str, spec_file: Path, events_file: Path) -> list[str]:
        return [
            sys.executable,
            "-m",
            "src.main",
            self.command,
            "--spec-file",
            str(spec_file),
            "--events-file",
            str(events_file),
            self.id_flag,
            job_id,
        ]

    def parse_event(self, line: bytes | str) -> Any:
        return self.event_type.model_validate_json(line)

    def rebind(self, event: Any, job_id: str) -> Any:
        return event.model_copy(update={self.id_field: job_id})

    def make_event(self, job_id: str, seq: int, payload: dict[str, Any]) -> Any:
        return self.event_type.model_validate(
            {
                self.id_field: job_id,
                "seq": seq,
                "type": FINISHED,
                "payload": payload,
                "ts": datetime.now(UTC),
            }
        )


class BatchJobKind(JobKind):
    name = "batch"
    command = "batch"
    id_flag = "--batch-id"
    spec_type = BatchSpec
    event_type = BatchEvent
    id_field = "batch_id"

    def reports_dir(self, settings: Settings) -> Path:
        return settings.batches_dir

    def report_path(self, settings: Settings, job_id: str) -> Path:
        return batch_report_path(settings, job_id)

    def events_path(self, settings: Settings, job_id: str) -> Path:
        return batch_events_path(settings, job_id)

    def read_report(self, path: Path) -> BatchReport:
        return read_report(path)

    def write_report(self, path: Path, report: Any) -> None:
        write_report(path, report)

    def list_reports(self, settings: Settings) -> list[BatchSummary]:
        return list_reports(settings.batches_dir)

    def running_report(self, job_id: str, spec: BaseModel, started_at: datetime) -> BatchReport:
        assert isinstance(spec, BatchSpec)
        return BatchReport(
            batch_id=job_id, spec=spec, status=BatchStatus.RUNNING, started_at=started_at
        )

    @staticmethod
    def _items_from_events(job: _Job) -> list[BatchItemResult]:
        """Rebuild per-sample results from the streamed events (unfinished ones unscored)."""
        samples: list[dict[str, object]] = []
        results: dict[str, BatchItemResult] = {}
        for event in job.events:
            if event.type is BatchEventType.STARTED:
                samples = list(event.payload.get("samples", []))
            elif event.type is BatchEventType.ITEM:
                item = BatchItemResult.model_validate(event.payload.get("item"))
                results[item.sample_id] = item
        items: list[BatchItemResult] = []
        for sample in samples:
            done = results.pop(str(sample.get("sample_id")), None)
            items.append(
                done
                or BatchItemResult.model_validate(
                    {**sample, "status": BatchItemStatus.UNSCORED, "error": NOT_EVALUATED}
                )
            )
        return [*items, *results.values()]

    def terminal_report(
        self, job: _Job, previous: Any | None, status: BatchStatus, error: str | None
    ) -> BatchReport:
        assert isinstance(job.spec, BatchSpec)
        items = self._items_from_events(job)
        return BatchReport(
            batch_id=job.job_id,
            spec=job.spec,
            status=status,
            started_at=previous.started_at if previous is not None else job.started_at,
            finished_at=datetime.now(UTC),
            patchcore_threshold=previous.patchcore_threshold if previous is not None else None,
            vlm_min_confidence=previous.vlm_min_confidence if previous is not None else None,
            decision_threshold=previous.decision_threshold if previous is not None else None,
            calibration_id=previous.calibration_id if previous is not None else None,
            references=previous.references if previous is not None else [],
            items=items,
            metrics=compute_batch_metrics(items),
            error=error,
        )

    def finished_payload(self, report: Any) -> dict[str, Any]:
        return {
            "status": report.status.value,
            "error": report.error,
            "metrics": report.metrics.model_dump(mode="json") if report.metrics else None,
        }


class TrainingJobKind(JobKind):
    name = "training"
    command = "train-prompt"
    id_flag = "--training-id"
    spec_type = TrainingSpec
    event_type = TrainingEvent
    id_field = "training_id"

    def reports_dir(self, settings: Settings) -> Path:
        return settings.trainings_dir

    def report_path(self, settings: Settings, job_id: str) -> Path:
        return training_report_path(settings, job_id)

    def events_path(self, settings: Settings, job_id: str) -> Path:
        return training_events_path(settings, job_id)

    def read_report(self, path: Path) -> TrainingReport:
        return read_training_report(path)

    def write_report(self, path: Path, report: Any) -> None:
        write_training_report(path, report)

    def list_reports(self, settings: Settings) -> list[TrainingSummary]:
        return list_training_reports(settings.trainings_dir)

    def running_report(
        self, job_id: str, spec: BaseModel, started_at: datetime
    ) -> TrainingReport:
        assert isinstance(spec, TrainingSpec)
        return TrainingReport(
            training_id=job_id, spec=spec, status=BatchStatus.RUNNING, started_at=started_at
        )

    def terminal_report(
        self, job: _Job, previous: Any | None, status: BatchStatus, error: str | None
    ) -> TrainingReport:
        # The trainer checkpoints after every candidate: keep that progress, mark it final.
        base = previous if previous is not None else self.running_report(
            job.job_id, job.spec, job.started_at
        )
        return base.model_copy(
            update={
                "status": status,
                "error": error,
                "stop_reason": "cancelled" if status is BatchStatus.CANCELLED else "error",
                "finished_at": datetime.now(UTC),
            }
        )

    def finished_payload(self, report: Any) -> dict[str, Any]:
        return training_finished_payload(report)


class CalibrationJobKind(JobKind):
    name = "calibration"
    command = "calibrate"
    id_flag = "--job-id"
    spec_type = CalibrationSpec
    event_type = BatchEvent
    id_field = "batch_id"

    def reports_dir(self, settings: Settings) -> Path:
        return settings.calibrations_dir

    def report_path(self, settings: Settings, job_id: str) -> Path:
        return calibration_report_path(settings, job_id)

    def events_path(self, settings: Settings, job_id: str) -> Path:
        return calibration_events_path(settings, job_id)

    def read_report(self, path: Path) -> CalibrationReport:
        return read_calibration_report(path)

    def write_report(self, path: Path, report: Any) -> None:
        write_calibration_report(path, report)

    def list_reports(self, settings: Settings) -> list[CalibrationReport]:
        return list_calibration_reports(settings.calibrations_dir)

    def running_report(
        self, job_id: str, spec: BaseModel, started_at: datetime
    ) -> CalibrationReport:
        assert isinstance(spec, CalibrationSpec)
        return CalibrationReport(
            job_id=job_id, spec=spec, status=BatchStatus.RUNNING, started_at=started_at
        )

    def terminal_report(
        self, job: _Job, previous: Any | None, status: BatchStatus, error: str | None
    ) -> CalibrationReport:
        base = previous if previous is not None else self.running_report(
            job.job_id, job.spec, job.started_at
        )
        return base.model_copy(
            update={"status": status, "error": error, "finished_at": datetime.now(UTC)}
        )

    def finished_payload(self, report: Any) -> dict[str, Any]:
        return calibration_finished_payload(report)


JOB_KINDS: dict[str, JobKind] = {
    kind.name: kind for kind in (BatchJobKind(), TrainingJobKind(), CalibrationJobKind())
}


# --- manager --------------------------------------------------------------------------------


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


__all__ = [
    "JOB_KINDS",
    "BatchJobKind",
    "CalibrationJobKind",
    "CommandFactory",
    "JobConflictError",
    "JobKind",
    "JobManager",
    "SelectionProvider",
    "TrainingJobKind",
    "default_batch_command",
]
