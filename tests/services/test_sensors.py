"""Unit tests for pure sensor telemetry summarization and condition evaluation."""

from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from src.core.errors import ValidationError
from src.db.models import SensorReading
from src.schemas.common import Comparator, Metric
from src.schemas.inspection import MetricSummary, SensorSummary
from src.schemas.skill import SensorCondition
from src.services.sensors import holds, summarize


def _reading(
    session_id,
    *,
    offset_sec: int = 0,
    bed_temp_c: float | None = None,
    flow_rate_pct: float | None = None,
    z_offset_mm: float | None = None,
    spindle_amp: float | None = None,
) -> SensorReading:
    return SensorReading(
        reading_id=uuid4(),
        session_id=session_id,
        ts=datetime(2026, 1, 1, tzinfo=UTC) + timedelta(seconds=offset_sec),
        bed_temp_c=bed_temp_c,
        flow_rate_pct=flow_rate_pct,
        z_offset_mm=z_offset_mm,
        spindle_amp=spindle_amp,
    )


def test_summarize_empty_readings_returns_zero_count_and_empty_metrics() -> None:
    sid = uuid4()
    summary = summarize(sid, [], {Metric.FLOW_RATE_PCT: (90.0, 110.0)})
    assert summary.session_id == sid
    assert summary.n_readings == 0
    assert summary.metrics == []


def test_summarize_only_includes_metrics_with_values_and_computes_stats() -> None:
    sid = uuid4()
    readings = [
        _reading(sid, offset_sec=0, flow_rate_pct=100.0, bed_temp_c=None),
        _reading(sid, offset_sec=1, flow_rate_pct=110.0, bed_temp_c=60.0),
        _reading(sid, offset_sec=2, flow_rate_pct=None, bed_temp_c=64.0),
    ]
    ranges = {
        Metric.FLOW_RATE_PCT: (95.0, 108.0),
        Metric.Z_OFFSET_MM: (-0.1, 0.1),
    }

    summary = summarize(sid, readings, ranges)
    assert summary.session_id == sid
    assert summary.n_readings == 3
    by_metric = {item.metric: item for item in summary.metrics}
    assert set(by_metric) == {Metric.BED_TEMP_C, Metric.FLOW_RATE_PCT}

    flow = by_metric[Metric.FLOW_RATE_PCT]
    assert math.isclose(flow.mean, 105.0)
    assert math.isclose(flow.min, 100.0)
    assert math.isclose(flow.max, 110.0)
    assert flow.normal_low == 95.0
    assert flow.normal_high == 108.0
    assert flow.anomalous is False

    bed = by_metric[Metric.BED_TEMP_C]
    assert math.isclose(bed.mean, 62.0)
    assert math.isclose(bed.min, 60.0)
    assert math.isclose(bed.max, 64.0)
    assert bed.normal_low is None
    assert bed.normal_high is None
    assert bed.anomalous is False


def test_summarize_all_none_readings_produces_empty_metrics() -> None:
    sid = uuid4()
    readings = [_reading(sid, offset_sec=0), _reading(sid, offset_sec=1)]
    summary = summarize(sid, readings, {Metric.FLOW_RATE_PCT: (90.0, 110.0)})
    assert summary.n_readings == 2
    assert summary.metrics == []


def test_summarize_anomalous_above_below_and_on_bounds() -> None:
    sid = uuid4()
    ranges = {
        Metric.FLOW_RATE_PCT: (90.0, 110.0),
        Metric.BED_TEMP_C: (55.0, 65.0),
        Metric.Z_OFFSET_MM: (-0.05, 0.05),
        Metric.SPINDLE_AMP: (2.0, 4.0),
    }
    readings = [
        _reading(
            sid,
            flow_rate_pct=125.0,  # > high -> anomalous
            bed_temp_c=50.0,  # < low -> anomalous
            z_offset_mm=-0.05,  # == low -> normal
            spindle_amp=4.0,  # == high -> normal
        )
    ]

    summary = summarize(sid, readings, ranges)
    by_metric = {item.metric: item for item in summary.metrics}

    assert by_metric[Metric.FLOW_RATE_PCT].anomalous is True
    assert by_metric[Metric.BED_TEMP_C].anomalous is True
    assert by_metric[Metric.Z_OFFSET_MM].anomalous is False
    assert by_metric[Metric.SPINDLE_AMP].anomalous is False


def test_summarize_rejects_invalid_reference_range_and_non_finite_values() -> None:
    sid = uuid4()
    with pytest.raises(ValidationError):
        summarize(sid, [_reading(sid, flow_rate_pct=100.0)], {Metric.FLOW_RATE_PCT: (110.0, 90.0)})

    with pytest.raises(ValidationError):
        summarize(sid, [_reading(sid, flow_rate_pct=float("nan"))], {})


def test_holds_evaluates_gt_lt_boundaries_and_missing_metric() -> None:
    summary = SensorSummary(
        session_id=uuid4(),
        n_readings=2,
        metrics=[
            MetricSummary(
                metric=Metric.FLOW_RATE_PCT,
                mean=120.0,
                min=115.0,
                max=125.0,
                normal_low=90.0,
                normal_high=110.0,
                anomalous=True,
            ),
            MetricSummary(
                metric=Metric.BED_TEMP_C,
                mean=50.0,
                min=49.0,
                max=51.0,
                normal_low=55.0,
                normal_high=65.0,
                anomalous=True,
            ),
        ],
    )

    assert holds(
        SensorCondition(metric=Metric.FLOW_RATE_PCT, op=Comparator.GT, value=115.0), summary
    )
    assert not holds(
        SensorCondition(metric=Metric.FLOW_RATE_PCT, op=Comparator.GT, value=120.0), summary
    )
    assert not holds(
        SensorCondition(metric=Metric.FLOW_RATE_PCT, op=Comparator.GT, value=125.0), summary
    )

    assert holds(SensorCondition(metric=Metric.BED_TEMP_C, op=Comparator.LT, value=55.0), summary)
    assert not holds(
        SensorCondition(metric=Metric.BED_TEMP_C, op=Comparator.LT, value=50.0), summary
    )
    assert not holds(
        SensorCondition(metric=Metric.BED_TEMP_C, op=Comparator.LT, value=45.0), summary
    )

    # Missing metric must return False for both GT and LT
    assert not holds(
        SensorCondition(metric=Metric.SPINDLE_AMP, op=Comparator.GT, value=0.0), summary
    )
    assert not holds(
        SensorCondition(metric=Metric.SPINDLE_AMP, op=Comparator.LT, value=100.0), summary
    )
