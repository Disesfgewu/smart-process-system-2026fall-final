"""PromptTrainer: the dev search loop, then one holdout check of the initial and best checklists.

Each round asks the tier-3 model for k rewrites of the search parent from its dev mistakes,
vets them, scores the rest on the same dev subset, and keeps the best within the false-alarm
cap. The parent is that best, or the initial checklist while no candidate is within the cap.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from src.core.config import Settings
from src.core.errors import ValidationError
from src.schemas.batch import BatchItemResult, BatchMetrics
from src.schemas.common import BatchStatus, SampleSplit, TrainingEventType
from src.schemas.training import (
    CandidateResult,
    ChecklistProposalRequest,
    TrainingEvent,
    TrainingReport,
    TrainingSpec,
)
from src.services.datasets import DatasetCatalog
from src.services.evaluation.batch import (
    SCORING_STRATEGIES,
    LocalScoreCache,
    ResolvedBatch,
    planned_vlm_calls,
)
from src.services.evaluation.prompt_training.candidates import (
    REJECT_BUDGET,
    REJECT_CALIBRATION,
    beats,
    collect_mistakes,
    false_alarm_excess,
    no_best_reason,
    vet_checklist,
)
from src.services.evaluation.prompt_training.reports import (
    checked_training_id,
    new_training_id,
    training_finished_payload,
    training_report_path,
    write_training_report,
)
from src.services.evaluation.prompt_training.scoring import (
    CandidateScorer,
    local_score_cache,
    observe_local_scores,
)
from src.services.evaluation.prompt_training.spec import (
    TrainingBudget,
    resolve_training_calibration,
    resolve_training_split,
)
from src.services.llm.decision import DecisionRule
from src.services.vision.base import VisionBackend

if TYPE_CHECKING:
    from src.db.repos import Repositories
    from src.services.llm.reasoner import Reasoner

logger = logging.getLogger(__name__)

PHASE_DEV = "dev"
PHASE_HOLDOUT = "holdout"

STOP_ROUNDS = "rounds"
STOP_BUDGET = "budget"
STOP_PATIENCE = "patience"
STOP_PERFECT = "perfect"
STOP_CANCELLED = "cancelled"
STOP_ERROR = "error"

EmitTraining = Callable[[TrainingEvent], Awaitable[None]]


class PromptTrainer:
    """Runs the dev search loop, then one holdout check of the initial and best checklists."""

    def __init__(
        self,
        settings: Settings,
        catalog: DatasetCatalog,
        repo: Repositories,
        spec: TrainingSpec,
        *,
        patchcore_factory: Callable[[], VisionBackend],
        reasoner_factory: Callable[[], Reasoner],
        dev: ResolvedBatch | None = None,
        calibration_set: ResolvedBatch | None = None,
        training_id: str | None = None,
        emit: EmitTraining | None = None,
        report_path: Path | None = None,
    ) -> None:
        self._settings = settings
        self._catalog = catalog
        self._repo = repo
        self._spec = spec
        self._strategy = SCORING_STRATEGIES[spec.strategy](settings)
        self._patchcore_factory = patchcore_factory
        self._reasoner_factory = reasoner_factory
        self._dev = (
            dev
            if dev is not None
            else resolve_training_split(spec, SampleSplit.DEV, catalog, repo, settings)
        )
        self._calibration_set = (
            calibration_set
            if calibration_set is not None
            else resolve_training_calibration(spec, catalog, repo, settings)
        )
        source = next(iter(self._dev.checklists.values()))
        self._skill_name = source.skill_name
        self._initial_text = source.checklist
        self.training_id = (
            checked_training_id(training_id) if training_id else new_training_id()
        )
        self._emit_sink = emit
        self._report_path = (
            report_path
            if report_path is not None
            else training_report_path(settings, self.training_id)
        )
        self._seq = 0
        self._started_at = datetime.now(UTC)
        self._reasoner: Reasoner | None = None
        self._scorer: CandidateScorer | None = None
        self._dev_cache = local_score_cache(catalog, patchcore_factory)
        self._budget = TrainingBudget(
            spec,
            calibration_need=(
                len(self._calibration_set.samples) if self._calibration_set is not None else 0
            ),
        )
        self._proposal_calls = 0
        self._next_id = 0
        self._stale = 0  # rounds in a row without improvement
        self._initial: CandidateResult | None = None
        self._best: CandidateResult | None = None  # within the cap; None while there is none
        self._parent: CandidateResult | None = None  # rewritten next: the best, else initial
        self._parent_items: list[BatchItemResult] = []
        self._candidates: list[CandidateResult] = []
        self._holdout_samples: list[str] = []
        self._holdout_initial: BatchMetrics | None = None
        self._holdout_best: BatchMetrics | None = None
        self._stop_reason: str | None = None

    @property
    def report_path(self) -> Path:
        return self._report_path

    # --- events and report -------------------------------------------------------------

    async def _emit(self, event_type: TrainingEventType, payload: dict[str, Any]) -> None:
        if self._emit_sink is None:
            return
        self._seq += 1
        await self._emit_sink(
            TrainingEvent(
                training_id=self.training_id,
                seq=self._seq,
                type=event_type,
                payload=payload,
                ts=datetime.now(UTC),
            )
        )

    def _report(self, status: BatchStatus, error: str | None = None) -> TrainingReport:
        return TrainingReport(
            training_id=self.training_id,
            spec=self._spec,
            status=status,
            initial=self._initial,
            candidates=list(self._candidates),
            best=self._best,
            no_best_reason=self._no_best_reason(status),
            holdout_initial=self._holdout_initial,
            holdout_best=self._holdout_best,
            vlm_calls=self._budget.total_calls,
            proposal_calls=self._proposal_calls,
            stop_reason=self._stop_reason,
            dev_samples=[r.sample_id for r in self._dev.samples],
            holdout_samples=list(self._holdout_samples),
            error=error,
            started_at=self._started_at,
            finished_at=None if status is BatchStatus.RUNNING else datetime.now(UTC),
        )

    def _no_best_reason(self, status: BatchStatus) -> str | None:
        """Set once training has scored and finished without a candidate within the cap."""
        if self._best is not None or self._initial is None or status is BatchStatus.RUNNING:
            return None
        return no_best_reason(self._spec.max_false_alarm_rate)

    def _checkpoint(self) -> None:
        write_training_report(self._report_path, self._report(BatchStatus.RUNNING))

    async def _record(self, candidate: CandidateResult) -> None:
        if candidate.round > 0:
            self._candidates.append(candidate)
        self._checkpoint()
        await self._emit(
            TrainingEventType.CANDIDATE,
            {"candidate": candidate.model_dump(mode="json"), "vlm_calls": self._budget.dev_calls},
        )

    @property
    def _candidate_scorer(self) -> CandidateScorer:
        assert self._scorer is not None
        return self._scorer

    async def _evaluate(
        self, round_no: int, checklist: str, parent: int | None
    ) -> tuple[CandidateResult, list[BatchItemResult]] | None:
        """Score one checklist on dev (calibrating it first when calibrated); None when a
        proposal's calibration failed (it is then listed as rejected)."""
        candidate_id = self._next_id
        self._next_id += 1
        rule: DecisionRule | None = None
        if self._calibration_set is not None:
            try:
                rule = await self._candidate_scorer.calibrate(
                    self._calibration_set, checklist, candidate_id=candidate_id
                )
            except ValidationError as exc:
                if round_no == 0:
                    raise
                await self._reject(
                    round_no, checklist, parent or 0, f"{REJECT_CALIBRATION}：{exc}",
                    candidate_id=candidate_id,
                )
                return None
        metrics, items = await self._candidate_scorer.score(
            self._dev,
            self._dev_cache,
            checklist,
            phase=PHASE_DEV,
            candidate_id=candidate_id,
            max_vlm_calls=self._budget.dev_left(),
        )
        self._budget.dev_calls += metrics.vlm_calls
        candidate = CandidateResult(
            candidate_id=candidate_id,
            round=round_no,
            checklist=checklist,
            reward=metrics.balanced_accuracy,
            metrics=metrics,
            parent=parent,
            excluded_reason=false_alarm_excess(metrics, self._spec.max_false_alarm_rate),
            decision_threshold=rule.threshold if rule is not None else None,
            calibration_id=rule.calibration_id if rule is not None else None,
        )
        await self._record(candidate)
        return candidate, items

    async def _reject(
        self,
        round_no: int,
        checklist: str,
        parent: int,
        reason: str,
        *,
        candidate_id: int | None = None,
    ) -> None:
        """List an unscored candidate; ``candidate_id`` is given when its id is taken."""
        if candidate_id is None:
            candidate_id = self._next_id
            self._next_id += 1
        await self._record(
            CandidateResult(
                candidate_id=candidate_id,
                round=round_no,
                checklist=checklist,
                parent=parent,
                rejected_reason=reason,
            )
        )

    # --- phases ------------------------------------------------------------------------

    async def _prepare_dev(self) -> None:
        if self._strategy.local_scorer is not None:
            await observe_local_scores(self._dev, self._dev_cache, PHASE_DEV, self._emit)
        self._budget.dev_need = planned_vlm_calls(self._dev, self._strategy, self._dev_cache)
        self._reasoner = self._reasoner_factory()  # only after every dev PatchCore score
        self._scorer = CandidateScorer(
            self._settings,
            self._catalog,
            self._repo,
            training_id=self.training_id,
            patchcore_factory=self._patchcore_factory,
            reasoner=self._reasoner,
            budget=self._budget,
            emit=self._emit,
        )

    def _round_payload(self, round_no: int, proposals: list[str], improved: bool) -> dict[str, Any]:
        """The ROUND event: the best within the cap (None while there is none) and the parent."""
        best, parent = self._best, self._parent
        assert parent is not None
        return {
            "round": round_no,
            "proposals": len(proposals),
            "improved": improved,
            "best_candidate_id": best.candidate_id if best is not None else None,
            "best_reward": best.reward if best is not None else None,
            "parent_candidate_id": parent.candidate_id,
            "vlm_calls": self._budget.dev_calls,
        }

    async def _round(self, round_no: int, seen: list[str]) -> str | None:
        """One proposal round; the stop reason when training ends with it, else None."""
        parent = self._parent
        assert parent is not None
        mistakes = collect_mistakes(self._parent_items)
        if not mistakes:
            return STOP_PERFECT
        if not self._budget.can_afford():
            return STOP_BUDGET
        assert self._reasoner is not None and parent.metrics is not None
        request = ChecklistProposalRequest(
            skill_name=self._skill_name,
            checklist=parent.checklist,
            mistakes=mistakes,
            metrics=parent.metrics,
            k=self._spec.candidates_per_round,
        )
        proposals = await self._reasoner.propose_checklists(request)
        self._proposal_calls += 1
        improved = budget_hit = False
        for raw in proposals[: self._spec.candidates_per_round]:
            text, reason = vet_checklist(raw, seen)
            if reason is None and not self._budget.can_afford():
                reason, budget_hit = REJECT_BUDGET, True
            if reason is not None:
                await self._reject(round_no, text, parent.candidate_id, reason)
                continue
            seen.append(text)
            evaluated = await self._evaluate(round_no, text, parent.candidate_id)
            if evaluated is not None and beats(evaluated[0], self._best):
                self._best = evaluated[0]
                self._parent, self._parent_items = evaluated
                improved = True
        self._stale = 0 if improved else self._stale + 1
        payload = self._round_payload(round_no, proposals, improved)
        await self._emit(TrainingEventType.ROUND, payload)
        if budget_hit:
            return STOP_BUDGET
        if self._stale >= self._spec.patience:
            return STOP_PATIENCE
        return None

    async def _train(self) -> None:
        await self._prepare_dev()
        evaluated = await self._evaluate(0, self._initial_text, None)
        assert evaluated is not None  # the initial calibration raises instead
        initial, items = evaluated
        self._initial = self._parent = initial
        self._parent_items = items
        self._best = initial if beats(initial, None) else None
        seen = [self._initial_text]
        self._stale = 0
        for round_no in range(1, self._spec.rounds + 1):
            stop = await self._round(round_no, seen)
            if stop is not None:
                self._stop_reason = stop
                return
        self._stop_reason = STOP_ROUNDS

    async def _holdout(self) -> None:
        """Score the initial checklist (the baseline) and the best one once each on holdout;
        without a candidate within the cap only the initial one is scored."""
        assert self._initial is not None
        await self._emit(TrainingEventType.PROGRESS, {"phase": PHASE_HOLDOUT, "done": 0})
        holdout = await asyncio.to_thread(
            resolve_training_split,
            self._spec,
            SampleSplit.HOLDOUT,
            self._catalog,
            self._repo,
            self._settings,
        )
        self._holdout_samples = [r.sample_id for r in holdout.samples]
        cache = local_score_cache(self._catalog, self._patchcore_factory)
        if self._strategy.local_scorer is not None:
            await observe_local_scores(holdout, cache, PHASE_HOLDOUT, self._emit)
        best = self._best
        separate = best is not None and best.candidate_id != self._initial.candidate_id
        # The initial check may not eat into the best check's minimum need (format re-asks).
        best_reserve = planned_vlm_calls(holdout, self._strategy, cache) if separate else 0
        self._holdout_initial = await self._score_holdout(
            holdout, cache, self._initial, self._budget.remaining() - best_reserve
        )
        if best is None:
            self._holdout_best = None
        elif separate:
            self._holdout_best = await self._score_holdout(
                holdout, cache, best, self._budget.remaining()
            )
        else:
            self._holdout_best = self._holdout_initial
        await self._emit(
            TrainingEventType.HOLDOUT,
            {
                "holdout_initial": self._holdout_initial.model_dump(mode="json"),
                "holdout_best": (
                    self._holdout_best.model_dump(mode="json") if self._holdout_best else None
                ),
                "best_candidate_id": best.candidate_id if best is not None else None,
                "no_best_reason": (
                    None if best is not None else no_best_reason(self._spec.max_false_alarm_rate)
                ),
            },
        )

    async def _score_holdout(
        self,
        holdout: ResolvedBatch,
        cache: LocalScoreCache,
        candidate: CandidateResult,
        max_vlm_calls: int,
    ) -> BatchMetrics:
        metrics, _ = await self._candidate_scorer.score(
            holdout,
            cache,
            candidate.checklist,
            phase=PHASE_HOLDOUT,
            candidate_id=candidate.candidate_id,
            max_vlm_calls=max_vlm_calls,
        )
        self._budget.holdout_calls += metrics.vlm_calls
        return metrics

    async def run(self) -> TrainingReport:
        """Train on dev, check holdout, and write the report; cancel yields CANCELLED."""
        self._started_at = datetime.now(UTC)
        self._checkpoint()
        await self._emit(
            TrainingEventType.STARTED,
            {
                "spec": self._spec.model_dump(mode="json"),
                "skill": self._skill_name,
                "initial_checklist": self._initial_text,
                "dev_samples": [r.sample_id for r in self._dev.samples],
                "training_vlm_budget": self._spec.training_vlm_budget,
            },
        )
        status, error = BatchStatus.COMPLETED, None
        try:
            await self._train()
            await self._holdout()
        except asyncio.CancelledError:
            status, self._stop_reason = BatchStatus.CANCELLED, STOP_CANCELLED
        except Exception as exc:
            logger.exception("Prompt training %s failed", self.training_id)
            status, error = BatchStatus.FAILED, f"{type(exc).__name__}: {exc}"
            self._stop_reason = self._stop_reason or STOP_ERROR
        report = self._report(status, error)
        write_training_report(self._report_path, report)
        await self._emit(TrainingEventType.FINISHED, training_finished_payload(report))
        return report


__all__ = ["EmitTraining", "PromptTrainer"]
