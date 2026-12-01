"""MachineReading (`machine_readings`) and MaintenanceTicket (`maintenance_tickets`) entities."""

from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import Field

from src.schemas.common import _FrozenModel
from src.schemas.machine import FailureType, MetricStats


class MachineReading(_FrozenModel):
    """One AI4I 2020 data point with its simulated machine and timestamp."""

    udi: int = Field(ge=1)
    machine_id: str
    ts: datetime
    product_id: str
    product_type: Literal["L", "M", "H"]
    air_temp_k: float
    process_temp_k: float
    rotational_speed_rpm: float
    torque_nm: float
    tool_wear_min: float
    machine_failure: bool
    twf: bool
    hdf: bool
    pwf: bool
    osf: bool
    rnf: bool

    def failure_types(self) -> list[FailureType]:
        """Failure modes flagged on this reading, in TWF..RNF order."""
        return [ft for ft in FailureType if getattr(self, ft.value.lower())]


class MachineWindowStats(_FrozenModel):
    """Aggregates of one machine's readings in a time window (no metrics without readings)."""

    reading_count: int
    machine_failure_count: int
    failure_counts: dict[FailureType, int]
    metrics: dict[str, MetricStats]


class MaintenanceTicket(_FrozenModel):
    """An opened maintenance ticket; it targets a machine or an inspection session."""

    ticket_id: UUID
    machine_id: str | None = None
    session_id: UUID | None = None
    summary: str
    created_at: datetime
