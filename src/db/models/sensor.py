"""SensorReading entity (`sensor_telemetry` table)."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from src.schemas.common import _FrozenModel


class SensorReading(_FrozenModel):
    reading_id: UUID
    session_id: UUID
    ts: datetime
    bed_temp_c: float | None = None
    flow_rate_pct: float | None = None
    z_offset_mm: float | None = None
    spindle_amp: float | None = None
