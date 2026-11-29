"""PromptTrainer: rewrite a skill's checklist with the batch-test score as the reward.

This is prompt search (OPRO / ProTeGi style), not gradient RL: no model weight changes.
Each round takes the current best checklist's dev mistakes, asks the tier-3 model for k
rewrites (``Reasoner.propose_checklists``), rejects any rewrite that fails the Skill audit or
the length cap without scoring it, scores the rest on the same dev subset through
``BatchRunner`` (same scoring strategies and metric core), and keeps the best
(reward = balanced accuracy; ties go to the lower good false-alarm rate).

Dev only: the dev subset is drawn once (stratified) and shared by every candidate; the
holdout subset is resolved, scored by PatchCore, and checked by the VLM only after training
has stopped, once for the initial and once for the best checklist. It never picks a winner.

Ordering: the dev PatchCore scores (torch) are computed before the reasoner (faiss) exists;
each sample's PatchCore score is computed once and cached across candidates. VLM answers go
through the shared ObservationCache (vlm_observations), as in batches and the online re-check.

Calibrated decision: every candidate is first scored on the category's calibration set (train
good only, its VLM calls count toward the training budget), its ``good_max`` threshold is stored
in score_calibrations, and the candidate is scored on dev, and later on holdout, with that
threshold. A false-alarm cap keeps a candidate whose dev good false-alarm rate exceeds it from
becoming the best; such a candidate is scored and listed with the reason.
"""

from __future__ import annotations

import asyncio
import logging
import unicodedata
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from src.core.config import Settings, write_atomic
from src.core.errors import NotFoundError, ValidationError
from src.schemas.batch import BatchEvent, BatchItemResult, BatchMetrics, BatchSpec
from src.schemas.calibration import CalibrationSpec
from src.schemas.common import (
    BatchEventType,
    BatchItemStatus,
    BatchStatus,
    DecisionPolicy,
    SampleLabel,
    SampleSplit,
    TrainingEventType,
)
from src.schemas.training import (
    MAX_PROPOSAL_MISTAKES,
    TRAINING_CHECKLIST_MAX_CHARS,
    CandidateResult,
    ChecklistMistake,
    ChecklistProposalRequest,
    TrainingEvent,
    TrainingReport,
    TrainingSpec,
    TrainingSummary,
)
from src.services.datasets import DatasetCatalog
from src.services.evaluation.batch import (
    SCORING_STRATEGIES,
    BatchRunner,
    LocalScoreCache,
    PatchCoreScorer,
    ResolvedBatch,
    checked_job_id,
    new_job_id,
    planned_vlm_calls,
    resolve_batch,
)
from src.services.evaluation.benchmarks.base import stratified_sample
from src.services.evaluation.calibration import resolve_calibration, vlm_calibration
from src.services.llm.decision import CalibratedDecision, DecisionRule
from src.services.llm.reasoner import reasoner_identity
from src.services.skills import audit
from src.services.vision.base import VisionBackend

if TYPE_CHECKING:
    from src.db.repos import Repositories
    from src.services.llm.reasoner import Reasoner

logger = logging.getLogger(__name__)

PHASE_PATCHCORE = "patchcore"
PHASE_CALIBRATION = "calibration"
PHASE_DEV = "dev"
PHASE_HOLDOUT = "holdout"

STOP_ROUNDS = "rounds"
STOP_BUDGET = "budget"
STOP_PATIENCE = "patience"
STOP_PERFECT = "perfect"
STOP_CANCELLED = "cancelled"
STOP_ERROR = "error"

REJECT_EMPTY = "空白"
REJECT_DUPLICATE = "與先前的清單重複"
REJECT_BUDGET = "VLM 呼叫預算不足，未評分"
REJECT_CALIBRATION = "校正失敗，未評分"

EmitTraining = Callable[[TrainingEvent], Awaitable[None]]

# --- ids and files ------------------------------------------------------------------------


def new_training_id(now: datetime | None = None) -> str:
    return new_job_id(now)


def checked_training_id(training_id: str) -> str:
    return checked_job_id(training_id, "training")


def training_report_path(settings: Settings, training_id: str) -> Path:
    return settings.trainings_dir / f"{checked_training_id(training_id)}.json"


def training_events_path(settings: Settings, training_id: str) -> Path:
    return settings.trainings_dir / f"{checked_training_id(training_id)}.events.jsonl"


def write_training_report(path: Path, report: TrainingReport) -> None:
    write_atomic(path, (report.model_dump_json(indent=2) + "\n").encode("utf-8"))


def read_training_report(path: Path) -> TrainingReport:
    if not path.is_file():
        raise NotFoundError(f"Training report not found: {path.stem}")
    return TrainingReport.model_validate_json(path.read_text(encoding="utf-8"))


def _reward(metrics: BatchMetrics | None) -> float | None:
    return metrics.balanced_accuracy if metrics is not None else None


def summarize_training(report: TrainingReport) -> TrainingSummary:
    spec = report.spec
    return TrainingSummary(
        training_id=report.training_id,
        status=report.status,
        dataset=spec.dataset,
        category=spec.category,
        skill=spec.skill,
        strategy=spec.strategy,
        started_at=report.started_at,
        finished_at=report.finished_at,
        initial_reward=report.initial.reward if report.initial else None,
        best_reward=report.best.reward if report.best else None,
        holdout_initial_reward=_reward(report.holdout_initial),
        holdout_best_reward=_reward(report.holdout_best),
        n_candidates=len(report.candidates),
        vlm_calls=report.vlm_calls,
    )


def list_training_reports(trainings_dir: Path) -> list[TrainingSummary]:
    """History rows for every readable training report, newest first."""
    summaries: list[TrainingSummary] = []
    if not trainings_dir.is_dir():
        return summaries
    for path in trainings_dir.glob("*.json"):
        try:
            checked_training_id(path.stem)
            report = read_training_report(path)
        except (ValidationError, OSError, ValueError) as exc:
            if not path.name.endswith(".spec.json"):
                logger.warning("Skipping unreadable training report %s: %s", path, exc)
            continue
        summaries.append(summarize_training(report))
    summaries.sort(key=lambda s: (s.started_at, s.training_id), reverse=True)
    return summaries


# --- spec resolution ------------------------------------------------------------------------


def resolve_training_split(
    spec: TrainingSpec,
    split: SampleSplit,
    catalog: DatasetCatalog,
    repo: Repositories,
    settings: Settings,
) -> ResolvedBatch:
    """Resolve one split of the training category, stratified down to its configured size."""
    if split not in (SampleSplit.DEV, SampleSplit.HOLDOUT):
        raise ValidationError(f"Prompt training uses dev/holdout only, not {split.value!r}")
    batch_spec = BatchSpec(
        dataset=spec.dataset,
        categories=[spec.category],
        splits=[split],
        strategy=spec.strategy,
        checklist_skill=spec.skill,
        sample_seed=spec.sample_seed,
        concurrency=spec.concurrency,
        reference_policy=spec.reference_policy,
    )
    resolved = resolve_batch(batch_spec, catalog, repo, settings)
    size = spec.dev_size if split is SampleSplit.DEV else spec.holdout_size
    samples = stratified_sample(
        resolved.samples,
        size,
        seed=spec.sample_seed,
        key=f"train-prompt:{spec.dataset}:{spec.category}:{split.value}",
    )
    return replace(resolved, samples=tuple(samples))


def resolve_training_calibration(
    spec: TrainingSpec,
    catalog: DatasetCatalog,
    repo: Repositories,
    settings: Settings,
) -> ResolvedBatch | None:
    """The calibration set every candidate is calibrated on (None for the raw decision).

    The training budget must cover at least the initial checklist's calibration and dev run.
    """
    if spec.decision is not DecisionPolicy.CALIBRATED:
        return None
    resolved = resolve_calibration(
        CalibrationSpec(
            dataset=spec.dataset,
            category=spec.category,
            checklist_skill=spec.skill,
            reference_policy=spec.reference_policy,
            sample_seed=spec.sample_seed,
            concurrency=spec.concurrency,
        ),
        catalog,
        repo,
        settings,
    )
    floor = len(resolved.samples) + spec.dev_size
    if spec.training_vlm_budget < floor:
        raise ValidationError(
            f"decision 'calibrated' needs max_vlm_calls >= calibration set "
            f"({len(resolved.samples)}) + dev_size + 2 * holdout_size = "
            f"{floor + 2 * spec.holdout_size}"
        )
    return resolved


def false_alarm_excess(metrics: BatchMetrics | None, cap: float | None) -> str | None:
    """Why a scored candidate may not become the best (its dev false alarms exceed the cap)."""
    if cap is None or metrics is None or metrics.good_false_alarm_rate is None:
        return None
    rate = metrics.good_false_alarm_rate
    if rate <= cap:
        return None
    return f"dev 良品誤報率 {rate:.3f} 超過上限 {cap:.3f}，不能成為最佳"


def beats(candidate: CandidateResult, best: CandidateResult) -> bool:
    """An eligible candidate beats an ineligible best, or one with a lower reward key."""
    if candidate.excluded_reason is not None:
        return False
    if best.excluded_reason is not None:
        return True
    return reward_key(candidate.metrics) > reward_key(best.metrics)


def with_checklist(resolved: ResolvedBatch, checklist: str) -> ResolvedBatch:
    """The same samples and references scored with another checklist text."""
    return replace(
        resolved,
        checklists={
            cat: replace(source, checklist=checklist)
            for cat, source in resolved.checklists.items()
        },
    )


def _clean_text(text: str) -> str:
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    kept = "".join(
        ch for ch in normalized if ch == "\n" or unicodedata.category(ch) not in ("Cc", "Cf")
    )
    return kept.strip()


def vet_checklist(text: str, seen: Iterable[str]) -> tuple[str, str | None]:
    """Normalize an untrusted proposal; return (text, rejection reason or None)."""
    cleaned = _clean_text(text)
    if not cleaned:
        return cleaned, REJECT_EMPTY
    if len(cleaned) > TRAINING_CHECKLIST_MAX_CHARS:
        return cleaned, f"超過長度上限（{len(cleaned)}＞{TRAINING_CHECKLIST_MAX_CHARS} 字元）"
    if cleaned in set(seen):
        return cleaned, REJECT_DUPLICATE
    findings = audit(cleaned)
    if findings:
        rules = ", ".join(sorted({f.rule for f in findings}))
        return cleaned, f"未通過技能稽核（L3）：{rules}"
    return cleaned, None


def reward_key(metrics: BatchMetrics | None) -> tuple[float, float]:
    """Higher is better: balanced accuracy, then a lower good false-alarm rate."""
    if metrics is None or metrics.balanced_accuracy is None:
        return (-1.0, -1.0)
    false_alarm = metrics.good_false_alarm_rate
    return (metrics.balanced_accuracy, -(false_alarm if false_alarm is not None else 1.0))


def is_wrong(item: BatchItemResult) -> bool:
    if item.status is BatchItemStatus.UNPARSED:
        return True
    return item.status is BatchItemStatus.SCORED and item.predicted_defect != (
        item.label is SampleLabel.DEFECT
    )


def collect_mistakes(items: Iterable[BatchItemResult]) -> list[ChecklistMistake]:
    """Wrong dev items, misses and false alarms interleaved, capped for the prompt."""
    wrong = sorted((i for i in items if is_wrong(i)), key=lambda i: i.sample_id)
    misses = [i for i in wrong if i.label is SampleLabel.DEFECT]
    alarms = [i for i in wrong if i.label is not SampleLabel.DEFECT]
    ordered: list[BatchItemResult] = []
    for pair in zip(misses, alarms, strict=False):
        ordered.extend(pair)
    rest = misses[len(alarms) :] if len(misses) > len(alarms) else alarms[len(misses) :]
    ordered.extend(rest)
    return [
        ChecklistMistake(
            label=item.label,
            anomaly_kind=item.anomaly_kind,
            predicted_defect=(
                item.predicted_defect if item.status is BatchItemStatus.SCORED else None
            ),
            vlm_defect=item.vlm.defect if item.vlm else None,
            vlm_confidence=item.vlm.confidence if item.vlm else None,
            vlm_reason=item.vlm.reason if item.vlm else None,
        )
        for item in ordered[:MAX_PROPOSAL_MISTAKES]
    ]


# --- trainer --------------------------------------------------------------------------------


def _no_local_scorer() -> Any:
    raise ValidationError("A calibration run never scores PatchCore")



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
        self._dev_cache = self._local_cache()
        self._dev_need = 0
        self._rules: dict[int, DecisionRule] = {}
        self._dev_calls = 0
        self._holdout_calls = 0
        self._proposal_calls = 0
        self._next_id = 0
        self._initial: CandidateResult | None = None
        self._best: CandidateResult | None = None
        self._best_items: list[BatchItemResult] = []
        self._candidates: list[CandidateResult] = []
        self._holdout_samples: list[str] = []
        self._holdout_initial: BatchMetrics | None = None
        self._holdout_best: BatchMetrics | None = None
        self._stop_reason: str | None = None

    @property
    def report_path(self) -> Path:
        return self._report_path

    def _local_cache(self) -> LocalScoreCache:
        """Per-split cache of the strategy's PatchCore scores (patchcore+vlm only)."""
        patchcore = self._patchcore_factory
        return LocalScoreCache(self._catalog, lambda: PatchCoreScorer(patchcore()))

    @property
    def _calibration_need(self) -> int:
        """VLM calls a candidate's calibration needs at least (0 for the raw decision)."""
        return len(self._calibration_set.samples) if self._calibration_set is not None else 0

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
            holdout_initial=self._holdout_initial,
            holdout_best=self._holdout_best,
            vlm_calls=self._dev_calls + self._holdout_calls,
            proposal_calls=self._proposal_calls,
            stop_reason=self._stop_reason,
            dev_samples=[r.sample_id for r in self._dev.samples],
            holdout_samples=list(self._holdout_samples),
            error=error,
            started_at=self._started_at,
            finished_at=None if status is BatchStatus.RUNNING else datetime.now(UTC),
        )

    def _checkpoint(self) -> None:
        write_training_report(self._report_path, self._report(BatchStatus.RUNNING))

    # --- scoring -----------------------------------------------------------------------

    def _forwarder(
        self, phase: str, candidate_id: int
    ) -> Callable[[BatchEvent], Awaitable[None]]:
        async def _forward(event: BatchEvent) -> None:
            if event.type is BatchEventType.PROGRESS and event.payload.get("phase") == "vlm":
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

    async def _score(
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
        assert self._reasoner is not None
        reasoner = self._reasoner
        update: dict[str, Any] = {"max_vlm_calls": max_vlm_calls}
        rule = self._rules.get(candidate_id)
        if rule is not None:
            update["decision"] = rule.policy
        capped = replace(resolved, spec=resolved.spec.model_copy(update=update))
        if rule is not None:
            capped = replace(capped, decision=rule)
        runner = BatchRunner(
            self._settings,
            self._catalog,
            with_checklist(capped, checklist),
            patchcore_factory=self._patchcore_factory,
            reasoner_factory=lambda: reasoner,
            batch_id=f"{self.training_id}-{phase}-{candidate_id}",
            emit=self._forwarder(phase, candidate_id),
            local_cache=cache,
            persist=False,
            observations=self._repo,
        )
        report = await runner.run()
        assert report.metrics is not None
        return report.metrics, list(report.items)

    def _record(self, candidate: CandidateResult) -> None:
        if candidate.round > 0:
            self._candidates.append(candidate)
        self._checkpoint()

    async def _calibrate(self, candidate_id: int, checklist: str) -> DecisionRule:
        """Calibrate one candidate on the calibration set; store and keep its threshold."""
        assert self._calibration_set is not None and self._reasoner is not None
        identity = reasoner_identity(self._reasoner)
        if identity is None:
            raise ValidationError("decision 'calibrated' needs a reasoner with a model identity")
        cal_budget = self._spec.training_vlm_budget - self._dev_calls - self._dev_need
        resolved = with_checklist(self._calibration_set, checklist)
        capped = replace(
            resolved, spec=resolved.spec.model_copy(update={"max_vlm_calls": cal_budget})
        )
        reasoner = self._reasoner
        runner = BatchRunner(
            self._settings,
            self._catalog,
            capped,
            patchcore_factory=_no_local_scorer,
            reasoner_factory=lambda: reasoner,
            batch_id=f"{self.training_id}-{PHASE_CALIBRATION}-{candidate_id}",
            emit=self._forwarder(PHASE_CALIBRATION, candidate_id),
            persist=False,
            observations=self._repo,
        )
        report = await runner.run()
        assert report.metrics is not None
        self._dev_calls += report.metrics.vlm_calls
        calibration = vlm_calibration(
            report.items, capped, identity, reference_policy=self._spec.reference_policy
        )
        stored = await asyncio.to_thread(self._repo.add_calibration, calibration)
        rule = CalibratedDecision(stored)
        self._rules[candidate_id] = rule
        return rule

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
                rule = await self._calibrate(candidate_id, checklist)
            except ValidationError as exc:
                if round_no == 0:
                    raise
                await self._reject(
                    round_no, checklist, parent or 0, f"{REJECT_CALIBRATION}：{exc}",
                    candidate_id=candidate_id,
                )
                return None
        metrics, items = await self._score(
            self._dev,
            self._dev_cache,
            checklist,
            phase=PHASE_DEV,
            candidate_id=candidate_id,
            max_vlm_calls=self._spec.training_vlm_budget - self._dev_calls,
        )
        self._dev_calls += metrics.vlm_calls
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
        self._record(candidate)
        await self._emit(
            TrainingEventType.CANDIDATE,
            {"candidate": candidate.model_dump(mode="json"), "vlm_calls": self._dev_calls},
        )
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
        candidate = CandidateResult(
            candidate_id=candidate_id,
            round=round_no,
            checklist=checklist,
            parent=parent,
            rejected_reason=reason,
        )
        self._record(candidate)
        await self._emit(
            TrainingEventType.CANDIDATE,
            {"candidate": candidate.model_dump(mode="json"), "vlm_calls": self._dev_calls},
        )

    def _can_afford(self) -> bool:
        """Room for one more candidate's minimum need (calibration set plus dev; its runners
        are capped at the rest)."""
        need = self._calibration_need + self._dev_need
        return self._dev_calls + need <= self._spec.training_vlm_budget

    def _remaining_calls(self) -> int:
        return self._spec.max_vlm_calls - self._dev_calls - self._holdout_calls

    # --- phases ------------------------------------------------------------------------

    async def _prepare_dev(self) -> None:
        if self._strategy.local_scorer is not None:

            async def _progress(done: int, total: int) -> None:
                await self._emit(
                    TrainingEventType.PROGRESS,
                    {"phase": PHASE_PATCHCORE, "split": "dev", "done": done, "total": total},
                )

            await self._dev_cache.observe_all(self._dev, _progress)
        self._dev_need = planned_vlm_calls(self._dev, self._strategy, self._dev_cache)
        self._reasoner = self._reasoner_factory()  # only after every dev PatchCore score

    async def _train(self) -> None:
        await self._prepare_dev()
        evaluated = await self._evaluate(0, self._initial_text, None)
        assert evaluated is not None  # the initial calibration raises instead
        initial, items = evaluated
        self._initial = self._best = initial
        self._best_items = items
        seen = [self._initial_text]
        stale = 0
        for round_no in range(1, self._spec.rounds + 1):
            best = self._best
            mistakes = collect_mistakes(self._best_items)
            if not mistakes:
                self._stop_reason = STOP_PERFECT
                return
            if not self._can_afford():
                self._stop_reason = STOP_BUDGET
                return
            assert self._reasoner is not None and best.metrics is not None
            request = ChecklistProposalRequest(
                skill_name=self._skill_name,
                checklist=best.checklist,
                mistakes=mistakes,
                metrics=best.metrics,
                k=self._spec.candidates_per_round,
            )
            proposals = await self._reasoner.propose_checklists(request)
            self._proposal_calls += 1
            improved = budget_hit = False
            for raw in proposals[: self._spec.candidates_per_round]:
                text, reason = vet_checklist(raw, seen)
                if reason is None and not self._can_afford():
                    reason, budget_hit = REJECT_BUDGET, True
                if reason is not None:
                    await self._reject(round_no, text, best.candidate_id, reason)
                    continue
                seen.append(text)
                evaluated = await self._evaluate(round_no, text, best.candidate_id)
                if evaluated is None:
                    continue
                candidate, cand_items = evaluated
                if beats(candidate, self._best):
                    self._best, self._best_items, improved = candidate, cand_items, True
            stale = 0 if improved else stale + 1
            await self._emit(
                TrainingEventType.ROUND,
                {
                    "round": round_no,
                    "proposals": len(proposals),
                    "improved": improved,
                    "best_candidate_id": self._best.candidate_id,
                    "best_reward": self._best.reward,
                    "vlm_calls": self._dev_calls,
                },
            )
            if budget_hit:
                self._stop_reason = STOP_BUDGET
                return
            if stale >= self._spec.patience:
                self._stop_reason = STOP_PATIENCE
                return
        self._stop_reason = STOP_ROUNDS

    async def _holdout(self) -> None:
        """Score the initial and the best checklist once each on the holdout subset."""
        assert self._initial is not None and self._best is not None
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
        cache = self._local_cache()
        if self._strategy.local_scorer is not None:

            async def _progress(done: int, total: int) -> None:
                await self._emit(
                    TrainingEventType.PROGRESS,
                    {"phase": PHASE_PATCHCORE, "split": "holdout", "done": done, "total": total},
                )

            await cache.observe_all(holdout, _progress)
        same = self._best.candidate_id == self._initial.candidate_id
        # The initial check may not eat into the best check's minimum need (format re-asks).
        best_reserve = 0 if same else planned_vlm_calls(holdout, self._strategy, cache)
        initial_metrics, _ = await self._score(
            holdout,
            cache,
            self._initial.checklist,
            phase=PHASE_HOLDOUT,
            candidate_id=self._initial.candidate_id,
            max_vlm_calls=self._remaining_calls() - best_reserve,
        )
        self._holdout_calls += initial_metrics.vlm_calls
        self._holdout_initial = initial_metrics
        if same:
            self._holdout_best = initial_metrics
        else:
            best_metrics, _ = await self._score(
                holdout,
                cache,
                self._best.checklist,
                phase=PHASE_HOLDOUT,
                candidate_id=self._best.candidate_id,
                max_vlm_calls=self._remaining_calls(),
            )
            self._holdout_calls += best_metrics.vlm_calls
            self._holdout_best = best_metrics
        await self._emit(
            TrainingEventType.HOLDOUT,
            {
                "holdout_initial": self._holdout_initial.model_dump(mode="json"),
                "holdout_best": self._holdout_best.model_dump(mode="json"),
                "best_candidate_id": self._best.candidate_id,
            },
        )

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


def training_finished_payload(report: TrainingReport) -> dict[str, Any]:
    return {
        "status": report.status.value,
        "error": report.error,
        "stop_reason": report.stop_reason,
        "initial_reward": report.initial.reward if report.initial else None,
        "best_reward": report.best.reward if report.best else None,
        "holdout_initial_reward": _reward(report.holdout_initial),
        "holdout_best_reward": _reward(report.holdout_best),
        "vlm_calls": report.vlm_calls,
    }


# --- terminal summary -----------------------------------------------------------------------


def _fmt(value: float | None) -> str:
    return f"{value:.4f}" if value is not None else "N/A"


def format_candidate_line(candidate: CandidateResult) -> str:
    if candidate.rejected_reason is not None:
        return (
            f"  round {candidate.round} candidate #{candidate.candidate_id}: "
            f"rejected ({candidate.rejected_reason})"
        )
    m = candidate.metrics
    fa = m.good_false_alarm_rate if m is not None else None
    threshold = (
        f" threshold={candidate.decision_threshold:.4f}"
        if candidate.decision_threshold is not None
        else ""
    )
    excluded = f" excluded ({candidate.excluded_reason})" if candidate.excluded_reason else ""
    return (
        f"  round {candidate.round} candidate #{candidate.candidate_id}: "
        f"reward={_fmt(candidate.reward)} false_alarm={_fmt(fa)} "
        f"vlm_calls={m.vlm_calls if m is not None else 0}{threshold}{excluded}"
    )


def _dev_reward_lines(report: TrainingReport) -> list[str]:
    """Dev reward per candidate and the running best reward per round (empty before scoring)."""
    if report.initial is None:
        return []
    lines = ["Dev rewards (balanced accuracy):", format_candidate_line(report.initial)]
    lines.extend(format_candidate_line(c) for c in report.candidates)
    rounds: dict[int, float | None] = {0: report.initial.reward}
    best_key = reward_key(report.initial.metrics)
    best_reward = report.initial.reward
    for cand in report.candidates:
        if cand.metrics is not None and reward_key(cand.metrics) > best_key:
            best_key, best_reward = reward_key(cand.metrics), cand.reward
        rounds[cand.round] = best_reward
    lines.append(
        "Best reward per round: "
        + ", ".join(f"r{r}={_fmt(v)}" for r, v in sorted(rounds.items()))
    )
    return lines


def _holdout_lines(report: TrainingReport) -> list[str]:
    """Initial vs best checklist metrics on the holdout split (empty when not evaluated)."""
    if report.holdout_initial is None or report.holdout_best is None:
        return []
    hi, hb = report.holdout_initial, report.holdout_best
    rows = [
        ("balanced_accuracy", hi.balanced_accuracy, hb.balanced_accuracy),
        ("accuracy", hi.accuracy, hb.accuracy),
        *(
            (f"recall[{kind}]", hi.recall_by_kind.get(kind), hb.recall_by_kind.get(kind))
            for kind in sorted(set(hi.recall_by_kind) | set(hb.recall_by_kind))
        ),
        ("good_false_alarm_rate", hi.good_false_alarm_rate, hb.good_false_alarm_rate),
    ]
    width = max(len(name) for name, _a, _b in rows)
    return [
        f"Holdout ({len(report.holdout_samples)} samples): initial -> best",
        *(f"  {name.ljust(width)} : {_fmt(a)} -> {_fmt(b)}" for name, a, b in rows),
    ]


def format_training_summary(report: TrainingReport, report_path: Path | None = None) -> str:
    spec = report.spec
    lines = [
        f"Prompt training {report.training_id} [{report.status.value}] "
        f"skill={spec.skill} category={spec.category} strategy={spec.strategy.value}",
        f"Stop reason: {report.stop_reason or '-'}; VLM calls {report.vlm_calls} "
        f"(cap {spec.max_vlm_calls}); proposal calls {report.proposal_calls}",
    ]
    if report.error:
        lines.append(f"Error: {report.error}")
    lines.extend(_dev_reward_lines(report))
    if report.best is not None:
        tag = (
            f"candidate #{report.best.candidate_id}" if report.improved else "initial checklist"
        )
        lines.append(f"Best: {tag} reward={_fmt(report.best.reward)}")
    lines.extend(_holdout_lines(report))
    if report_path is not None:
        lines.append(f"Report: {report_path}")
    return "\n".join(lines)


__all__ = [
    "PromptTrainer",
    "checked_training_id",
    "collect_mistakes",
    "format_candidate_line",
    "format_training_summary",
    "list_training_reports",
    "new_training_id",
    "read_training_report",
    "beats",
    "false_alarm_excess",
    "resolve_training_calibration",
    "resolve_training_split",
    "reward_key",
    "summarize_training",
    "training_events_path",
    "training_finished_payload",
    "training_report_path",
    "vet_checklist",
    "with_checklist",
    "write_training_report",
]
