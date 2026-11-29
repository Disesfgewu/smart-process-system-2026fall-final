"""SwitchableReasoner: a pinned, hot-swappable proxy over one Reasoner instance at a time."""

from __future__ import annotations

import threading
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager

from src.core.errors import BackendError
from src.db.models import InspectionAnswer
from src.schemas.inspection import SensorSummary, VisualCheckRequest, VisualCheckResult
from src.schemas.llm import LlmSelection, ModelIdentity
from src.schemas.training import ChecklistProposalRequest
from src.services.llm.reasoner.base import Reasoner, reasoner_identity


class ReasonerClosedError(BackendError):
    """Raised when a closed SwitchableReasoner is called, pinned, or switched."""


class _Slot:
    """One wrapped reasoner instance with its pin (reference) count."""

    __slots__ = ("closed", "pins", "reasoner", "retired", "selection")

    def __init__(self, reasoner: Reasoner, selection: LlmSelection) -> None:
        self.reasoner = reasoner
        self.selection = selection
        self.pins = 0
        self.retired = False
        self.closed = False

    def claim_close(self) -> bool:
        """Under the owner's lock: True exactly once, when retired and unpinned."""
        if self.retired and self.pins == 0 and not self.closed:
            self.closed = True
            return True
        return False


class SwitchableReasoner:
    """Proxy implementing Reasoner over a swappable LlmReasoner (thread- and task-safe).

    ``pin()`` hands out the current instance and holds a reference on it until the block
    exits, so a whole run (several reasoner calls) stays on one provider; each proxied
    method pins for the duration of its own call. ``switch`` builds the new instance first
    (a bad selection changes nothing), makes it current for later pins, and closes the old
    one once its last pin is released. ``aclose`` closes the proxy for good: later calls,
    pins and switches raise ``ReasonerClosedError``.
    """

    def __init__(
        self,
        factory: Callable[[LlmSelection], Reasoner],
        selection: LlmSelection,
    ) -> None:
        self._factory = factory
        self._lock = threading.Lock()
        self._closed = False
        self._slot = _Slot(factory(selection), selection)

    @property
    def selection(self) -> LlmSelection:
        return self._slot.selection

    @property
    def current(self) -> Reasoner:
        return self._slot.reasoner

    @property
    def backend(self) -> str:
        return self._slot.reasoner.backend

    @property
    def identity(self) -> ModelIdentity | None:
        return reasoner_identity(self._slot.reasoner)

    @property
    def closed(self) -> bool:
        return self._closed

    def _acquire(self) -> _Slot:
        with self._lock:
            slot = self._slot
            if self._closed or slot.retired:
                raise ReasonerClosedError("The reasoner is closed")
            slot.pins += 1
            return slot

    async def _release(self, slot: _Slot) -> None:
        with self._lock:
            slot.pins -= 1
            close_now = slot.claim_close()
        if close_now:
            await slot.reasoner.aclose()

    @asynccontextmanager
    async def pin(self) -> AsyncIterator[Reasoner]:
        """Yield the current instance; it stays open (even if switched out) until exit."""
        slot = self._acquire()
        try:
            yield slot.reasoner
        finally:
            await self._release(slot)

    async def describe_defect(
        self,
        defect_name: str,
        description: str,
        summary: SensorSummary,
    ) -> str:
        async with self.pin() as reasoner:
            return await reasoner.describe_defect(defect_name, description, summary)

    async def compose_answer(self, answer: InspectionAnswer) -> str:
        async with self.pin() as reasoner:
            return await reasoner.compose_answer(answer)

    async def visual_check(self, request: VisualCheckRequest) -> VisualCheckResult | None:
        async with self.pin() as reasoner:
            return await reasoner.visual_check(request)

    async def propose_checklists(self, request: ChecklistProposalRequest) -> list[str]:
        async with self.pin() as reasoner:
            return await reasoner.propose_checklists(request)

    async def switch(self, selection: LlmSelection) -> None:
        """Make ``selection`` current for new pins; close the old instance once unpinned.

        Raises ``ReasonerClosedError`` (after closing the instance it built) when the proxy
        is or becomes closed while the new instance is being built.
        """
        if self._closed:
            raise ReasonerClosedError("The reasoner is closed; cannot switch")
        new_slot = _Slot(self._factory(selection), selection)
        with self._lock:
            rejected = self._closed
            if rejected:
                old = new_slot
                new_slot.retired = True
            else:
                old, self._slot = self._slot, new_slot
                old.retired = True
            close_now = old.claim_close()
        if close_now:
            await old.reasoner.aclose()
        if rejected:
            raise ReasonerClosedError("The reasoner was closed during the switch")

    async def aclose(self) -> None:
        """Close the proxy (idempotent); the current instance closes once unpinned."""
        with self._lock:
            self._closed = True
            slot = self._slot
            slot.retired = True
            close_now = slot.claim_close()
        if close_now:
            await slot.reasoner.aclose()


@asynccontextmanager
async def pin_reasoner(reasoner: Reasoner) -> AsyncIterator[Reasoner]:
    """One reasoner instance for a whole run: a SwitchableReasoner pins its current one."""
    if isinstance(reasoner, SwitchableReasoner):
        async with reasoner.pin() as current:
            yield current
    else:
        yield reasoner
