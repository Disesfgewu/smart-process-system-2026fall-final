"""Value objects of the AI4I 2020 machine-sensor tools: failure types, stats and reports."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from zoneinfo import ZoneInfo

from pydantic import Field

from src.schemas.common import _FrozenModel

# Plant-local time zone: bare dates in tool arguments and returned timestamps use it.
PLANT_TZ = ZoneInfo("Asia/Taipei")

# Numeric sensor columns of `machine_readings`, in the order tools report them.
MACHINE_METRICS: tuple[str, ...] = (
    "air_temp_k",
    "process_temp_k",
    "rotational_speed_rpm",
    "torque_nm",
    "tool_wear_min",
)

# Failure events listed by query_machine_sensors at most.
MAX_FAILURE_EVENTS = 20


class FailureType(StrEnum):
    """AI4I 2020 failure modes (each is one boolean column of `machine_readings`)."""

    TWF = "TWF"  # tool wear failure
    HDF = "HDF"  # heat dissipation failure
    PWF = "PWF"  # power failure
    OSF = "OSF"  # overstrain failure
    RNF = "RNF"  # random failure


FAILURE_TYPE_NAMES: list[str] = [ft.value for ft in FailureType]


class MetricStats(_FrozenModel):
    mean: float
    min: float
    max: float


class FailureEvent(_FrozenModel):
    udi: int
    ts: datetime
    types: list[FailureType]


class MachineSensorReport(_FrozenModel):
    """Result of ``query_machine_sensors`` for one machine and time window."""

    machine_id: str
    start: datetime
    end: datetime
    reading_count: int
    metrics: dict[str, MetricStats]
    machine_failure_count: int
    failure_counts: dict[FailureType, int]
    failure_events: list[FailureEvent]
    failure_events_truncated: bool = False


class MachineFailureCount(_FrozenModel):
    machine_id: str
    failures: int
    reading_count: int
    by_type: dict[FailureType, int]


class MachineFailureReport(_FrozenModel):
    """Result of ``list_machine_failures``: machines with failures, most failures first."""

    start: datetime
    end: datetime
    failure_type: FailureType | None
    total_failures: int
    machines: list[MachineFailureCount] = Field(default_factory=list)


class SopHit(_FrozenModel):
    doc_title: str
    section: str | None
    page_no: int
    text: str
    similarity: float


class SopSearchResult(_FrozenModel):
    query: str
    hits: list[SopHit]
