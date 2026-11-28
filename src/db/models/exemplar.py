"""Exemplar entity (`fewshot_exemplars` table)."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from src.schemas.common import _FrozenModel


class Exemplar(_FrozenModel):
    exemplar_id: UUID
    defect_name: str
    crop_uri: str
    created_at: datetime
