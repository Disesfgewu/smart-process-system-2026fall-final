"""InspectionSession entity (`inspection_sessions` table)."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from src.schemas.common import SessionStatus, _FrozenModel


class InspectionSession(_FrozenModel):
    session_id: UUID
    asset_code: str
    process_type: str
    image_uri: str
    status: SessionStatus
    created_at: datetime
