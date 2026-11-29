"""Batch test value objects: spec, per-sample result, metrics, report, and progress event."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import ConfigDict, Field, model_validator

from src.schemas.common import (
    SKILL_NAME_PATTERN,
    AnomalyKind,
    BatchEventType,
    BatchItemStatus,
    BatchStatus,
    BatchStrategy,
    DecisionPolicy,
    ReferencePolicy,
    SampleLabel,
    SampleSplit,
    VisualHitSource,
    _FrozenModel,
)
from src.schemas.inspection import VisualCheckResult

BATCH_ID_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$"
MAX_BATCH_LIMIT = 1000
MAX_BATCH_CONCURRENCY = 8
MAX_CHECKLIST_CHARS = 4000

VLM_STRATEGIES: frozenset[BatchStrategy] = frozenset(
    {BatchStrategy.VLM, BatchStrategy.PATCHCORE_VLM}
)


class BatchSpec(_FrozenModel):
    """What to score and how. Empty filter lists mean "all values".

    ``checklist_skill`` and ``checklist_text`` are the two mutually exclusive checklist
    sources; strategies that call the VLM require exactly one of them.
    ``reference_policy`` picks the good image the VLM sees and ``decision`` how its answer
    becomes a call; their defaults (fixed, raw) are the behaviour of specs written before
    either field existed.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    dataset: str = Field(default="mvtec-loco", min_length=1, max_length=64)
    categories: list[str] = Field(default_factory=list)
    splits: list[SampleSplit] = Field(default_factory=lambda: [SampleSplit.DEV])
    labels: list[SampleLabel] = Field(default_factory=list)
    anomaly_kinds: list[AnomalyKind] = Field(default_factory=list)
    limit: int | None = Field(default=None, ge=1, le=MAX_BATCH_LIMIT)
    sample_seed: int = 42
    strategy: BatchStrategy = BatchStrategy.PATCHCORE
    checklist_skill: str | None = Field(default=None, pattern=SKILL_NAME_PATTERN)
    checklist_text: str | None = Field(default=None, max_length=MAX_CHECKLIST_CHARS)
    max_vlm_calls: int | None = Field(default=None, ge=0)
    concurrency: int = Field(default=1, ge=1, le=MAX_BATCH_CONCURRENCY)
    reference_policy: ReferencePolicy = ReferencePolicy.FIXED
    decision: DecisionPolicy = DecisionPolicy.RAW

    @model_validator(mode="after")
    def _validate_checklist_source(self) -> BatchSpec:
        text = self.checklist_text
        if text is not None and not text.strip():
            raise ValueError("checklist_text must not be blank")
        has_skill = self.checklist_skill is not None
        has_text = text is not None
        if has_skill and has_text:
            raise ValueError("checklist_skill and checklist_text are mutually exclusive")
        if self.strategy in VLM_STRATEGIES and not (has_skill or has_text):
            raise ValueError(
                f"strategy {self.strategy.value!r} requires checklist_skill or checklist_text"
            )
        if self.decision is DecisionPolicy.CALIBRATED and self.strategy not in VLM_STRATEGIES:
            raise ValueError("decision 'calibrated' needs a strategy that calls the VLM")
        return self


class BatchItemResult(_FrozenModel):
    """Outcome for one sample. ``predicted_defect`` is None unless status is SCORED.

    ``vlm_called``: the VLM re-check ran; ``vlm_requests``: model requests it actually sent
    (the format re-ask included), which is what ``BatchMetrics.vlm_calls`` sums.
    ``reference_id``: the good sample the VLM was shown; ``cache_hit``: the answer came from
    the observation cache (no request sent, no budget used).
    """

    sample_id: str
    category: str
    split: SampleSplit
    label: SampleLabel
    anomaly_kind: AnomalyKind
    status: BatchItemStatus
    predicted_defect: bool | None = None
    anomaly_score: float | None = None
    patchcore_score: float | None = None
    vlm: VisualCheckResult | None = None
    vlm_called: bool = False
    vlm_requests: int = Field(default=0, ge=0)
    hit_by: VisualHitSource | None = None
    latency_s: float = 0.0
    error: str | None = None
    reference_id: str | None = None
    cache_hit: bool = False


class BatchMetrics(_FrozenModel):
    """Confusion counts and rates over the evaluated items (unscored/error items excluded).

    Unparsed VLM answers count as errors (FP for good, FN for defect), as in the benchmarks.
    """

    n_total: int
    n_evaluated: int
    n_unscored: int
    n_error: int
    tp: int
    fp: int
    tn: int
    fn: int
    accuracy: float | None
    balanced_accuracy: float | None
    recall_by_kind: dict[str, float | None]
    good_false_alarm_rate: float | None
    auroc: float | None
    mean_latency_s: float | None
    vlm_calls: int
    unparsed: int
    cache_hits: int = 0


class BatchReport(_FrozenModel):
    batch_id: str = Field(pattern=BATCH_ID_PATTERN)
    spec: BatchSpec
    status: BatchStatus
    started_at: datetime
    finished_at: datetime | None = None
    patchcore_threshold: float | None = None
    vlm_min_confidence: float | None = None
    decision_threshold: float | None = None
    calibration_id: UUID | None = None
    references: list[str] = Field(default_factory=list)
    items: list[BatchItemResult] = Field(default_factory=list)
    metrics: BatchMetrics | None = None
    error: str | None = None


class BatchSummary(_FrozenModel):
    """History row: a report without its per-item results."""

    batch_id: str
    status: BatchStatus
    strategy: BatchStrategy
    dataset: str
    categories: list[str]
    started_at: datetime
    finished_at: datetime | None
    metrics: BatchMetrics | None


class BatchEvent(_FrozenModel):
    """One progress event, written as a JSONL line by the batch process and streamed via SSE."""

    batch_id: str
    seq: int
    type: BatchEventType
    payload: dict[str, Any]
    ts: datetime


__all__ = [
    "BATCH_ID_PATTERN",
    "MAX_BATCH_CONCURRENCY",
    "MAX_BATCH_LIMIT",
    "VLM_STRATEGIES",
    "BatchEvent",
    "BatchItemResult",
    "BatchMetrics",
    "BatchReport",
    "BatchSpec",
    "BatchSummary",
]
