"""ScoreCalibration entity (`score_calibrations` table): a threshold for one scope."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import Field, model_validator

from src.schemas.common import CalibrationMethod, ReferencePolicy, _FrozenModel
from src.schemas.dataset import SHA256_PATTERN
from src.schemas.llm import ModelIdentity

# Scorer id of the VLM; local scorers name their model, e.g. "patchcore:wrn50".
VLM_SCORER = "vlm"
SCORER_PATTERN = r"^[a-z0-9]+(?::[a-z0-9-]+)?$"


class CalibrationScope(_FrozenModel):
    """What a threshold is valid for; the newest calibration of a scope is the one in force.

    ``scorer`` identifies whose anomaly score is thresholded. The VLM's score also depends on
    the checklist, the answering model and the reference policy, so a ``vlm`` scope carries
    all three; a local scorer (PatchCore, WinCLIP) is determined by its id alone and carries
    none of them. Rows written before ``scorer`` existed are ``vlm`` scopes.
    """

    scorer: str = Field(default=VLM_SCORER, pattern=SCORER_PATTERN)
    checklist_sha256: str | None = Field(default=None, pattern=SHA256_PATTERN)
    model: ModelIdentity | None = None
    reference_policy: ReferencePolicy | None = None

    @model_validator(mode="after")
    def _validate_scorer_fields(self) -> CalibrationScope:
        vlm_fields = (self.checklist_sha256, self.model, self.reference_policy)
        if self.scorer == VLM_SCORER and any(value is None for value in vlm_fields):
            raise ValueError("a vlm scope needs checklist_sha256, model and reference_policy")
        if self.scorer != VLM_SCORER and any(value is not None for value in vlm_fields):
            raise ValueError(
                f"scorer {self.scorer!r} is local: no checklist, model or reference policy"
            )
        return self


class ScoreCalibration(_FrozenModel):
    """A threshold on the scorer's anomaly score: defect when ``anomaly_score > threshold``."""

    calibration_id: UUID
    scope: CalibrationScope
    method: CalibrationMethod
    threshold: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)
    dataset: str
    category: str
    sample_ids: list[str]
    created_at: datetime
