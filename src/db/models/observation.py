"""VlmObservation entity (`vlm_observations` table): one cached VLM answer and its input key."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import Field

from src.schemas.common import _FrozenModel
from src.schemas.dataset import SHA256_PATTERN
from src.schemas.inspection import VisualCheckResult
from src.schemas.llm import ModelIdentity

# reference_sha256 / exemplar_sha256 when the VLM was shown no such image.
NO_REFERENCE = "none"


class ObservationKey(_FrozenModel):
    """Everything that determines a VLM answer; equal keys never call the model twice."""

    query_sha256: str = Field(pattern=SHA256_PATTERN)
    reference_sha256: str = Field(pattern=f"{SHA256_PATTERN}|^{NO_REFERENCE}$")
    exemplar_sha256: str = Field(pattern=f"{SHA256_PATTERN}|^{NO_REFERENCE}$")
    checklist_sha256: str = Field(pattern=SHA256_PATTERN)
    prompt_version: str = Field(min_length=1, max_length=32)
    model: ModelIdentity


class VlmObservation(_FrozenModel):
    observation_id: UUID
    key: ObservationKey
    result: VisualCheckResult
    created_at: datetime

    @property
    def anomaly_score(self) -> float:
        return self.result.anomaly_score
