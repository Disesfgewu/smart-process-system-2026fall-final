"""Detection entity (`anomaly_detections` table)."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from src.schemas.common import BBox, _FrozenModel


class Detection(_FrozenModel):
    det_id: UUID
    session_id: UUID
    exemplar_id: UUID
    bbox: BBox
    score: float
    overlay_uri: str
    created_at: datetime
