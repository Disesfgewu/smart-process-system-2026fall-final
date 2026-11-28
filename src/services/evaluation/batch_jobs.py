"""BatchJobManager: runs `python -m src.main batch ...` as a subprocess and streams its events.

The API process never scores anything itself (and so never imports torch): it spawns the
batch command without a shell in its own process group, tails the JSONL events file it
writes, and replays the events to SSE subscribers. Only one batch runs at a time; cancel
terminates the whole process group (SIGTERM, then SIGKILL after a grace period).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import signal
import sys
from collections.abc import AsyncIterator, Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from src.core.config import Settings, write_atomic
from src.core.errors import NotFoundError, ValidationError
from src.schemas.batch import BatchEvent, BatchItemResult, BatchReport, BatchSpec, BatchSummary
from src.schemas.common import BatchEventType, BatchItemStatus, BatchStatus
from src.schemas.llm import LlmSelection
from src.services.evaluation.batch import (
    NOT_EVALUATED,
    batch_events_path,
    batch_report_path,
    compute_batch_metrics,
    list_reports,
    new_batch_id,
    read_report,
    write_report,
)
from src.services.llm.providers import selection_env

logger = logging.getLogger(__name__)

DEFAULT_POLL_INTERVAL_S = 0.25
DEFAULT_KILL_GRACE_S = 5.0

# (batch_id, spec_file, events_file) -> argv of the batch process (never run through a shell)
CommandFactory = Callable[[str, Path, Path], Sequence[str]]
# Current LLM selection at spawn time (None: the subprocess resolves its own).
SelectionProvider = Callable[[], LlmSelection | None]


class BatchConflictError(ValidationError):
    """Raised when a batch is started while another one is still running."""


def default_batch_command(batch_id: str, spec_file: Path, events_file: Path) -> list[str]:
    return [
        sys.executable,
        "-m",
        "src.main",
        "batch",
        "--spec-file",
        str(spec_file),
        "--events-file",
        str(events_file),
        "--batch-id",
        batch_id,
    ]


@dataclass
class _Job:
    batch_id: str
    spec: BatchSpec
    started_at: datetime
    events: list[BatchEvent] = field(default_factory=list)
    cond: asyncio.Condition = field(default_factory=asyncio.Condition)
    done: bool = False
    cancel_requested: bool = False
    process: asyncio.subprocess.Process | None = None
    returncode: int | None = None


class BatchJobManager:
    """Single-slot batch subprocess supervisor with SSE replay buffers."""

    def __init__(
        self,
        settings: Settings,
        *,
        command_factory: CommandFactory = default_batch_command,
        poll_interval_s: float = DEFAULT_POLL_INTERVAL_S,
        kill_grace_s: float = DEFAULT_KILL_GRACE_S,
        cwd: Path | None = None,
        llm_selection: SelectionProvider | None = None,
    ) -> None:
        self._settings = settings
        self._llm_selection = llm_selection
        self._command_factory = command_factory
        self._poll_interval_s = poll_interval_s
        self._kill_grace_s = kill_grace_s
        self._cwd = cwd
        self._jobs: dict[str, _Job] = {}
        self._active: _Job | None = None
        self._tasks: set[asyncio.Task[None]] = set()
        self._start_lock = asyncio.Lock()

    @property
    def active_batch_id(self) -> str | None:
        job = self._active
        return job.batch_id if job is not None and not job.done else None

    def _spec_path(self, batch_id: str) -> Path:
        return self._settings.batches_dir / f"{batch_id}.spec.json"

    def _log_path(self, batch_id: str) -> Path:
        return self._settings.batches_dir / f"{batch_id}.log"

    def _child_env(self) -> dict[str, str] | None:
        """Inherited environment plus EVOSKILL_LLM_* for the API's current LLM selection."""
        selection = self._llm_selection() if self._llm_selection is not None else None
        if selection is None:
            return None
        return {**os.environ, **selection_env(selection)}

    async def start(self, spec: BatchSpec) -> str:
        """Spawn the batch process for an already-validated spec and return its batch_id."""
        async with self._start_lock:
            if self.active_batch_id is not None:
                raise BatchConflictError(f"Batch {self.active_batch_id} is still running")
            batch_id = new_batch_id()
            job = _Job(batch_id=batch_id, spec=spec, started_at=datetime.now(UTC))
            spec_file = self._spec_path(batch_id)
            events_file = batch_events_path(self._settings, batch_id)
            write_atomic(spec_file, spec.model_dump_json(indent=2).encode("utf-8"))
            events_file.unlink(missing_ok=True)
            write_report(
                batch_report_path(self._settings, batch_id),
                BatchReport(
                    batch_id=batch_id,
                    spec=spec,
                    status=BatchStatus.RUNNING,
                    started_at=job.started_at,
                ),
            )
            argv = list(self._command_factory(batch_id, spec_file, events_file))
            log_file = self._log_path(batch_id).open("ab")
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
            self._jobs[batch_id] = job
            self._active = job
            task = asyncio.create_task(self._supervise(job, events_file))
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)
            logger.info("Started batch %s (pid %s): %s", batch_id, job.process.pid, argv)
            return batch_id

    async def _publish(self, job: _Job, event: BatchEvent) -> None:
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
                event = BatchEvent.model_validate_json(line)
            except ValueError as exc:
                logger.warning("Ignoring malformed batch event line for %s: %s", job.batch_id, exc)
                continue
            await self._publish(job, event.model_copy(update={"batch_id": job.batch_id}))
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

    async def _finalize(self, job: _Job) -> None:
        """Make sure a terminal report and FINISHED event exist after the process exits."""
        report_path = batch_report_path(self._settings, job.batch_id)
        try:
            report: BatchReport | None = read_report(report_path)
        except (NotFoundError, OSError, ValueError):
            report = None
        if report is None or report.status is BatchStatus.RUNNING:
            status = BatchStatus.CANCELLED if job.cancel_requested else BatchStatus.FAILED
            items = self._items_from_events(job)
            error = (
                None
                if status is BatchStatus.CANCELLED
                else f"batch process exited with code {job.returncode} without a final report"
            )
            report = BatchReport(
                batch_id=job.batch_id,
                spec=job.spec,
                status=status,
                started_at=report.started_at if report is not None else job.started_at,
                finished_at=datetime.now(UTC),
                patchcore_threshold=report.patchcore_threshold if report is not None else None,
                vlm_min_confidence=report.vlm_min_confidence if report is not None else None,
                references=report.references if report is not None else [],
                items=items,
                metrics=compute_batch_metrics(items),
                error=error,
            )
            write_report(report_path, report)
        if not any(e.type is BatchEventType.FINISHED for e in job.events):
            seq = (job.events[-1].seq + 1) if job.events else 1
            await self._publish(
                job,
                BatchEvent(
                    batch_id=job.batch_id,
                    seq=seq,
                    type=BatchEventType.FINISHED,
                    payload={
                        "status": report.status.value,
                        "error": report.error,
                        "metrics": (
                            report.metrics.model_dump(mode="json") if report.metrics else None
                        ),
                    },
                    ts=datetime.now(UTC),
                ),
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

    async def cancel(self, batch_id: str) -> None:
        job = self._jobs.get(batch_id)
        if job is None:
            raise NotFoundError(f"Batch not running: {batch_id}")
        if job.done:
            raise ValidationError(f"Batch {batch_id} has already finished")
        job.cancel_requested = True
        await self._terminate(job)

    def get_report(self, batch_id: str) -> BatchReport:
        return read_report(batch_report_path(self._settings, batch_id))

    def list_reports(self) -> list[BatchSummary]:
        return list_reports(self._settings.batches_dir)

    def _events_from_file(self, batch_id: str) -> list[BatchEvent]:
        path = batch_events_path(self._settings, batch_id)
        if not path.is_file():
            return []
        events: list[BatchEvent] = []
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                with contextlib.suppress(ValueError):
                    events.append(BatchEvent.model_validate_json(line))
        return events

    async def stream_events(self, batch_id: str) -> AsyncIterator[BatchEvent]:
        """Replay then follow a live batch; for a past batch replay its events file."""
        job = self._jobs.get(batch_id)
        if job is None:
            self.get_report(batch_id)  # NotFoundError for unknown ids
            for event in self._events_from_file(batch_id):
                yield event
            return
        cursor = 0
        while True:
            while cursor < len(job.events):
                event = job.events[cursor]
                cursor += 1
                yield event
                if event.type is BatchEventType.FINISHED:
                    return
            if job.done:
                return
            async with job.cond:
                while cursor >= len(job.events) and not job.done:
                    await job.cond.wait()

    async def aclose(self) -> None:
        """Stop a running batch (its report is finalized as cancelled) and the supervisors."""
        active = self._active
        if active is not None and not active.done:
            active.cancel_requested = True
            await self._terminate(active)
        tasks = list(self._tasks)
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)


__all__ = [
    "BatchConflictError",
    "BatchJobManager",
    "CommandFactory",
    "SelectionProvider",
    "default_batch_command",
]
