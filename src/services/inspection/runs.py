"""In-memory run lifecycle manager for SSE event replay and L2 approval futures."""

from __future__ import annotations

import asyncio
import logging
import math
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

from src.core.errors import NotFoundError, ValidationError
from src.schemas.common import BBox, RunEventType
from src.schemas.inspection import ApprovalRequest, RunEvent
from src.services.inspection.harness import Harness

logger = logging.getLogger(__name__)

DEFAULT_APPROVAL_TIMEOUT_SECONDS = 300.0

_TERMINAL_EVENTS: frozenset[RunEventType] = frozenset(
    {RunEventType.RUN_FINISHED, RunEventType.ERROR}
)


@dataclass
class _RunRecord:
    """In-memory state for a single inspection or distillation run."""

    run_id: UUID
    events: list[RunEvent] = field(default_factory=list)
    cond: asyncio.Condition = field(default_factory=asyncio.Condition)
    done: bool = False
    current_approval_id: str | None = None
    current_approval_future: asyncio.Future[bool] | None = None


class RunManager:
    """Manages active/completed runs, SSE replay buffers, and pending L2 approval futures."""

    def __init__(
        self,
        harness: Harness,
        approval_timeout: float = DEFAULT_APPROVAL_TIMEOUT_SECONDS,
    ) -> None:
        if not math.isfinite(approval_timeout) or approval_timeout <= 0:
            raise ValidationError("approval_timeout must be a positive finite number")
        self._harness = harness
        self._approval_timeout = float(approval_timeout)
        self._runs: dict[UUID, _RunRecord] = {}
        self._pending_approvals: dict[str, asyncio.Future[bool]] = {}
        self._tasks: set[asyncio.Task[Any]] = set()

    def get_run(self, run_id: UUID) -> _RunRecord:
        record = self._runs.get(run_id)
        if record is None:
            raise NotFoundError(f"Run not found: {run_id}")
        return record

    async def _publish(self, record: _RunRecord, event: RunEvent) -> None:
        normalized = event.model_copy(update={"run_id": record.run_id})
        if normalized.type == RunEventType.APPROVAL_REQUIRED:
            approval_id = str(normalized.payload.get("approval_id", ""))
            if approval_id:
                loop = asyncio.get_running_loop()
                future: asyncio.Future[bool] = loop.create_future()
                self._pending_approvals[approval_id] = future
                record.current_approval_id = approval_id
                record.current_approval_future = future

        record.events.append(normalized)
        if normalized.type in _TERMINAL_EVENTS:
            record.done = True

        async with record.cond:
            record.cond.notify_all()

    async def _wait_for_approval(
        self,
        record: _RunRecord,
        request: ApprovalRequest,
    ) -> bool:
        approval_id = str(request.approval_id)
        future = (
            record.current_approval_future
            if record.current_approval_id == approval_id
            else self._pending_approvals.get(approval_id)
        )
        if future is None:
            logger.warning(
                "Approval callback invoked without pending approval_id %s; rejecting",
                approval_id,
            )
            return False

        try:
            return bool(await asyncio.wait_for(future, timeout=self._approval_timeout))
        except TimeoutError:
            logger.warning(
                "Approval %s for run %s timed out after %.2fs; treating as rejected",
                approval_id,
                record.run_id,
                self._approval_timeout,
            )
            return False
        finally:
            self._pending_approvals.pop(approval_id, None)
            if record.current_approval_id == approval_id:
                record.current_approval_id = None
                record.current_approval_future = None

    def resolve_approval(self, approval_id: str, approved: bool) -> None:
        future = self._pending_approvals.pop(approval_id, None)
        if future is None or future.done():
            raise NotFoundError(f"Pending approval not found: {approval_id}")
        future.set_result(approved)

    def _spawn(
        self,
        runner: Callable[[_RunRecord], Awaitable[Any]],
    ) -> UUID:
        run_id = uuid4()
        record = _RunRecord(run_id=run_id)
        self._runs[run_id] = record

        async def _execute() -> None:
            try:
                await runner(record)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("Run %s ended with %s: %s", run_id, type(exc).__name__, exc)
                if not record.done:
                    seq = (record.events[-1].seq + 1) if record.events else 1
                    await self._publish(
                        record,
                        RunEvent(
                            run_id=run_id,
                            seq=seq,
                            type=RunEventType.ERROR,
                            payload={"error_type": type(exc).__name__, "message": str(exc)},
                            ts=datetime.now(UTC),
                        ),
                    )
            finally:
                if record.current_approval_id is not None:
                    self._pending_approvals.pop(record.current_approval_id, None)
                    record.current_approval_id = None
                    record.current_approval_future = None
                if not record.done:
                    record.done = True
                    async with record.cond:
                        record.cond.notify_all()

        task = asyncio.create_task(_execute())
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return run_id

    def start_inspect(self, session_id: UUID, question: str) -> UUID:
        async def _run(record: _RunRecord) -> None:
            await self._harness.inspect(
                session_id=session_id,
                question=question,
                emit=lambda ev: self._publish(record, ev),
            )

        return self._spawn(_run)

    def start_distill(
        self,
        session_id: UUID,
        defect_name: str,
        description: str,
        bbox: BBox,
        requires: Sequence[str],
    ) -> UUID:
        req_tuple = tuple(requires)

        async def _run(record: _RunRecord) -> None:
            await self._harness.distill(
                session_id=session_id,
                defect_name=defect_name,
                description=description,
                bbox=bbox,
                requires=req_tuple,
                emit=lambda ev: self._publish(record, ev),
                approve=lambda req: self._wait_for_approval(record, req),
            )

        return self._spawn(_run)

    def start_revise(self, skill_name: str, description: str, note: str | None = None) -> UUID:
        """Publish a new version of an existing skill with ``description`` (L2-approved)."""

        async def _run(record: _RunRecord) -> None:
            await self._harness.revise_skill(
                skill_name=skill_name,
                description=description,
                note=note,
                emit=lambda ev: self._publish(record, ev),
                approve=lambda req: self._wait_for_approval(record, req),
            )

        return self._spawn(_run)

    def start_ticket(self, session_id: UUID, summary: str) -> UUID:
        async def _run(record: _RunRecord) -> None:
            await self._harness.open_ticket(
                session_id=session_id,
                summary=summary,
                emit=lambda ev: self._publish(record, ev),
                approve=lambda req: self._wait_for_approval(record, req),
            )

        return self._spawn(_run)

    async def stream_events(self, run_id: UUID) -> AsyncIterator[RunEvent]:
        record = self.get_run(run_id)
        cursor = 0
        while True:
            while cursor < len(record.events):
                event = record.events[cursor]
                cursor += 1
                yield event
                if event.type in _TERMINAL_EVENTS:
                    return
            if record.done:
                return
            async with record.cond:
                while cursor >= len(record.events) and not record.done:
                    await record.cond.wait()

    async def aclose(self) -> None:
        tasks = list(self._tasks)
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
