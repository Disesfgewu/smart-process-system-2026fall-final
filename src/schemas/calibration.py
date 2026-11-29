"""Score calibration job value objects: what to calibrate and the job's report."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import ConfigDict, Field, model_validator

from src.schemas.batch import (
    BATCH_ID_PATTERN,
    MAX_BATCH_CONCURRENCY,
    MAX_CHECKLIST_CHARS,
    BatchItemResult,
    BatchMetrics,
    checklist_source_count,
)
from src.schemas.common import (
    SKILL_NAME_PATTERN,
    BatchStatus,
    CalibrationMethod,
    ReferencePolicy,
    _FrozenModel,
)


class CalibrationSpec(_FrozenModel):
    """Run the VLM over one category's calibration set (train/good only) and keep a threshold.

    Exactly one checklist source (skill, text, or the generic checklist), as in a batch;
    ``reference_policy`` is part of the scope the threshold is valid for.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    dataset: str = Field(default="mvtec-loco", min_length=1, max_length=64)
    category: str = Field(min_length=1, max_length=64)
    checklist_skill: str | None = Field(default=None, pattern=SKILL_NAME_PATTERN)
    checklist_text: str | None = Field(default=None, max_length=MAX_CHECKLIST_CHARS)
    checklist_generic: bool = False
    reference_policy: ReferencePolicy = ReferencePolicy.FIXED
    method: CalibrationMethod = CalibrationMethod.GOOD_MAX
    sample_seed: int = 42
    max_vlm_calls: int | None = Field(default=None, ge=0)
    concurrency: int = Field(default=1, ge=1, le=MAX_BATCH_CONCURRENCY)

    @model_validator(mode="after")
    def _validate_checklist_source(self) -> CalibrationSpec:
        sources = checklist_source_count(
            self.checklist_skill, self.checklist_text, self.checklist_generic
        )
        if sources != 1:
            raise ValueError(
                "exactly one of checklist_skill, checklist_text and checklist_generic is required"
            )
        return self


class CalibrationReport(_FrozenModel):
    """One calibration job: the scored calibration set and the threshold it produced."""

    job_id: str = Field(pattern=BATCH_ID_PATTERN)
    spec: CalibrationSpec
    status: BatchStatus
    started_at: datetime
    finished_at: datetime | None = None
    items: list[BatchItemResult] = Field(default_factory=list)
    metrics: BatchMetrics | None = None
    threshold: float | None = None
    calibration_id: UUID | None = None
    error: str | None = None


__all__ = ["CalibrationReport", "CalibrationSpec"]
