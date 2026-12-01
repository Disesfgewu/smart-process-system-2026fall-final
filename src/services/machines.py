"""AI4I machine-sensor queries: time-window parsing, argument checks and report building."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta

from src.core.errors import NotFoundError, ValidationError
from src.db.repos import Repositories
from src.schemas.machine import (
    FAILURE_TYPE_NAMES,
    MAX_FAILURE_EVENTS,
    PLANT_TZ,
    FailureType,
    MachineFailureReport,
    MachineSensorReport,
    MetricStats,
)

TIME_FORMAT_HINT = (
    "Use an ISO date 'YYYY-MM-DD' (the whole day, Asia/Taipei) or an ISO datetime "
    "'YYYY-MM-DDTHH:MM[:SS][+08:00]' (no offset means Asia/Taipei)."
)
_METRIC_DECIMALS = 3


def _parse_bound(raw: str, field: str, *, is_end: bool) -> datetime:
    """One window bound: a bare date is that day's start (or, as ``end``, the next day's)."""
    text = raw.strip() if isinstance(raw, str) else ""
    if not text:
        raise ValidationError(f"{field} is required. {TIME_FORMAT_HINT}", field=field)
    if len(text) == 10:
        try:
            day = date.fromisoformat(text)
        except ValueError as exc:
            raise ValidationError(
                f"Invalid {field} {raw!r}. {TIME_FORMAT_HINT}", field=field
            ) from exc
        if is_end:
            day += timedelta(days=1)
        return datetime.combine(day, time.min, tzinfo=PLANT_TZ)
    try:
        moment = datetime.fromisoformat(text)
    except ValueError as exc:
        raise ValidationError(f"Invalid {field} {raw!r}. {TIME_FORMAT_HINT}", field=field) from exc
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=PLANT_TZ)


def parse_window(start: str, end: str) -> tuple[datetime, datetime]:
    """Parse ``start``/``end`` into a half-open [start, end) window in plant time.

    A bare date covers that whole day (``end`` = 2026-10-02 includes all of 2026-10-02); a
    datetime ``end`` is exclusive. The window must not be empty.
    """
    lower = _parse_bound(start, "start", is_end=False)
    upper = _parse_bound(end, "end", is_end=True)
    if upper <= lower:
        raise ValidationError(
            f"end ({end!r}) must be after start ({start!r}). {TIME_FORMAT_HINT}", field="end"
        )
    return lower, upper


def parse_failure_type(raw: str | None) -> FailureType | None:
    """Map a failure-type argument (case-insensitive) to FailureType; None/empty means any."""
    if raw is None or not raw.strip():
        return None
    try:
        return FailureType(raw.strip().upper())
    except ValueError as exc:
        raise ValidationError(
            f"Unknown failure_type {raw!r}; use one of {', '.join(FAILURE_TYPE_NAMES)} or null",
            field="failure_type",
            allowed=FAILURE_TYPE_NAMES,
        ) from exc


def require_machine(repo: Repositories, machine_id: str) -> str:
    """Return the stripped machine_id if it has readings, else NotFoundError listing the ids."""
    clean = machine_id.strip() if isinstance(machine_id, str) else ""
    if clean and repo.machine_exists(clean):
        return clean
    known = repo.list_machine_ids()
    raise NotFoundError(
        f"Unknown machine_id {machine_id!r}; known machines: {', '.join(known) or 'none'}",
        field="machine_id",
        allowed=known,
    )


def _rounded(stats: MetricStats) -> MetricStats:
    return MetricStats(
        mean=round(stats.mean, _METRIC_DECIMALS),
        min=round(stats.min, _METRIC_DECIMALS),
        max=round(stats.max, _METRIC_DECIMALS),
    )


def machine_sensor_report(
    repo: Repositories, machine_id: str, start: str, end: str
) -> MachineSensorReport:
    """Per-metric stats, failure counts and the first failure events of one machine."""
    lower, upper = parse_window(start, end)
    machine = require_machine(repo, machine_id)
    stats = repo.machine_stats(machine, lower, upper)
    events = repo.machine_failure_events(machine, lower, upper, MAX_FAILURE_EVENTS + 1)
    local_events = [
        event.model_copy(update={"ts": event.ts.astimezone(PLANT_TZ)})
        for event in events[:MAX_FAILURE_EVENTS]
    ]
    return MachineSensorReport(
        machine_id=machine,
        start=lower,
        end=upper,
        reading_count=stats.reading_count,
        metrics={name: _rounded(value) for name, value in stats.metrics.items()},
        machine_failure_count=stats.machine_failure_count,
        failure_counts=stats.failure_counts,
        failure_events=local_events,
        failure_events_truncated=len(events) > MAX_FAILURE_EVENTS,
    )


def machine_failure_report(
    repo: Repositories, start: str, end: str, failure_type: str | None = None
) -> MachineFailureReport:
    """Machines with failures of ``failure_type`` (None: any) in the window, most first."""
    lower, upper = parse_window(start, end)
    wanted = parse_failure_type(failure_type)
    rows = []
    for row in repo.machine_failures_by_machine(lower, upper):
        failures = row.failures if wanted is None else row.by_type[wanted]
        if failures > 0:
            rows.append(row.model_copy(update={"failures": failures}))
    rows.sort(key=lambda row: (-row.failures, row.machine_id))
    return MachineFailureReport(
        start=lower,
        end=upper,
        failure_type=wanted,
        total_failures=sum(row.failures for row in rows),
        machines=rows,
    )
