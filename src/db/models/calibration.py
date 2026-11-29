"""ScoreCalibration entity (`score_calibrations` table): a threshold for one scope."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import Field

from src.schemas.common import CalibrationMethod, ReferencePolicy, _FrozenModel
from src.schemas.dataset import SHA256_PATTERN
from src.schemas.llm import ModelIdentity


class CalibrationScope(_FrozenModel):
    """What a threshold is valid for; the newest calibration of a scope is the one in force."""

    checklist_sha256: str = Field(pattern=SHA256_PATTERN)
    model: ModelIdentity
    reference_policy: ReferencePolicy


class ScoreCalibration(_FrozenModel):
    """A threshold on the VLM anomaly score: defect when ``anomaly_score > threshold``."""

    calibration_id: UUID
    scope: CalibrationScope
    method: CalibrationMethod
    threshold: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)
    dataset: str
    category: str
    sample_ids: list[str]
    created_at: datetime
