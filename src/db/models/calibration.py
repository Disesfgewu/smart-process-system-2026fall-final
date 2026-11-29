"""ScoreCalibration entity (`score_calibrations` table): a threshold for one scope."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import Field, computed_field, model_validator

from src.db.models.observation import NO_REFERENCE
from src.schemas.common import CalibrationMethod, ReferencePolicy, _FrozenModel
from src.schemas.dataset import SHA256_PATTERN
from src.schemas.llm import ModelIdentity

# Scorer id of the VLM; local scorers name their model, e.g. "patchcore:wrn50".
VLM_SCORER = "vlm"
SCORER_PATTERN = r"^[a-z0-9]+(?::[a-z0-9-]+)?$"
# A digest of an image the VLM is shown, or the sentinel when it is shown none.
IMAGE_DIGEST_PATTERN = f"{SHA256_PATTERN}|^{NO_REFERENCE}$"


class CalibrationScope(_FrozenModel):
    """What a threshold is valid for; the newest calibration of a scope is the one in force.

    ``scorer`` identifies whose anomaly score is thresholded. The VLM's score depends on
    everything it is shown, so a ``vlm`` scope carries the checklist, the answering model, the
    reference policy, the exemplar image digest (``none`` without one), the prompt version and
    ``reference_id``: the fixed reference image's digest, or for ``nearest`` a digest of the
    reference pool and the embedding model. A local scorer (PatchCore, WinCLIP) is determined
    by its id alone and carries none of them. Rows written before ``scorer`` existed are
    ``vlm`` scopes; rows written before the visual-input fields have them all empty
    (``legacy``): they are still listed, but no scope built now matches them.
    """

    scorer: str = Field(default=VLM_SCORER, pattern=SCORER_PATTERN)
    checklist_sha256: str | None = Field(default=None, pattern=SHA256_PATTERN)
    model: ModelIdentity | None = None
    reference_policy: ReferencePolicy | None = None
    exemplar_sha256: str | None = Field(default=None, pattern=IMAGE_DIGEST_PATTERN)
    prompt_version: str | None = Field(default=None, min_length=1, max_length=32)
    reference_id: str | None = Field(default=None, pattern=IMAGE_DIGEST_PATTERN)

    @property
    def _visual_inputs(self) -> tuple[str | None, ...]:
        return (self.exemplar_sha256, self.prompt_version, self.reference_id)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def legacy(self) -> bool:
        """A VLM scope from before the visual-input fields (recalibrate to use it again)."""
        return self.scorer == VLM_SCORER and self.prompt_version is None

    @model_validator(mode="after")
    def _validate_scorer_fields(self) -> CalibrationScope:
        vlm_fields = (self.checklist_sha256, self.model, self.reference_policy)
        if self.scorer == VLM_SCORER:
            if any(value is None for value in vlm_fields):
                raise ValueError("a vlm scope needs checklist_sha256, model and reference_policy")
            given = [value is not None for value in self._visual_inputs]
            if any(given) and not all(given):
                raise ValueError(
                    "a vlm scope sets exemplar_sha256, prompt_version and reference_id together"
                )
        elif any(value is not None for value in (*vlm_fields, *self._visual_inputs)):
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
