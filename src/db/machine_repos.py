"""Repositories for the AI4I `machine_readings` table and the `maintenance_tickets` table."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Any

from src.core.errors import ValidationError
from src.db.base import BaseRepository
from src.db.models import MachineReading, MachineWindowStats, MaintenanceTicket
from src.schemas.machine import (
    MACHINE_METRICS,
    FailureEvent,
    FailureType,
    MachineFailureCount,
    MetricStats,
)

_READING_COLUMNS = (
    "udi, machine_id, ts, product_id, product_type, air_temp_k, process_temp_k, "
    "rotational_speed_rpm, torque_nm, tool_wear_min, machine_failure, twf, hdf, pwf, osf, rnf"
)
_UPSERT_SET = ", ".join(
    f"{col} = EXCLUDED.{col}" for col in _READING_COLUMNS.split(", ") if col != "udi"
)
_SQL_UPSERT_READING = f"""
INSERT INTO machine_readings ({_READING_COLUMNS})
VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
ON CONFLICT (udi) DO UPDATE SET {_UPSERT_SET}
"""
_SQL_COUNT_READINGS = "SELECT count(*) AS n FROM machine_readings"
_SQL_LIST_MACHINE_IDS = "SELECT DISTINCT machine_id FROM machine_readings ORDER BY machine_id"
_SQL_MACHINE_EXISTS = "SELECT 1 AS found FROM machine_readings WHERE machine_id = %s LIMIT 1"

# Any failure flag (the raw data has RNF rows whose machine_failure label is 0, so both count).
_ANY_FAILURE = "(machine_failure OR twf OR hdf OR pwf OR osf OR rnf)"
_METRIC_AGGREGATES = ",\n    ".join(
    f"avg({m}) AS {m}_mean, min({m}) AS {m}_min, max({m}) AS {m}_max" for m in MACHINE_METRICS
)
_TYPE_SUMS = ", ".join(
    f"count(*) FILTER (WHERE {ft.value.lower()}) AS {ft.value.lower()}" for ft in FailureType
)
_SQL_MACHINE_STATS = f"""
SELECT count(*) AS reading_count,
    count(*) FILTER (WHERE machine_failure) AS machine_failure_count,
    {_TYPE_SUMS},
    {_METRIC_AGGREGATES}
FROM machine_readings WHERE machine_id = %s AND ts >= %s AND ts < %s
"""
_SQL_FAILURE_EVENTS = f"""
SELECT udi, ts, twf, hdf, pwf, osf, rnf FROM machine_readings
WHERE machine_id = %s AND ts >= %s AND ts < %s AND {_ANY_FAILURE}
ORDER BY ts ASC, udi ASC LIMIT %s
"""
_SQL_FAILURES_BY_MACHINE = f"""
SELECT machine_id, count(*) AS reading_count,
    count(*) FILTER (WHERE {_ANY_FAILURE}) AS any_failure,
    {_TYPE_SUMS}
FROM machine_readings WHERE ts >= %s AND ts < %s
GROUP BY machine_id ORDER BY machine_id
"""

_SQL_INSERT_TICKET = """
INSERT INTO maintenance_tickets (ticket_id, machine_id, session_id, summary, created_at)
VALUES (%s, %s, %s, %s, %s)
RETURNING ticket_id, machine_id, session_id, summary, created_at
"""
_SQL_LIST_TICKETS = """
SELECT ticket_id, machine_id, session_id, summary, created_at FROM maintenance_tickets
ORDER BY created_at DESC, ticket_id ASC LIMIT %s
"""


def _type_counts(row: dict[str, Any]) -> dict[FailureType, int]:
    return {ft: int(row[ft.value.lower()]) for ft in FailureType}


def _row_to_event(row: dict[str, Any]) -> FailureEvent:
    types = [ft for ft in FailureType if row[ft.value.lower()]]
    return FailureEvent(udi=row["udi"], ts=row["ts"], types=types)


def _row_to_ticket(row: dict[str, Any]) -> MaintenanceTicket:
    return MaintenanceTicket(
        ticket_id=row["ticket_id"],
        machine_id=row["machine_id"],
        session_id=row["session_id"],
        summary=row["summary"],
        created_at=row["created_at"],
    )


def _row_to_stats(row: dict[str, Any]) -> MachineWindowStats:
    reading_count = int(row["reading_count"])
    metrics = (
        {
            m: MetricStats(
                mean=float(row[f"{m}_mean"]), min=float(row[f"{m}_min"]), max=float(row[f"{m}_max"])
            )
            for m in MACHINE_METRICS
        }
        if reading_count
        else {}
    )
    return MachineWindowStats(
        reading_count=reading_count,
        machine_failure_count=int(row["machine_failure_count"]),
        failure_counts=_type_counts(row),
        metrics=metrics,
    )


class MachineReadingRepository(BaseRepository):
    """Repository for the `machine_readings` table (AI4I 2020 data points)."""

    def upsert(self, readings: Sequence[MachineReading]) -> None:
        """Insert readings, replacing any row with the same UDI (idempotent)."""
        if not readings:
            return
        params = [
            (
                r.udi,
                r.machine_id,
                r.ts,
                r.product_id,
                r.product_type,
                r.air_temp_k,
                r.process_temp_k,
                r.rotational_speed_rpm,
                r.torque_nm,
                r.tool_wear_min,
                r.machine_failure,
                r.twf,
                r.hdf,
                r.pwf,
                r.osf,
                r.rnf,
            )
            for r in readings
        ]
        with self._cursor() as cur:
            cur.executemany(_SQL_UPSERT_READING, params)

    def count(self) -> int:
        with self._cursor() as cur:
            cur.execute(_SQL_COUNT_READINGS)
            row = cur.fetchone()
        return int(row["n"]) if row is not None else 0

    def machine_ids(self) -> list[str]:
        with self._cursor() as cur:
            cur.execute(_SQL_LIST_MACHINE_IDS)
            return [row["machine_id"] for row in cur.fetchall()]

    def exists(self, machine_id: str) -> bool:
        return self._fetch_optional(_SQL_MACHINE_EXISTS, (machine_id,), lambda _r: True) is True

    def stats(self, machine_id: str, start: datetime, end: datetime) -> MachineWindowStats:
        """Reading count, failure counts and per-metric mean/min/max in [start, end)."""
        # An aggregate without GROUP BY always returns one row.
        return self._fetch_one(
            _SQL_MACHINE_STATS, (machine_id, start, end), _row_to_stats, "no aggregate row"
        )

    def failure_events(
        self, machine_id: str, start: datetime, end: datetime, limit: int
    ) -> list[FailureEvent]:
        """Readings in [start, end) with any failure flag, oldest first, at most ``limit``."""
        if limit < 0:
            raise ValidationError("limit must be non-negative")
        return self._fetch_all(_SQL_FAILURE_EVENTS, (machine_id, start, end, limit), _row_to_event)

    def failures_by_machine(self, start: datetime, end: datetime) -> list[MachineFailureCount]:
        """Per-machine failure counts in [start, end); ``failures`` counts any failure flag."""
        return self._fetch_all(
            _SQL_FAILURES_BY_MACHINE,
            (start, end),
            lambda row: MachineFailureCount(
                machine_id=row["machine_id"],
                failures=int(row["any_failure"]),
                reading_count=int(row["reading_count"]),
                by_type=_type_counts(row),
            ),
        )


class MaintenanceTicketRepository(BaseRepository):
    """Repository for the `maintenance_tickets` table."""

    def add(self, ticket: MaintenanceTicket) -> MaintenanceTicket:
        if (ticket.machine_id is None) == (ticket.session_id is None):
            raise ValidationError("A maintenance ticket targets exactly one machine or session")
        return self._insert_returning(
            _SQL_INSERT_TICKET,
            (
                ticket.ticket_id,
                ticket.machine_id,
                ticket.session_id,
                ticket.summary,
                ticket.created_at,
            ),
            _row_to_ticket,
        )

    def list(self, limit: int = 100) -> list[MaintenanceTicket]:
        if limit < 0:
            raise ValidationError("limit must be non-negative")
        return self._fetch_all(_SQL_LIST_TICKETS, (limit,), _row_to_ticket)
