"""Prompt training value objects: spec, proposal request, candidate, report, summary, event.

Prompt training is a search over checklist (VLM prompt) texts with the batch-test score as the
reward; it never updates model weights. Status values reuse ``BatchStatus``.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import ConfigDict, Field, model_validator

from src.schemas.batch import (
    BATCH_ID_PATTERN,
    MAX_BATCH_CONCURRENCY,
    MAX_BATCH_LIMIT,
    VLM_STRATEGIES,
    BatchMetrics,
)
from src.schemas.common import (
    SKILL_NAME_PATTERN,
    AnomalyKind,
    BatchStatus,
    BatchStrategy,
    DecisionPolicy,
    ReferencePolicy,
    SampleLabel,
    TrainingEventType,
    _FrozenModel,
)

TRAINING_ID_PATTERN = BATCH_ID_PATTERN
TRAINING_CHECKLIST_MAX_CHARS = 1200
MAX_TRAINING_ROUNDS = 20
MAX_CANDIDATES_PER_ROUND = 8
MAX_PROPOSAL_MISTAKES = 12


class TrainingSpec(_FrozenModel):
    """What to train on and the search budget.

    ``max_vlm_calls`` caps every visual check of the run, holdout included: the training phase
    may spend at most ``max_vlm_calls - 2 * holdout_size`` (the holdout reserve). With
    ``decision`` calibrated every candidate is first calibrated on the category's calibration
    set (those VLM calls come out of the training budget) and is scored, on dev and on holdout,
    with its own threshold. ``max_false_alarm_rate`` (optional) keeps a candidate whose dev
    good false-alarm rate exceeds it from becoming the best. Defaults (fixed, raw, no cap)
    are the behaviour of specs written before these fields existed.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    dataset: str = Field(default="mvtec-loco", min_length=1, max_length=64)
    category: str = Field(min_length=1, max_length=64)
    skill: str = Field(pattern=SKILL_NAME_PATTERN)
    strategy: BatchStrategy = BatchStrategy.PATCHCORE_VLM
    dev_size: int = Field(default=16, ge=2, le=MAX_BATCH_LIMIT)
    rounds: int = Field(default=3, ge=1, le=MAX_TRAINING_ROUNDS)
    candidates_per_round: int = Field(default=3, ge=1, le=MAX_CANDIDATES_PER_ROUND)
    patience: int = Field(default=2, ge=1, le=MAX_TRAINING_ROUNDS)
    max_vlm_calls: int = Field(default=240, ge=1)
    holdout_size: int = Field(default=40, ge=1, le=MAX_BATCH_LIMIT)
    sample_seed: int = 42
    concurrency: int = Field(default=1, ge=1, le=MAX_BATCH_CONCURRENCY)
    reference_policy: ReferencePolicy = ReferencePolicy.FIXED
    decision: DecisionPolicy = DecisionPolicy.RAW
    max_false_alarm_rate: float | None = Field(default=None, ge=0.0, le=1.0)

    @model_validator(mode="after")
    def _validate(self) -> TrainingSpec:
        if self.strategy not in VLM_STRATEGIES:
            raise ValueError(
                f"strategy must be one of {sorted(s.value for s in VLM_STRATEGIES)}; "
                "PatchCore alone does not read the checklist"
            )
        floor = self.dev_size + 2 * self.holdout_size
        if self.max_vlm_calls < floor:
            raise ValueError(
                f"max_vlm_calls must be at least dev_size + 2 * holdout_size = {floor} "
                "(the initial dev score plus the holdout reserve)"
            )
        return self

    @property
    def training_vlm_budget(self) -> int:
        """VLM calls the dev phase may spend; the rest is reserved for the holdout check."""
        return self.max_vlm_calls - 2 * self.holdout_size


class ChecklistMistake(_FrozenModel):
    """One mis-classified dev sample shown to the proposer (untrusted VLM reason included)."""

    label: SampleLabel
    anomaly_kind: AnomalyKind
    predicted_defect: bool | None
    vlm_defect: bool | None = None
    vlm_confidence: float | None = None
    vlm_reason: str | None = None


class ChecklistProposalRequest(_FrozenModel):
    """Input to ``Reasoner.propose_checklists``: the checklist, its errors, and its score."""

    skill_name: str
    checklist: str
    mistakes: list[ChecklistMistake] = Field(default_factory=list)
    metrics: BatchMetrics
    k: int = Field(ge=1, le=MAX_CANDIDATES_PER_ROUND)
    max_chars: int = TRAINING_CHECKLIST_MAX_CHARS


class CandidateResult(_FrozenModel):
    """One checklist scored on dev (round 0 is the initial checklist) or rejected unscored.

    ``excluded_reason``: scored, but barred from becoming the best (the false-alarm cap).
    ``decision_threshold``/``calibration_id``: the candidate's own calibrated threshold.
    """

    candidate_id: int = Field(ge=0)
    round: int = Field(ge=0)
    checklist: str
    reward: float | None = None
    metrics: BatchMetrics | None = None
    parent: int | None = None
    rejected_reason: str | None = None
    excluded_reason: str | None = None
    decision_threshold: float | None = None
    calibration_id: UUID | None = None


class TrainingReport(_FrozenModel):
    """``best`` is the best candidate within the false-alarm cap; ``no_best_reason`` says why
    there is none (every scored candidate, the initial one included, exceeded the cap), and
    then only the initial checklist is checked on holdout (``holdout_best`` stays empty)."""

    training_id: str = Field(pattern=TRAINING_ID_PATTERN)
    spec: TrainingSpec
    status: BatchStatus
    initial: CandidateResult | None = None
    candidates: list[CandidateResult] = Field(default_factory=list)
    best: CandidateResult | None = None
    no_best_reason: str | None = None
    holdout_initial: BatchMetrics | None = None
    holdout_best: BatchMetrics | None = None
    vlm_calls: int = 0
    proposal_calls: int = 0
    stop_reason: str | None = None
    dev_samples: list[str] = Field(default_factory=list)
    holdout_samples: list[str] = Field(default_factory=list)
    error: str | None = None
    started_at: datetime
    finished_at: datetime | None = None

    @property
    def improved(self) -> bool:
        """True when the best checklist is not the initial one."""
        return (
            self.best is not None
            and self.initial is not None
            and self.best.candidate_id != self.initial.candidate_id
        )


class TrainingSummary(_FrozenModel):
    """History row: rewards without the candidate texts."""

    training_id: str
    status: BatchStatus
    dataset: str
    category: str
    skill: str
    strategy: BatchStrategy
    started_at: datetime
    finished_at: datetime | None
    initial_reward: float | None
    best_reward: float | None
    holdout_initial_reward: float | None
    holdout_best_reward: float | None
    n_candidates: int
    vlm_calls: int
    no_best_reason: str | None = None


class TrainingEvent(_FrozenModel):
    """One progress event, written as a JSONL line by the training process and sent via SSE."""

    training_id: str
    seq: int
    type: TrainingEventType
    payload: dict[str, Any]
    ts: datetime


__all__ = [
    "MAX_CANDIDATES_PER_ROUND",
    "MAX_PROPOSAL_MISTAKES",
    "TRAINING_CHECKLIST_MAX_CHARS",
    "TRAINING_ID_PATTERN",
    "CandidateResult",
    "ChecklistMistake",
    "ChecklistProposalRequest",
    "TrainingEvent",
    "TrainingReport",
    "TrainingSpec",
    "TrainingSummary",
]
