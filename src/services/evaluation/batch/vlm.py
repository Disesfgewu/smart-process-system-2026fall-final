"""The batch VLM phase: re-check every sample the local phase left undecided.

The VLM re-check always goes through ``Reasoner.visual_check`` (the online prompt and parser).
With an observation store every VLM answer goes through ``ObservationCache``: a cached answer
is used without a request and without spending the VLM budget. The phase records each sample
through a ``VlmItemSink`` (the runner).
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable, Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

from src.core.errors import BackendError
from src.schemas.batch import BatchItemResult
from src.schemas.common import BatchItemStatus
from src.schemas.dataset import SampleRecord
from src.schemas.inspection import VisualCheckRequest, VisualCheckResult
from src.services.datasets import DatasetCatalog, ImageVariant
from src.services.evaluation.batch.local import Located, located_elapsed
from src.services.evaluation.batch.resolve import ResolvedBatch
from src.services.llm.observations import ObservationCache, ObservationStore
from src.services.llm.reasoner import VISUAL_CHECK_MAX_REQUESTS, metered_visual_check

if TYPE_CHECKING:
    from src.services.llm.reasoner import Reasoner

logger = logging.getLogger(__name__)

AskVlm = Callable[[], Awaitable["VisualCheckResult | None"]]

PHASE_VLM = "vlm"
BUDGET_EXHAUSTED = "VLM call budget exhausted"
# The first VLM calls are run as a preflight: all of them failing alike fails the batch.
PREFLIGHT_CALLS = 3


class RequestLedger:
    """VLM request budget shared by concurrent checks: reserve before, settle after.

    Each check reserves up to ``VISUAL_CHECK_MAX_REQUESTS`` (the ask plus the format re-ask)
    and returns what it did not send, so the requests actually sent never exceed the budget.
    A check offered a single request while others may still refund waits for them first;
    with one request left and nothing in flight it runs without the re-ask.
    """

    def __init__(self, budget: int | None) -> None:
        self._budget = budget
        self._spent = 0
        self._reserved = 0
        self._changed = asyncio.Condition()

    async def reserve(self) -> int:
        """Requests granted to one check (0: the budget is exhausted)."""
        async with self._changed:
            while True:
                if self._budget is None:
                    return VISUAL_CHECK_MAX_REQUESTS
                free = self._budget - self._spent - self._reserved
                if free >= VISUAL_CHECK_MAX_REQUESTS or (free > 0 and self._reserved == 0):
                    grant = min(free, VISUAL_CHECK_MAX_REQUESTS)
                    self._reserved += grant
                    return grant
                if self._reserved == 0:
                    return 0
                await self._changed.wait()

    async def settle(self, granted: int, sent: int) -> None:
        async with self._changed:
            if self._budget is not None:
                self._reserved -= granted
                self._spent += sent
            self._changed.notify_all()


async def send_visual_check(
    ask: AskVlm,
    grant: int,
    ledger: RequestLedger,
    sample_id: str,
) -> tuple[VisualCheckResult | None, int, str | None]:
    """One metered VLM check within ``grant`` requests: (answer, requests sent, call error).

    The ledger is settled even when the check is cancelled (then the whole grant is charged).
    """
    sent = grant
    try:
        with metered_visual_check(grant) as meter:
            try:
                check = await ask()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # visual_check should never raise
                logger.warning("VLM re-check failed on %s: %s", sample_id, exc)
                meter.fail(exc)
                check = None
        sent = min(meter.requests, grant)
    finally:
        await ledger.settle(grant, sent)
    return check, sent, meter.error


class VlmItemSink(Protocol):
    """Where the VLM phase records each sample and reports its progress (the runner)."""

    async def record_decision(
        self,
        record: SampleRecord,
        located: Located | None,
        check: VisualCheckResult | None,
        *,
        vlm_requests: int,
        latency_s: float,
        cache_hit: bool = False,
    ) -> None: ...

    async def record_vlm_error(
        self,
        record: SampleRecord,
        located: Located | None,
        *,
        vlm_requests: int,
        latency_s: float,
        error: str,
    ) -> None: ...

    async def record_unscored(self, record: SampleRecord, located: Located | None) -> None: ...

    async def progress(self, phase: str, done: int, total: int) -> None: ...

    def result(self, sample_id: str) -> BatchItemResult: ...


class VlmPhase:
    """Budgeted, concurrent VLM checks of the pending samples, preflight first."""

    def __init__(
        self,
        catalog: DatasetCatalog,
        resolved: ResolvedBatch,
        sink: VlmItemSink,
        *,
        reasoner_factory: Callable[[], Reasoner],
        observations: ObservationStore | None,
    ) -> None:
        self._catalog = catalog
        self._resolved = resolved
        self._sink = sink
        self._reasoner_factory = reasoner_factory
        self._observations = observations
        self._cache: ObservationCache | None = None
        self._reasoner: Reasoner | None = None
        self._semaphore = asyncio.Semaphore(resolved.spec.concurrency)
        self._ledger = RequestLedger(resolved.spec.max_vlm_calls)
        self._done = 0
        self._total = 0

    def _image(self, record: SampleRecord) -> Path:
        return self._catalog.image_path(record.dataset, record.sample_id, ImageVariant.THUMB)

    def _request(self, record: SampleRecord) -> VisualCheckRequest:
        source = self._resolved.checklists[record.category]
        return VisualCheckRequest(
            query_path=self._image(record),
            exemplar_path=source.exemplar_path,
            reference_path=self._image(self._resolved.vlm_references[record.sample_id]),
            skill_name=source.skill_name,
            checklist=source.checklist,
        )

    def _ask(self, request: VisualCheckRequest) -> AskVlm:
        cache, reasoner = self._cache, self._reasoner
        if cache is not None:
            return lambda: cache.observe(request)
        assert reasoner is not None
        return lambda: reasoner.visual_check(request)

    async def _advance(self) -> None:
        self._done += 1
        await self._sink.progress(PHASE_VLM, self._done, self._total)

    async def _within_budget(self, pending: Sequence[SampleRecord]) -> list[SampleRecord]:
        """Samples that may run: each uncached one sends at least one request, so at most
        ``budget`` of them run; a cached one sends none and always runs (order kept)."""
        budget = self._resolved.spec.max_vlm_calls
        if budget is None:
            return list(pending)
        if self._cache is None:
            return list(pending[:budget])
        allowed: list[SampleRecord] = []
        uncached = 0
        for record in pending:
            if await self._cache.lookup(self._request(record)) is not None:
                allowed.append(record)
            elif uncached < budget:
                uncached += 1
                allowed.append(record)
        return allowed

    async def _from_cache(
        self, record: SampleRecord, obs: Located | None, request: VisualCheckRequest
    ) -> bool:
        """Decide from a cached answer (no request sent, no budget spent); False on a miss."""
        assert self._cache is not None
        t0 = time.perf_counter()
        cached = await self._cache.lookup(request)
        if cached is None:
            return False
        latency = time.perf_counter() - t0 + located_elapsed(obs)
        await self._sink.record_decision(
            record, obs, cached, vlm_requests=0, latency_s=latency, cache_hit=True
        )
        await self._advance()
        return True

    async def _check(self, record: SampleRecord, obs: Located | None) -> None:
        request = self._request(record)
        if self._cache is not None and await self._from_cache(record, obs, request):
            return
        async with self._semaphore:
            grant = await self._ledger.reserve()
            if grant == 0:
                await self._sink.record_unscored(record, obs)
                return
            t0 = time.perf_counter()
            check, sent, error = await send_visual_check(
                self._ask(request), grant, self._ledger, record.sample_id
            )
            elapsed = time.perf_counter() - t0
        latency = elapsed + located_elapsed(obs)
        if error is not None:  # the call itself failed: an error, not "unparsed"
            await self._sink.record_vlm_error(
                record, obs, vlm_requests=sent, latency_s=latency, error=error
            )
        else:
            await self._sink.record_decision(
                record, obs, check, vlm_requests=sent, latency_s=latency
            )
        await self._advance()

    def _check_preflight(self, probe: Sequence[SampleRecord]) -> None:
        """Fail the batch when every preflight call failed with one and the same error."""
        if len(probe) < PREFLIGHT_CALLS:
            return
        items = [self._sink.result(r.sample_id) for r in probe]
        errors = {item.error for item in items}
        if all(item.status is BatchItemStatus.ERROR for item in items) and len(errors) == 1:
            raise BackendError(
                f"VLM preflight: the first {PREFLIGHT_CALLS} calls all failed with: "
                f"{errors.pop()}"
            )

    async def run(self, pending: Sequence[SampleRecord], located: Mapping[str, Located]) -> None:
        # With a cache the reasoner is needed first: its model identity is part of the key.
        if self._observations is not None:
            self._reasoner = self._reasoner_factory()
            self._cache = ObservationCache(self._reasoner, self._observations)
        allowed = await self._within_budget(pending)
        kept = {r.sample_id for r in allowed}
        for record in pending:
            if record.sample_id not in kept:
                await self._sink.record_unscored(record, located.get(record.sample_id))
        if not allowed:
            return
        if self._reasoner is None:
            self._reasoner = self._reasoner_factory()  # only now: after every PatchCore score
        self._total = len(allowed)
        probe, rest = allowed[:PREFLIGHT_CALLS], allowed[PREFLIGHT_CALLS:]
        await asyncio.gather(*(self._check(r, located.get(r.sample_id)) for r in probe))
        self._check_preflight(probe)
        await asyncio.gather(*(self._check(r, located.get(r.sample_id)) for r in rest))


__all__ = [
    "BUDGET_EXHAUSTED",
    "PHASE_VLM",
    "PREFLIGHT_CALLS",
    "RequestLedger",
    "VlmItemSink",
    "VlmPhase",
    "send_visual_check",
]
