"""Batch test: score a catalog subset with a registered strategy, local scorer first, then the VLM.

Ordering matters: every local (PatchCore / WinCLIP, torch) score is computed before the
reasoner (whose LLM router loads faiss) is created, which avoids the macOS faiss+torch OpenMP
crash. A local strategy with the calibrated decision first scores the category's calibration
set (train/good only) with the same scorer and stores its ``good_max`` threshold. The VLM
re-check always goes through ``Reasoner.visual_check`` (the online prompt and parser), and the
patchcore+vlm hit rule is the harness rule (``decide_visual_hit``) under the spec's
``DecisionRule``. With an observation store every VLM answer goes through ``ObservationCache``:
a cached answer is used without a request and without spending the VLM budget.
"""

from __future__ import annotations

import asyncio
import logging
import random
import re
import time
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Protocol
from uuid import uuid4

import numpy as np
from pydantic import BaseModel

from src.core.config import Settings, storage_path, write_atomic
from src.core.errors import BackendError, NotFoundError, ValidationError
from src.db.models import ScoreCalibration
from src.schemas.batch import (
    BATCH_ID_PATTERN,
    GENERIC_CHECKLIST_NAME,
    LOCAL_STRATEGIES,
    VLM_STRATEGIES,
    BatchEvent,
    BatchItemResult,
    BatchMetrics,
    BatchReport,
    BatchSpec,
    BatchSummary,
    MetricInterval,
)
from src.schemas.common import (
    AnomalyKind,
    BatchEventType,
    BatchItemStatus,
    BatchStatus,
    BatchStrategy,
    CalibrationMethod,
    DecisionPolicy,
    SampleLabel,
    TrainRole,
    VisualHitSource,
)
from src.schemas.dataset import SampleRecord
from src.schemas.inspection import VisualCheckRequest, VisualCheckResult
from src.schemas.llm import ModelIdentity
from src.services.datasets import DatasetCatalog, ImageVariant
from src.services.evaluation.benchmarks.base import (
    compute_auroc,
    deterministic_seed,
    select_patchcore_references,
    tally_predictions,
)
from src.services.evaluation.benchmarks.vlm_clients import observe_patchcore, vlm_anomaly_score
from src.services.evaluation.benchmarks.vlm_prompts import (
    PATCHCORE_NUM_REFERENCES,
    PATCHCORE_THRESHOLD,
)
from src.services.evaluation.intervals import metric_intervals
from src.services.evaluation.references import REFERENCE_SELECTORS
from src.services.inspection._mcp_client import (
    VlmRecheckMode,
    decide_visual_hit,
    needs_visual_recheck,
)
from src.services.llm.decision import (
    CALIBRATORS,
    CalibratedDecision,
    DecisionRule,
    RawDecision,
    calibration_scope,
    local_calibration_scope,
    make_decision_rule,
)
from src.services.llm.observations import ObservationCache, ObservationStore
from src.services.llm.reasoner import VISUAL_CHECK_MAX_REQUESTS, metered_visual_check
from src.services.skills import audit
from src.services.vision.base import VisionBackend
from src.services.vision.winclip import WINCLIP_THRESHOLD, WinClipScorer

if TYPE_CHECKING:
    from src.db.models import Skill
    from src.db.repos import Repositories
    from src.services.llm.reasoner import Reasoner

logger = logging.getLogger(__name__)

PHASE_PATCHCORE = "patchcore"
PHASE_LOCAL_CALIBRATION = "calibration"
PHASE_VLM = "vlm"
BUDGET_EXHAUSTED = "VLM call budget exhausted"
NOT_EVALUATED = "not evaluated (batch ended early)"
# The first VLM calls are run as a preflight: all of them failing alike fails the batch.
PREFLIGHT_CALLS = 3

_BATCH_ID_RE = re.compile(BATCH_ID_PATTERN)

EmitEvent = Callable[[BatchEvent], Awaitable[None]]


# --- ids and files ------------------------------------------------------------------------


def new_job_id(now: datetime | None = None) -> str:
    """Timestamped id shared by batch and prompt-training jobs."""
    stamp = (now or datetime.now(UTC)).strftime("%Y%m%dT%H%M%S")
    return f"{stamp}-{uuid4().hex[:8]}"


new_batch_id = new_job_id


def checked_job_id(job_id: str, kind: str = "batch") -> str:
    """Validate a job id (batch and training ids share one pattern and generator)."""
    if not _BATCH_ID_RE.fullmatch(job_id):
        raise ValidationError(f"Invalid {kind} id: {job_id!r}")
    return job_id


def checked_batch_id(batch_id: str) -> str:
    return checked_job_id(batch_id, "batch")


def batch_report_path(settings: Settings, batch_id: str) -> Path:
    return settings.batches_dir / f"{checked_batch_id(batch_id)}.json"


def batch_events_path(settings: Settings, batch_id: str) -> Path:
    return settings.batches_dir / f"{checked_batch_id(batch_id)}.events.jsonl"


def write_report(path: Path, report: BatchReport) -> None:
    write_atomic(path, (report.model_dump_json(indent=2) + "\n").encode("utf-8"))


def read_report(path: Path) -> BatchReport:
    if not path.is_file():
        raise NotFoundError(f"Batch report not found: {path.stem}")
    return BatchReport.model_validate_json(path.read_text(encoding="utf-8"))


def list_reports(batches_dir: Path) -> list[BatchSummary]:
    """History rows for every readable report, newest first."""
    summaries: list[BatchSummary] = []
    if not batches_dir.is_dir():
        return summaries
    for path in batches_dir.glob("*.json"):
        if not _BATCH_ID_RE.fullmatch(path.stem):
            continue
        try:
            report = read_report(path)
        except (OSError, ValueError) as exc:
            logger.warning("Skipping unreadable batch report %s: %s", path, exc)
            continue
        summaries.append(summarize(report))
    summaries.sort(key=lambda s: (s.started_at, s.batch_id), reverse=True)
    return summaries


def summarize(report: BatchReport) -> BatchSummary:
    return BatchSummary(
        batch_id=report.batch_id,
        status=report.status,
        strategy=report.spec.strategy,
        dataset=report.spec.dataset,
        categories=sorted({item.category for item in report.items})
        or list(report.spec.categories),
        started_at=report.started_at,
        finished_at=report.finished_at,
        metrics=report.metrics,
    )


class JsonlEventWriter:
    """Append each job event (batch or training) as one JSON line, flushed per event."""

    def __init__(self, path: Path) -> None:
        self._path = path
        path.parent.mkdir(parents=True, exist_ok=True)

    async def __call__(self, event: BaseModel) -> None:
        with self._path.open("a", encoding="utf-8") as fh:
            fh.write(event.model_dump_json() + "\n")
            fh.flush()


# --- metrics (the single implementation) ----------------------------------------------------


_EVALUATED_STATUSES = (BatchItemStatus.SCORED, BatchItemStatus.UNPARSED)


def _count_status(items: Sequence[BatchItemResult], status: BatchItemStatus) -> int:
    return sum(1 for i in items if i.status is status)


def _anomaly_kinds(evaluated: Sequence[BatchItemResult]) -> list[AnomalyKind]:
    """Distinct non-NONE anomaly kinds among evaluated items, sorted by value."""
    return sorted(
        {i.anomaly_kind for i in evaluated if i.anomaly_kind is not AnomalyKind.NONE},
        key=lambda k: k.value,
    )


def _batch_auroc(evaluated: Sequence[BatchItemResult]) -> float | None:
    """AUROC when every evaluated item has a score and both classes are present, else None."""
    scores = [i.anomaly_score for i in evaluated]
    labels = [1 if i.label is SampleLabel.DEFECT else 0 for i in evaluated]
    if not (evaluated and all(s is not None for s in scores) and 0 < sum(labels) < len(labels)):
        return None
    return compute_auroc(np.asarray(labels, dtype=np.int64), np.asarray(scores, dtype=np.float64))


def _mean_latency(items: Sequence[BatchItemResult]) -> float | None:
    timed = [i.latency_s for i in items if i.status is not BatchItemStatus.UNSCORED]
    return (sum(timed) / len(timed)) if timed else None


def compute_batch_metrics(items: Sequence[BatchItemResult]) -> BatchMetrics:
    """Confusion matrix and rates over SCORED/UNPARSED items via the shared benchmark tally,
    with 95% stratified bootstrap intervals (``intervals.metric_intervals``)."""
    evaluated = [i for i in items if i.status in _EVALUATED_STATUSES]
    intervals = metric_intervals(evaluated)
    tally = tally_predictions(
        (
            item.label is SampleLabel.DEFECT,
            item.predicted_defect if item.status is BatchItemStatus.SCORED else None,
            item.anomaly_kind,
        )
        for item in evaluated
    )
    return BatchMetrics(
        n_total=len(items),
        n_evaluated=len(evaluated),
        n_unscored=_count_status(items, BatchItemStatus.UNSCORED),
        n_error=_count_status(items, BatchItemStatus.ERROR),
        tp=tally.tp,
        fp=tally.fp,
        tn=tally.tn,
        fn=tally.fn,
        accuracy=tally.accuracy,
        balanced_accuracy=tally.balanced_accuracy,
        recall_by_kind={kind.value: tally.recall(kind) for kind in _anomaly_kinds(evaluated)},
        good_false_alarm_rate=tally.good_false_alarm_rate,
        auroc=_batch_auroc(evaluated),
        mean_latency_s=_mean_latency(items),
        vlm_calls=sum(i.vlm_requests for i in items),
        cache_hits=sum(1 for i in items if i.cache_hit),
        unparsed=sum(
            1
            for i in items
            if i.vlm_called and i.vlm is None and i.status is not BatchItemStatus.ERROR
        ),
        balanced_accuracy_ci=intervals.balanced_accuracy,
        recall_ci_by_kind=intervals.recall_by_kind,
        good_false_alarm_rate_ci=intervals.good_false_alarm_rate,
    )


# --- spec resolution ------------------------------------------------------------------------


@dataclass(frozen=True)
class ChecklistSource:
    """Checklist text plus the skill whose exemplar crop is shown to the VLM.

    The generic checklist has no skill and no exemplar (``exemplar_path`` None).
    """

    skill_name: str
    checklist: str
    exemplar_path: Path | None


@dataclass(frozen=True)
class ResolvedBatch:
    """A validated spec: samples, PatchCore references per category, and what the VLM sees.

    ``vlm_references`` maps each sample to the good image the VLM compares it with (chosen
    by the spec's reference policy); ``decision`` turns the VLM answer into a call.
    ``threshold`` is the local scorer's raw threshold; ``calibration_samples`` is the
    calibration set a local strategy with the calibrated decision scores first.
    """

    spec: BatchSpec
    samples: tuple[SampleRecord, ...]
    references: Mapping[str, tuple[SampleRecord, ...]]
    checklists: Mapping[str, ChecklistSource]
    threshold: float
    decision: DecisionRule
    vlm_references: Mapping[str, SampleRecord]
    calibration_samples: tuple[SampleRecord, ...] = ()


def select_samples(records: Sequence[SampleRecord], spec: BatchSpec) -> list[SampleRecord]:
    """Filter catalog records by the spec, then draw ``limit`` of them with ``sample_seed``."""
    available = {r.category for r in records}
    unknown = sorted(set(spec.categories) - available)
    if unknown:
        raise ValidationError(
            f"Unknown categories for {spec.dataset!r}: {unknown}; available: {sorted(available)}"
        )
    matched = [
        r
        for r in records
        if (not spec.categories or r.category in spec.categories)
        and (not spec.splits or r.split in spec.splits)
        and (not spec.labels or r.label in spec.labels)
        and (not spec.anomaly_kinds or r.anomaly_kind in spec.anomaly_kinds)
    ]
    if spec.limit is not None and len(matched) > spec.limit:
        rng = random.Random(deterministic_seed(spec.sample_seed, f"batch:{spec.dataset}"))
        matched = sorted(rng.sample(matched, spec.limit), key=lambda r: r.sample_id)
    return matched


def _skill_exemplar(skill: Skill, repo: Repositories, settings: Settings) -> Path:
    if skill.spec.exemplar_id is None:
        raise ValidationError(f"Skill {skill.spec.name!r} has no visual exemplar")
    exemplar = repo.get_exemplar(skill.spec.exemplar_id)
    return storage_path(exemplar.crop_uri, settings)


def _checklist_from_skill(
    skill_name: str,
    categories: Sequence[str],
    repo: Repositories,
    settings: Settings,
) -> tuple[dict[str, ChecklistSource], float | None]:
    """One named skill supplies checklist, exemplar and threshold for every category."""
    try:
        skill = repo.get_skill(skill_name)
    except NotFoundError as exc:
        raise ValidationError(f"Unknown skill: {skill_name!r}") from exc
    source = ChecklistSource(
        skill_name=skill.spec.name,
        checklist=skill.spec.description,
        exemplar_path=_skill_exemplar(skill, repo, settings),
    )
    return {cat: source for cat in categories}, skill.spec.threshold


def _exemplar_owner(skills: Sequence[Skill], process_type: str) -> Skill | None:
    """First (newest) skill of the process that has a visual exemplar."""
    return next(
        (
            s
            for s in skills
            if s.spec.process_type == process_type and s.spec.exemplar_id is not None
        ),
        None,
    )


def _checklist_from_text(
    checklist_text: str | None,
    categories: Sequence[str],
    samples: Sequence[SampleRecord],
    catalog: DatasetCatalog,
    repo: Repositories,
    settings: Settings,
) -> tuple[dict[str, ChecklistSource], float | None]:
    """Audited free-text checklist; each category borrows its process's newest exemplar."""
    text = (checklist_text or "").strip()
    findings = audit(text)
    if findings:
        rules = sorted({f.rule for f in findings})
        raise ValidationError(f"checklist_text rejected by the Skill audit (L3): {rules}")
    skills = sorted(repo.list_skills(), key=lambda s: s.created_at, reverse=True)
    sources: dict[str, ChecklistSource] = {}
    for cat in categories:
        process_type = catalog.process_type(next(r for r in samples if r.category == cat))
        owner = _exemplar_owner(skills, process_type)
        if owner is None:
            raise ValidationError(
                f"checklist_text needs a published visual skill for process {process_type!r} "
                f"(category {cat!r}) to supply the defect exemplar"
            )
        sources[cat] = ChecklistSource(
            skill_name=owner.spec.name,
            checklist=text,
            exemplar_path=_skill_exemplar(owner, repo, settings),
        )
    return sources, None


def load_generic_checklist(settings: Settings) -> str:
    """The built-in generic checklist (config/generic_checklist.txt), audited like any text."""
    path = settings.generic_checklist_file
    try:
        text = path.read_text(encoding="utf-8").strip()
    except OSError as exc:
        raise ValidationError(f"Cannot read the generic checklist {path}: {exc}") from exc
    if not text:
        raise ValidationError(f"The generic checklist {path} is empty")
    findings = audit(text)
    if findings:
        rules = sorted({f.rule for f in findings})
        raise ValidationError(f"The generic checklist is rejected by the Skill audit: {rules}")
    return text


def _checklist_generic(
    categories: Sequence[str], settings: Settings
) -> tuple[dict[str, ChecklistSource], float | None]:
    """The generic checklist for every category: no skill, no exemplar."""
    source = ChecklistSource(
        skill_name=GENERIC_CHECKLIST_NAME,
        checklist=load_generic_checklist(settings),
        exemplar_path=None,
    )
    return {cat: source for cat in categories}, None


def _resolve_checklists(
    spec: BatchSpec,
    samples: Sequence[SampleRecord],
    catalog: DatasetCatalog,
    repo: Repositories,
    settings: Settings,
) -> tuple[dict[str, ChecklistSource], float | None]:
    categories = sorted({r.category for r in samples})
    if spec.checklist_skill is not None:
        return _checklist_from_skill(spec.checklist_skill, categories, repo, settings)
    if spec.checklist_generic:
        return _checklist_generic(categories, settings)
    return _checklist_from_text(spec.checklist_text, categories, samples, catalog, repo, settings)


def _resolve_decision(
    spec: BatchSpec,
    checklists: Mapping[str, ChecklistSource],
    repo: Repositories,
    settings: Settings,
    identity: ModelIdentity | None,
) -> DecisionRule:
    """The VLM decision rule; ``calibrated`` needs the newest calibration of its scope made
    on the batch's (single) category. A local strategy has no VLM answer: raw here."""
    if spec.decision is DecisionPolicy.RAW or spec.strategy not in VLM_STRATEGIES:
        return make_decision_rule(DecisionPolicy.RAW, settings, None)
    if identity is None:
        raise ValidationError("decision 'calibrated' needs the LLM provider, model and effort")
    texts = {source.checklist for source in checklists.values()}
    if len(texts) != 1 or len(checklists) != 1:
        raise ValidationError(
            "decision 'calibrated' needs a single category and checklist for the batch"
        )
    scope = calibration_scope(texts.pop(), identity, spec.reference_policy)
    (category,) = checklists
    return make_decision_rule(
        spec.decision, settings, repo.latest_calibration(scope, category)
    )


def _local_calibration_set(
    spec: BatchSpec, chosen: Sequence[SampleRecord], catalog: DatasetCatalog
) -> tuple[SampleRecord, ...]:
    """The calibration set a calibrated local strategy scores first (one category only)."""
    if spec.decision is not DecisionPolicy.CALIBRATED or spec.strategy not in LOCAL_STRATEGIES:
        return ()
    categories = sorted({r.category for r in chosen})
    if len(categories) != 1:
        raise ValidationError("decision 'calibrated' needs a single category for the batch")
    calibration = catalog.train_good(spec.dataset, categories[0], TrainRole.CALIBRATION)
    if not calibration:
        raise ValidationError(
            f"Category {categories[0]!r} of {spec.dataset!r} has no calibration set "
            "(it needs more than 40 train/good images)"
        )
    return calibration


# Raw threshold of each strategy's local score (PatchCore's is overridden by a skill's).
LOCAL_THRESHOLDS: dict[BatchStrategy, float] = {
    BatchStrategy.PATCHCORE: PATCHCORE_THRESHOLD,
    BatchStrategy.PATCHCORE_VLM: PATCHCORE_THRESHOLD,
    BatchStrategy.WINCLIP: WINCLIP_THRESHOLD,
}


def resolve_batch(
    spec: BatchSpec,
    catalog: DatasetCatalog,
    repo: Repositories,
    settings: Settings,
    identity: ModelIdentity | None = None,
    *,
    samples: Sequence[SampleRecord] | None = None,
) -> ResolvedBatch:
    """Validate a spec against the catalog and registry (no torch, no LLM).

    ``samples`` replaces the spec's filters (the calibration run scores its calibration set);
    ``identity`` is the model that will answer, needed only by the calibrated decision.
    """
    try:
        records = catalog.records(spec.dataset)
    except NotFoundError as exc:
        raise ValidationError(str(exc)) from exc
    chosen = list(samples) if samples is not None else select_samples(records, spec)
    if not chosen:
        raise ValidationError("No samples match the batch filters")

    sample_ids = {r.sample_id for r in chosen}
    pools: dict[str, tuple[SampleRecord, ...]] = {}
    references: dict[str, tuple[SampleRecord, ...]] = {}
    for cat in sorted({r.category for r in chosen}):
        pools[cat] = tuple(
            r
            for r in catalog.train_good(spec.dataset, cat, TrainRole.REFERENCE)
            if r.sample_id not in sample_ids
        )
        refs = select_patchcore_references(
            pools[cat], cat, seed=spec.sample_seed, n_refs=PATCHCORE_NUM_REFERENCES
        )
        if len(refs) < 2:
            raise ValidationError(
                f"Category {cat!r} needs at least 2 reference-pool images outside the batch"
            )
        references[cat] = refs

    checklists: dict[str, ChecklistSource] = {}
    threshold: float | None = LOCAL_THRESHOLDS.get(spec.strategy)
    vlm_references: dict[str, SampleRecord] = {}
    if spec.strategy in VLM_STRATEGIES:
        checklists, threshold = _resolve_checklists(spec, chosen, catalog, repo, settings)
        selector = REFERENCE_SELECTORS[spec.reference_policy](repo)
        vlm_references = selector.select(
            chosen, pools, {cat: refs[0] for cat, refs in references.items()}
        )
    return ResolvedBatch(
        spec=spec,
        samples=tuple(chosen),
        references=references,
        checklists=checklists,
        threshold=threshold if threshold is not None else PATCHCORE_THRESHOLD,
        decision=_resolve_decision(spec, checklists, repo, settings, identity),
        vlm_references=vlm_references,
        calibration_samples=_local_calibration_set(spec, chosen, catalog),
    )


# --- scoring strategies (Strategy + Registry) -----------------------------------------------


@dataclass(frozen=True)
class Decision:
    status: BatchItemStatus
    predicted_defect: bool | None
    hit_by: VisualHitSource | None


class ScoringStrategy(Protocol):
    """How one sample becomes a prediction from a local score and/or the VLM re-check.

    ``local_scorer`` names the entry of ``LOCAL_SCORERS`` scored first (None: VLM only).
    """

    name: BatchStrategy
    local_scorer: str | None

    def needs_vlm(self, locate_matched: bool) -> bool: ...

    def decide(
        self,
        locate_matched: bool,
        check: VisualCheckResult | None,
        *,
        rule: DecisionRule,
    ) -> Decision: ...


class LocalScoring:
    """A local scorer alone (PatchCore, WinCLIP): its thresholded score is the call."""

    def __init__(self, name: BatchStrategy, local_scorer: str) -> None:
        self.name = name
        self.local_scorer: str | None = local_scorer

    def needs_vlm(self, locate_matched: bool) -> bool:
        del locate_matched
        return False

    def decide(
        self,
        locate_matched: bool,
        check: VisualCheckResult | None,
        *,
        rule: DecisionRule,
    ) -> Decision:
        del check, rule
        return Decision(
            BatchItemStatus.SCORED, locate_matched, "locate" if locate_matched else None
        )


class VlmScoring:
    """VLM + checklist alone: an unparsed answer is kept and counted as an error."""

    name = BatchStrategy.VLM
    local_scorer: str | None = None

    def needs_vlm(self, locate_matched: bool) -> bool:
        del locate_matched
        return True

    def decide(
        self,
        locate_matched: bool,
        check: VisualCheckResult | None,
        *,
        rule: DecisionRule,
    ) -> Decision:
        del locate_matched
        if check is None:
            return Decision(BatchItemStatus.UNPARSED, None, None)
        visual = decide_visual_hit(False, check, rule=rule)
        return Decision(BatchItemStatus.SCORED, visual.hit, visual.hit_by)


class PatchCoreVlmScoring:
    """PatchCore then the VLM re-check, with the harness re-check mode and hit rule."""

    name = BatchStrategy.PATCHCORE_VLM
    local_scorer: str | None = "patchcore"

    def __init__(self, mode: VlmRecheckMode) -> None:
        self._mode: VlmRecheckMode = mode

    def needs_vlm(self, locate_matched: bool) -> bool:
        return needs_visual_recheck(self._mode, locate_matched)

    def decide(
        self,
        locate_matched: bool,
        check: VisualCheckResult | None,
        *,
        rule: DecisionRule,
    ) -> Decision:
        visual = decide_visual_hit(locate_matched, check, rule=rule)
        return Decision(BatchItemStatus.SCORED, visual.hit, visual.hit_by)


def _recheck_mode(settings: Settings) -> VlmRecheckMode:
    # The batch asked for the VLM explicitly, so "off" falls back to the default on_miss.
    return "on_miss" if settings.vlm_recheck == "off" else settings.vlm_recheck


SCORING_STRATEGIES: dict[BatchStrategy, Callable[[Settings], ScoringStrategy]] = {
    BatchStrategy.PATCHCORE: lambda _settings: LocalScoring(BatchStrategy.PATCHCORE, "patchcore"),
    BatchStrategy.WINCLIP: lambda _settings: LocalScoring(BatchStrategy.WINCLIP, "winclip"),
    BatchStrategy.VLM: lambda _settings: VlmScoring(),
    BatchStrategy.PATCHCORE_VLM: lambda settings: PatchCoreVlmScoring(_recheck_mode(settings)),
}


# --- local scorers (Strategy + Adapter) -----------------------------------------------------


class LocalScorer(Protocol):
    """An image anomaly score in [0, 1] computed on this machine (no VLM).

    ``scorer_id`` names the model in a calibration scope, e.g. ``patchcore:wrn50``.
    """

    scorer_id: str

    def score(self, query: Path, category: str, references: Sequence[Path]) -> float: ...


PATCHCORE_SCORER_ID = "patchcore:wrn50"


class PatchCoreScorer:
    """Adapter: a PatchCore VisionBackend scored against the category's good references."""

    scorer_id = PATCHCORE_SCORER_ID

    def __init__(self, backend: VisionBackend) -> None:
        self._backend = backend

    def score(self, query: Path, category: str, references: Sequence[Path]) -> float:
        del category
        refs = list(references)
        _bbox, score, _elapsed = observe_patchcore(self._backend, query, refs[0], refs)
        return score


LocalScorerFactory = Callable[[], LocalScorer]


# --- local observations (computed once per sample) -------------------------------------


@dataclass
class _Located:
    score: float
    matched: bool
    elapsed: float


@dataclass(frozen=True)
class LocalObservation:
    """One sample's local score (or failure); independent of checklist and threshold."""

    score: float | None
    elapsed: float
    error: str | None = None


class LocalScoreCache:
    """Scores each sample at most once, so every checklist evaluated on it reuses the score.

    The scorer is created lazily on the first miss (torch is imported only then).
    """

    def __init__(self, catalog: DatasetCatalog, scorer_factory: LocalScorerFactory) -> None:
        self._catalog = catalog
        self._factory = scorer_factory
        self._scorer: LocalScorer | None = None
        self._observations: dict[str, LocalObservation] = {}

    def _image(self, record: SampleRecord) -> Path:
        return self._catalog.image_path(record.dataset, record.sample_id, ImageVariant.THUMB)

    @property
    def scorer(self) -> LocalScorer:
        if self._scorer is None:
            self._scorer = self._factory()
        return self._scorer

    def get(self, sample_id: str) -> LocalObservation | None:
        return self._observations.get(sample_id)

    async def observe(
        self, record: SampleRecord, references: Sequence[SampleRecord]
    ) -> LocalObservation:
        cached = self._observations.get(record.sample_id)
        if cached is not None:
            return cached
        scorer = self.scorer
        refs = [self._image(r) for r in references]
        t0 = time.perf_counter()
        try:
            score = await asyncio.to_thread(
                scorer.score, self._image(record), record.category, refs
            )
        except Exception as exc:
            logger.warning("%s failed on %s: %s", scorer.scorer_id, record.sample_id, exc)
            message = str(exc) or type(exc).__name__
            obs = LocalObservation(score=None, elapsed=time.perf_counter() - t0, error=message)
        else:
            obs = LocalObservation(score=float(score), elapsed=time.perf_counter() - t0)
        self._observations[record.sample_id] = obs
        return obs

    async def observe_all(
        self,
        resolved: ResolvedBatch,
        on_progress: Callable[[int, int], Awaitable[None]] | None = None,
    ) -> None:
        total = len(resolved.samples)
        for done, record in enumerate(resolved.samples, start=1):
            await self.observe(record, resolved.references[record.category])
            if on_progress is not None:
                await on_progress(done, total)


def planned_vlm_calls(
    resolved: ResolvedBatch, strategy: ScoringStrategy, cache: LocalScoreCache
) -> int:
    """Samples a run over ``resolved`` sends to the VLM once ``cache`` holds every sample.

    It is the minimum request count: each such sample sends one request, plus one more when
    the reply needs the format re-ask.
    """
    if strategy.local_scorer is None:
        return len(resolved.samples)
    total = 0
    for record in resolved.samples:
        obs = cache.get(record.sample_id)
        if obs is None:
            raise ValidationError(f"Local score missing for {record.sample_id}")
        if obs.score is not None and strategy.needs_vlm(obs.score >= resolved.threshold):
            total += 1
    return total


# --- runner ---------------------------------------------------------------------------------


class _RequestLedger:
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


class CalibrationStore(Protocol):
    def add_calibration(self, calibration: ScoreCalibration) -> ScoreCalibration: ...


def local_scorer_factories(
    patchcore_factory: Callable[[], VisionBackend],
    winclip_factory: LocalScorerFactory | None = None,
) -> dict[str, LocalScorerFactory]:
    """Registry: local scorer name (``ScoringStrategy.local_scorer``) -> lazy factory."""
    return {
        "patchcore": lambda: PatchCoreScorer(patchcore_factory()),
        "winclip": winclip_factory if winclip_factory is not None else WinClipScorer,
    }


def _unused_scorer() -> LocalScorer:
    raise ValidationError("This strategy has no local scorer")


class BatchRunner:
    """Scores a resolved batch: the local scorer over every sample, then lazily the VLM.

    ``calibrations`` stores the ``good_max`` threshold a calibrated local strategy computes
    on the calibration set at run time (scope: the scorer id).
    """

    def __init__(
        self,
        settings: Settings,
        catalog: DatasetCatalog,
        resolved: ResolvedBatch,
        *,
        patchcore_factory: Callable[[], VisionBackend],
        reasoner_factory: Callable[[], Reasoner],
        winclip_factory: LocalScorerFactory | None = None,
        batch_id: str | None = None,
        emit: EmitEvent | None = None,
        report_path: Path | None = None,
        local_cache: LocalScoreCache | None = None,
        persist: bool = True,
        observations: ObservationStore | None = None,
        calibrations: CalibrationStore | None = None,
    ) -> None:
        self._settings = settings
        self._catalog = catalog
        self._resolved = resolved
        self._spec = resolved.spec
        self._strategy = SCORING_STRATEGIES[self._spec.strategy](settings)
        scorer_factory = (
            local_scorer_factories(patchcore_factory, winclip_factory)[self._strategy.local_scorer]
            if self._strategy.local_scorer is not None
            else _unused_scorer
        )
        self._local = (
            local_cache if local_cache is not None else LocalScoreCache(catalog, scorer_factory)
        )
        self._local_rule: DecisionRule = RawDecision(resolved.threshold)
        self._calibrations = calibrations
        self._persist = persist
        self._reasoner_factory = reasoner_factory
        self._observations = observations
        self.batch_id = checked_batch_id(batch_id) if batch_id else new_batch_id()
        self._emit_sink = emit
        self._report_path = (
            report_path if report_path is not None else batch_report_path(settings, self.batch_id)
        )
        self._seq = 0
        self._results: dict[str, BatchItemResult] = {}
        self._started_at = datetime.now(UTC)

    @property
    def report_path(self) -> Path:
        return self._report_path

    def _image(self, record: SampleRecord) -> Path:
        return self._catalog.image_path(record.dataset, record.sample_id, ImageVariant.THUMB)

    async def _emit(self, event_type: BatchEventType, payload: dict[str, object]) -> None:
        if self._emit_sink is None:
            return
        self._seq += 1
        await self._emit_sink(
            BatchEvent(
                batch_id=self.batch_id,
                seq=self._seq,
                type=event_type,
                payload=dict(payload),
                ts=datetime.now(UTC),
            )
        )

    async def _finish(
        self,
        record: SampleRecord,
        status: BatchItemStatus,
        *,
        predicted: bool | None = None,
        anomaly_score: float | None = None,
        located: _Located | None = None,
        check: VisualCheckResult | None = None,
        vlm_called: bool = False,
        vlm_requests: int = 0,
        hit_by: VisualHitSource | None = None,
        latency_s: float = 0.0,
        error: str | None = None,
        cache_hit: bool = False,
    ) -> None:
        reference = self._resolved.vlm_references.get(record.sample_id) if vlm_called else None
        item = BatchItemResult(
            sample_id=record.sample_id,
            category=record.category,
            split=record.split,
            label=record.label,
            anomaly_kind=record.anomaly_kind,
            status=status,
            predicted_defect=predicted if status is BatchItemStatus.SCORED else None,
            anomaly_score=anomaly_score,
            patchcore_score=(
                located.score
                if located is not None and self._strategy.local_scorer == "patchcore"
                else None
            ),
            vlm=check,
            vlm_called=vlm_called,
            vlm_requests=vlm_requests,
            hit_by=hit_by,
            latency_s=round(latency_s, 6),
            error=error,
            reference_id=reference.sample_id if reference is not None else None,
            cache_hit=cache_hit,
        )
        self._results[record.sample_id] = item
        await self._emit(
            BatchEventType.ITEM,
            {
                "item": item.model_dump(mode="json"),
                "done": len(self._results),
                "total": len(self._resolved.samples),
            },
        )

    async def _decide(
        self,
        record: SampleRecord,
        located: _Located | None,
        check: VisualCheckResult | None,
        *,
        vlm_requests: int | None,
        latency_s: float,
        cache_hit: bool = False,
    ) -> None:
        """Decide and record one sample; ``vlm_requests`` is None when the VLM was not run."""
        matched = located.matched if located is not None else False
        decision = self._strategy.decide(matched, check, rule=self._resolved.decision)
        score = located.score if located is not None else vlm_anomaly_score(check)
        await self._finish(
            record,
            decision.status,
            predicted=decision.predicted_defect,
            anomaly_score=score,
            located=located,
            check=check,
            vlm_called=vlm_requests is not None,
            vlm_requests=vlm_requests or 0,
            hit_by=decision.hit_by,
            latency_s=latency_s,
            cache_hit=cache_hit,
        )

    async def _calibrate_local(self) -> None:
        """Score the calibration set with the local scorer and keep its good_max threshold."""
        samples = self._resolved.calibration_samples
        scores: list[tuple[str, float]] = []
        for done, record in enumerate(samples, start=1):
            observed = await self._local.observe(record, self._resolved.references[record.category])
            if observed.score is not None:
                scores.append((record.sample_id, observed.score))
            await self._emit(
                BatchEventType.PROGRESS,
                {"phase": PHASE_LOCAL_CALIBRATION, "done": done, "total": len(samples)},
            )
        method = CalibrationMethod.GOOD_MAX
        calibration = ScoreCalibration(
            calibration_id=uuid4(),
            scope=local_calibration_scope(self._local.scorer.scorer_id),
            method=method,
            threshold=CALIBRATORS[method]([score for _sid, score in scores]),
            dataset=self._spec.dataset,
            category=samples[0].category,
            sample_ids=[sid for sid, _score in scores],
            created_at=datetime.now(UTC),
        )
        if self._calibrations is not None:
            calibration = await asyncio.to_thread(self._calibrations.add_calibration, calibration)
        self._local_rule = CalibratedDecision(calibration)

    async def _local_phase(self) -> dict[str, _Located]:
        if self._resolved.calibration_samples:
            await self._calibrate_local()
        located: dict[str, _Located] = {}
        samples = self._resolved.samples
        for done, record in enumerate(samples, start=1):
            observed = await self._local.observe(
                record, self._resolved.references[record.category]
            )
            if observed.score is None:
                await self._finish(
                    record,
                    BatchItemStatus.ERROR,
                    latency_s=observed.elapsed,
                    error=observed.error or "local scorer failed",
                )
            else:
                matched = self._local_rule.score_defect(observed.score)
                obs = _Located(score=observed.score, matched=matched, elapsed=observed.elapsed)
                located[record.sample_id] = obs
                if not self._strategy.needs_vlm(obs.matched):
                    await self._decide(record, obs, None, vlm_requests=None, latency_s=obs.elapsed)
            await self._emit(
                BatchEventType.PROGRESS,
                {"phase": PHASE_PATCHCORE, "done": done, "total": len(samples)},
            )
        return located

    def _visual_request(self, record: SampleRecord) -> VisualCheckRequest:
        source = self._resolved.checklists[record.category]
        return VisualCheckRequest(
            query_path=self._image(record),
            exemplar_path=source.exemplar_path,
            reference_path=self._image(self._resolved.vlm_references[record.sample_id]),
            skill_name=source.skill_name,
            checklist=source.checklist,
        )

    async def _vlm_phase(self, located: Mapping[str, _Located]) -> None:
        pending = [r for r in self._resolved.samples if r.sample_id not in self._results]
        if not pending:
            return
        budget = self._spec.max_vlm_calls
        # With a cache the reasoner is needed first: its model identity is part of the key.
        reasoner = self._reasoner_factory() if self._observations is not None else None
        cache = (
            ObservationCache(reasoner, self._observations)
            if reasoner is not None and self._observations is not None
            else None
        )
        allowed = await self._within_budget(pending, budget, cache)
        kept = {r.sample_id for r in allowed}
        for record in pending:
            if record.sample_id not in kept:
                await self._unscored(record, located.get(record.sample_id))
        if not allowed:
            return
        if reasoner is None:
            reasoner = self._reasoner_factory()  # created only now: after every PatchCore score
        semaphore = asyncio.Semaphore(self._spec.concurrency)
        ledger = _RequestLedger(budget)
        done = 0

        async def _progress() -> None:
            nonlocal done
            done += 1
            await self._emit(
                BatchEventType.PROGRESS,
                {"phase": PHASE_VLM, "done": done, "total": len(allowed)},
            )

        async def _check(record: SampleRecord) -> None:
            obs = located.get(record.sample_id)
            request = self._visual_request(record)
            if cache is not None:
                t0 = time.perf_counter()
                cached = await cache.lookup(request)
                if cached is not None:  # no request sent, no budget spent
                    latency = time.perf_counter() - t0 + (obs.elapsed if obs is not None else 0.0)
                    await self._decide(
                        record, obs, cached, vlm_requests=0, latency_s=latency, cache_hit=True
                    )
                    await _progress()
                    return
            async with semaphore:
                grant = await ledger.reserve()
                if grant == 0:
                    await self._unscored(record, obs)
                    return
                t0 = time.perf_counter()
                sent = grant  # if cancelled mid-call, charge the whole grant
                try:
                    with metered_visual_check(grant) as meter:
                        try:
                            check = await (
                                cache.observe(request)
                                if cache is not None
                                else reasoner.visual_check(request)
                            )
                        except asyncio.CancelledError:
                            raise
                        except Exception as exc:  # visual_check should never raise
                            logger.warning(
                                "VLM re-check failed on %s: %s", record.sample_id, exc
                            )
                            meter.fail(exc)
                            check = None
                    sent = min(meter.requests, grant)
                finally:
                    await ledger.settle(grant, sent)
                elapsed = time.perf_counter() - t0
            latency = elapsed + (obs.elapsed if obs is not None else 0.0)
            if meter.error is not None:  # the call itself failed: an error, not "unparsed"
                await self._finish(
                    record,
                    BatchItemStatus.ERROR,
                    located=obs,
                    anomaly_score=obs.score if obs is not None else None,
                    vlm_called=True,
                    vlm_requests=sent,
                    latency_s=latency,
                    error=meter.error,
                )
            else:
                await self._decide(record, obs, check, vlm_requests=sent, latency_s=latency)
            await _progress()

        probe, rest = allowed[:PREFLIGHT_CALLS], allowed[PREFLIGHT_CALLS:]
        await asyncio.gather(*(_check(r) for r in probe))
        self._check_preflight(probe)
        await asyncio.gather(*(_check(r) for r in rest))

    async def _within_budget(
        self,
        pending: Sequence[SampleRecord],
        budget: int | None,
        cache: ObservationCache | None,
    ) -> list[SampleRecord]:
        """Samples that may run: each uncached one sends at least one request, so at most
        ``budget`` of them run; a cached one sends none and always runs (order kept)."""
        if budget is None:
            return list(pending)
        if cache is None:
            return list(pending[:budget])
        allowed: list[SampleRecord] = []
        uncached = 0
        for record in pending:
            if await cache.lookup(self._visual_request(record)) is not None:
                allowed.append(record)
            elif uncached < budget:
                uncached += 1
                allowed.append(record)
        return allowed

    def _check_preflight(self, probe: Sequence[SampleRecord]) -> None:
        """Fail the batch when every preflight call failed with one and the same error."""
        if len(probe) < PREFLIGHT_CALLS:
            return
        items = [self._results[r.sample_id] for r in probe]
        errors = {item.error for item in items}
        if all(item.status is BatchItemStatus.ERROR for item in items) and len(errors) == 1:
            raise BackendError(
                f"VLM preflight: the first {PREFLIGHT_CALLS} calls all failed with: "
                f"{errors.pop()}"
            )

    async def _unscored(self, record: SampleRecord, obs: _Located | None) -> None:
        await self._finish(
            record,
            BatchItemStatus.UNSCORED,
            located=obs,
            anomaly_score=obs.score if obs is not None else None,
            error=BUDGET_EXHAUSTED,
        )

    @property
    def _final_rule(self) -> DecisionRule:
        """The rule of the final call: the VLM's when the strategy calls it, else the local."""
        if self._spec.strategy in VLM_STRATEGIES:
            return self._resolved.decision
        return self._local_rule

    def _report(self, status: BatchStatus, error: str | None = None) -> BatchReport:
        items = [
            self._results.get(r.sample_id)
            or BatchItemResult(
                sample_id=r.sample_id,
                category=r.category,
                split=r.split,
                label=r.label,
                anomaly_kind=r.anomaly_kind,
                status=BatchItemStatus.UNSCORED,
                error=NOT_EVALUATED,
            )
            for r in self._resolved.samples
        ]
        running = status is BatchStatus.RUNNING
        return BatchReport(
            batch_id=self.batch_id,
            spec=self._spec,
            status=status,
            started_at=self._started_at,
            finished_at=None if running else datetime.now(UTC),
            patchcore_threshold=(
                self._local_rule.threshold
                if self._strategy.local_scorer == "patchcore"
                else None
            ),
            vlm_min_confidence=(
                self._settings.vlm_min_confidence
                if self._spec.strategy in VLM_STRATEGIES
                else None
            ),
            decision_threshold=self._final_rule.threshold,
            calibration_id=self._final_rule.calibration_id,
            references=[
                r.sample_id for refs in self._resolved.references.values() for r in refs
            ],
            items=[] if running else items,
            metrics=None if running else compute_batch_metrics(items),
            error=error,
        )

    async def run(self) -> BatchReport:
        """Run every phase and write the report; cancellation yields a CANCELLED report.

        With ``persist=False`` (prompt-training candidates) nothing is written to disk and a
        cancellation propagates to the caller after the CANCELLED report is built.
        """
        self._started_at = datetime.now(UTC)
        if self._persist:
            write_report(self._report_path, self._report(BatchStatus.RUNNING))
        await self._emit(
            BatchEventType.STARTED,
            {
                "strategy": self._spec.strategy.value,
                "total": len(self._resolved.samples),
                "samples": [
                    r.model_dump(
                        mode="json",
                        include={"sample_id", "category", "split", "label", "anomaly_kind"},
                    )
                    for r in self._resolved.samples
                ],
            },
        )
        status = BatchStatus.COMPLETED
        error: str | None = None
        try:
            located = await self._local_phase() if self._strategy.local_scorer is not None else {}
            await self._vlm_phase(located)
        except asyncio.CancelledError:
            if not self._persist:
                raise
            status = BatchStatus.CANCELLED
        except Exception as exc:
            if not self._persist:
                raise
            logger.exception("Batch %s failed", self.batch_id)
            status, error = BatchStatus.FAILED, f"{type(exc).__name__}: {exc}"
        report = self._report(status, error)
        if self._persist:
            write_report(self._report_path, report)
        await self._emit(
            BatchEventType.FINISHED,
            {
                "status": status.value,
                "error": error,
                "metrics": report.metrics.model_dump(mode="json") if report.metrics else None,
            },
        )
        return report


# --- terminal summary -----------------------------------------------------------------------


def _fmt(value: float | None, digits: int = 4) -> str:
    return f"{value:.{digits}f}" if value is not None else "N/A"


def _ci(value: float | None, interval: MetricInterval | None) -> str:
    if interval is None:
        return _fmt(value)
    return f"{_fmt(value)} [{interval.low:.4f}, {interval.high:.4f}]"


def format_batch_summary(report: BatchReport, report_path: Path | None = None) -> str:
    m = report.metrics
    lines = [
        f"Batch {report.batch_id} [{report.status.value}] strategy={report.spec.strategy.value} "
        f"dataset={report.spec.dataset} reference={report.spec.reference_policy.value} "
        f"decision={report.spec.decision.value}",
    ]
    if report.decision_threshold is not None:
        lines.append(
            f"Decision threshold: {report.decision_threshold:.4f}"
            + (f" (calibration {report.calibration_id})" if report.calibration_id else "")
        )
    if report.error:
        lines.append(f"Error: {report.error}")
    if m is not None:
        rows = [
            ("samples (total/evaluated/unscored/error)",
             f"{m.n_total}/{m.n_evaluated}/{m.n_unscored}/{m.n_error}"),
            ("TP/FP/TN/FN", f"{m.tp}/{m.fp}/{m.tn}/{m.fn}"),
            ("accuracy", _fmt(m.accuracy)),
            ("balanced_accuracy [95% CI]", _ci(m.balanced_accuracy, m.balanced_accuracy_ci)),
            *(
                (f"recall[{kind}] [95% CI]", _ci(val, m.recall_ci_by_kind.get(kind)))
                for kind, val in m.recall_by_kind.items()
            ),
            (
                "good_false_alarm_rate [95% CI]",
                _ci(m.good_false_alarm_rate, m.good_false_alarm_rate_ci),
            ),
            ("auroc", _fmt(m.auroc)),
            ("mean_latency_s", _fmt(m.mean_latency_s, 3)),
            ("vlm_calls / unparsed", f"{m.vlm_calls} / {m.unparsed}"),
            ("cache_hits", str(m.cache_hits)),
        ]
        width = max(len(k) for k, _ in rows)
        lines.extend(f"  {k.ljust(width)} : {v}" for k, v in rows)
    if report_path is not None:
        lines.append(f"Report: {report_path}")
    return "\n".join(lines)


__all__ = [
    "SCORING_STRATEGIES",
    "BatchRunner",
    "ChecklistSource",
    "Decision",
    "JsonlEventWriter",
    "PATCHCORE_SCORER_ID",
    "LOCAL_THRESHOLDS",
    "CalibrationStore",
    "LocalObservation",
    "LocalScoreCache",
    "LocalScorer",
    "LocalScoring",
    "PatchCoreScorer",
    "PatchCoreVlmScoring",
    "ResolvedBatch",
    "ScoringStrategy",
    "VlmScoring",
    "batch_events_path",
    "batch_report_path",
    "checked_batch_id",
    "checked_job_id",
    "compute_batch_metrics",
    "format_batch_summary",
    "list_reports",
    "load_generic_checklist",
    "local_scorer_factories",
    "new_batch_id",
    "new_job_id",
    "planned_vlm_calls",
    "read_report",
    "resolve_batch",
    "select_samples",
    "summarize",
    "write_report",
]
