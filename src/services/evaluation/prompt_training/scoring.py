"""Candidate scoring: one checklist through ``BatchRunner`` (same strategies and metric core).

Runs are never persisted; their VLM progress is forwarded as training PROGRESS events, and
every VLM answer goes through the shared ObservationCache (vlm_observations).
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import replace
from typing import TYPE_CHECKING, Any

from src.core.config import Settings
from src.core.errors import ValidationError
from src.schemas.batch import BatchEvent, BatchItemResult, BatchMetrics, BatchReport
from src.schemas.common import BatchEventType, TrainingEventType
from src.schemas.training import CandidateResult
from src.services.datasets import DatasetCatalog
from src.services.evaluation.batch import (
    PHASE_VLM,
    BatchRunner,
    LocalScoreCache,
    PatchCoreScorer,
    ResolvedBatch,
)
from src.services.evaluation.batch.local import no_local_scorer
from src.services.evaluation.calibration import vlm_calibration
from src.services.evaluation.prompt_training.spec import TrainingBudget, with_checklist
from src.services.llm.decision import CalibratedDecision, DecisionRule
from src.services.llm.reasoner import reasoner_identity
from src.services.vision.base import VisionBackend

if TYPE_CHECKING:
    from src.db.repos import Repositories
    from src.services.llm.reasoner import Reasoner

PHASE_DEV = "dev"
PHASE_HOLDOUT = "holdout"
PHASE_PATCHCORE = "patchcore"
PHASE_CALIBRATION = "calibration"

# (event type, payload) -> one training event
EmitTrainingEvent = Callable[[TrainingEventType, dict[str, Any]], Awaitable[None]]


class CandidateScorer:
    """Scores checklists of one training run on a resolved split (dev, holdout, calibration).

    A calibrated candidate is scored with the threshold its own calibration stored.
    """

    def __init__(
        self,
        settings: Settings,
        catalog: DatasetCatalog,
        repo: Repositories,
        *,
        training_id: str,
        patchcore_factory: Callable[[], VisionBackend],
        reasoner: Reasoner,
        budget: TrainingBudget,
        emit: EmitTrainingEvent,
    ) -> None:
        self._settings = settings
        self._catalog = catalog
        self._repo = repo
        self._training_id = training_id
        self._patchcore_factory = patchcore_factory
        self._reasoner = reasoner
        self._budget = budget
        self._emit = emit
        self._rules: dict[int, DecisionRule] = {}

    def _forwarder(
        self, phase: str, candidate_id: int
    ) -> Callable[[BatchEvent], Awaitable[None]]:
        async def _forward(event: BatchEvent) -> None:
            if event.type is BatchEventType.PROGRESS and event.payload.get("phase") == PHASE_VLM:
                await self._emit(
                    TrainingEventType.PROGRESS,
                    {
                        "phase": phase,
                        "candidate_id": candidate_id,
                        "done": event.payload.get("done"),
                        "total": event.payload.get("total"),
                    },
                )

        return _forward

    async def _run(
        self,
        resolved: ResolvedBatch,
        *,
        phase: str,
        candidate_id: int,
        patchcore_factory: Callable[[], VisionBackend],
        local_cache: LocalScoreCache | None = None,
    ) -> BatchReport:
        reasoner = self._reasoner
        runner = BatchRunner(
            self._settings,
            self._catalog,
            resolved,
            patchcore_factory=patchcore_factory,
            reasoner_factory=lambda: reasoner,
            batch_id=f"{self._training_id}-{phase}-{candidate_id}",
            emit=self._forwarder(phase, candidate_id),
            local_cache=local_cache,
            persist=False,
            observations=self._repo,
        )
        report = await runner.run()
        assert report.metrics is not None
        return report

    async def score(
        self,
        resolved: ResolvedBatch,
        cache: LocalScoreCache,
        checklist: str,
        *,
        phase: str,
        candidate_id: int,
        max_vlm_calls: int,
    ) -> tuple[BatchMetrics, list[BatchItemResult]]:
        """Score one checklist (with its own calibrated rule, if any); the run sends at most
        ``max_vlm_calls`` VLM requests."""
        update: dict[str, Any] = {"max_vlm_calls": max_vlm_calls}
        rule = self._rules.get(candidate_id)
        if rule is not None:
            update["decision"] = rule.policy
        capped = replace(resolved, spec=resolved.spec.model_copy(update=update))
        if rule is not None:
            capped = replace(capped, decision=rule)
        report = await self._run(
            with_checklist(capped, checklist),
            phase=phase,
            candidate_id=candidate_id,
            patchcore_factory=self._patchcore_factory,
            local_cache=cache,
        )
        assert report.metrics is not None
        return report.metrics, list(report.items)

    async def score_holdout(
        self,
        holdout: ResolvedBatch,
        cache: LocalScoreCache,
        candidate: CandidateResult,
        max_vlm_calls: int,
    ) -> BatchMetrics:
        """Score one candidate once on holdout; its VLM calls count toward the holdout budget."""
        metrics, _ = await self.score(
            holdout,
            cache,
            candidate.checklist,
            phase=PHASE_HOLDOUT,
            candidate_id=candidate.candidate_id,
            max_vlm_calls=max_vlm_calls,
        )
        self._budget.holdout_calls += metrics.vlm_calls
        return metrics

    async def calibrate(
        self, calibration_set: ResolvedBatch, checklist: str, *, candidate_id: int
    ) -> DecisionRule:
        """Calibrate one candidate on the calibration set; store and keep its threshold.

        Its VLM calls count toward the dev budget even when the calibration then fails.
        """
        identity = reasoner_identity(self._reasoner)
        if identity is None:
            raise ValidationError("decision 'calibrated' needs a reasoner with a model identity")
        resolved = with_checklist(calibration_set, checklist)
        capped = replace(
            resolved,
            spec=resolved.spec.model_copy(
                update={"max_vlm_calls": self._budget.calibration_left()}
            ),
        )
        report = await self._run(
            capped,
            phase=PHASE_CALIBRATION,
            candidate_id=candidate_id,
            patchcore_factory=no_local_scorer,
        )
        assert report.metrics is not None
        self._budget.dev_calls += report.metrics.vlm_calls
        calibration = vlm_calibration(report.items, capped, identity)
        stored = await asyncio.to_thread(self._repo.add_calibration, calibration)
        rule = CalibratedDecision(stored)
        self._rules[candidate_id] = rule
        return rule


def local_score_cache(
    catalog: DatasetCatalog, patchcore_factory: Callable[[], VisionBackend]
) -> LocalScoreCache:
    """A fresh per-split cache of PatchCore scores (created lazily, torch only on a miss)."""
    return LocalScoreCache(catalog, lambda: PatchCoreScorer(patchcore_factory()))


async def observe_local_scores(
    resolved: ResolvedBatch, cache: LocalScoreCache, split: str, emit: EmitTrainingEvent
) -> None:
    """Score a split's PatchCore once, reporting progress as training PROGRESS events."""

    async def _progress(done: int, total: int) -> None:
        await emit(
            TrainingEventType.PROGRESS,
            {"phase": PHASE_PATCHCORE, "split": split, "done": done, "total": total},
        )

    await cache.observe_all(resolved, _progress)


__all__ = [
    "PHASE_CALIBRATION",
    "PHASE_PATCHCORE",
    "CandidateScorer",
    "EmitTrainingEvent",
    "local_score_cache",
    "observe_local_scores",
]
