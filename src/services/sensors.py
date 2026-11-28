"""Pure sensor telemetry summarization and condition evaluation functions."""

from __future__ import annotations

import math
import operator
from collections.abc import Callable, Mapping, Sequence
from uuid import UUID

from src.core.errors import ValidationError
from src.db.models.sensor import SensorReading
from src.schemas.common import Comparator, Metric
from src.schemas.inspection import MetricSummary, SensorSummary
from src.schemas.skill import SensorCondition

_COMPARATORS: dict[Comparator, Callable[[float, float], bool]] = {
    Comparator.GT: operator.gt,
    Comparator.LT: operator.lt,
}


def summarize(
    session_id: UUID,
    readings: Sequence[SensorReading],
    ranges: Mapping[Metric, tuple[float, float]],
) -> SensorSummary:
    """Summarize per-metric telemetry statistics and flag values outside reference bounds.

    Only metrics with at least one non-None reading produce a ``MetricSummary``.
    When a metric has a reference range ``(low, high)``, ``anomalous`` is True if
    ``mean < low`` or ``mean > high``; without a reference range both bounds are
    None and ``anomalous`` is False.
    """
    metrics: list[MetricSummary] = []

    for metric in Metric:
        values: list[float] = []
        for reading in readings:
            raw = getattr(reading, metric.value)
            if raw is None:
                continue
            val = float(raw)
            if not math.isfinite(val):
                raise ValidationError(
                    f"Non-finite reading value for metric {metric.value!r}: {raw!r}"
                )
            values.append(val)

        if not values:
            continue

        mean_val = sum(values) / len(values)
        min_val = min(values)
        max_val = max(values)

        ref = ranges.get(metric)
        if ref is not None:
            low, high = float(ref[0]), float(ref[1])
            if not (math.isfinite(low) and math.isfinite(high)) or low > high:
                raise ValidationError(
                    f"Invalid reference range for metric {metric.value!r}: {ref!r}"
                )
            normal_low: float | None = low
            normal_high: float | None = high
            anomalous = mean_val < low or mean_val > high
        else:
            normal_low = None
            normal_high = None
            anomalous = False

        metrics.append(
            MetricSummary(
                metric=metric,
                mean=mean_val,
                min=min_val,
                max=max_val,
                normal_low=normal_low,
                normal_high=normal_high,
                anomalous=anomalous,
            )
        )

    return SensorSummary(
        session_id=session_id,
        n_readings=len(readings),
        metrics=metrics,
    )


def holds(condition: SensorCondition, summary: SensorSummary) -> bool:
    """Evaluate a SensorCondition against the matching metric mean in SensorSummary."""
    comparator = _COMPARATORS.get(condition.op)
    if comparator is None:
        raise ValidationError(f"Unsupported sensor comparator: {condition.op!r}")

    for item in summary.metrics:
        if item.metric == condition.metric:
            return comparator(item.mean, condition.value)
    return False
