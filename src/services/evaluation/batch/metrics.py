"""Batch metrics (the single implementation) and their terminal formatting."""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np

from src.schemas.batch import BatchItemResult, BatchMetrics, MetricInterval
from src.schemas.common import AnomalyKind, BatchItemStatus, SampleLabel
from src.services.evaluation.benchmarks.base import compute_auroc, tally_predictions
from src.services.evaluation.intervals import metric_intervals

# Items whose prediction counts toward the metrics (an unparsed answer counts as an error).
EVALUATED_STATUSES = (BatchItemStatus.SCORED, BatchItemStatus.UNPARSED)


def _count_status(items: Sequence[BatchItemResult], status: BatchItemStatus) -> int:
    return sum(1 for i in items if i.status is status)


def _anomaly_kinds(evaluated: Sequence[BatchItemResult]) -> list[AnomalyKind]:
    """Distinct non-NONE anomaly kinds among evaluated items, sorted by value."""
    return sorted(
        {i.anomaly_kind for i in evaluated if i.anomaly_kind is not AnomalyKind.NONE},
        key=lambda k: k.value,
    )


def _batch_auroc(evaluated: Sequence[BatchItemResult]) -> float | None:
    """AUROC when every evaluated item has a score and both classes are present, else None."""
    scores = [i.anomaly_score for i in evaluated]
    labels = [1 if i.label is SampleLabel.DEFECT else 0 for i in evaluated]
    if not (evaluated and all(s is not None for s in scores) and 0 < sum(labels) < len(labels)):
        return None
    return compute_auroc(np.asarray(labels, dtype=np.int64), np.asarray(scores, dtype=np.float64))


def _mean_latency(items: Sequence[BatchItemResult]) -> float | None:
    timed = [i.latency_s for i in items if i.status is not BatchItemStatus.UNSCORED]
    return (sum(timed) / len(timed)) if timed else None


def compute_batch_metrics(items: Sequence[BatchItemResult]) -> BatchMetrics:
    """Confusion matrix and rates over SCORED/UNPARSED items via the shared benchmark tally,
    with 95% stratified bootstrap intervals (``intervals.metric_intervals``)."""
    evaluated = [i for i in items if i.status in EVALUATED_STATUSES]
    intervals = metric_intervals(evaluated)
    tally = tally_predictions(
        (
            item.label is SampleLabel.DEFECT,
            item.predicted_defect if item.status is BatchItemStatus.SCORED else None,
            item.anomaly_kind,
        )
        for item in evaluated
    )
    return BatchMetrics(
        n_total=len(items),
        n_evaluated=len(evaluated),
        n_unscored=_count_status(items, BatchItemStatus.UNSCORED),
        n_error=_count_status(items, BatchItemStatus.ERROR),
        tp=tally.tp,
        fp=tally.fp,
        tn=tally.tn,
        fn=tally.fn,
        accuracy=tally.accuracy,
        balanced_accuracy=tally.balanced_accuracy,
        recall_by_kind={kind.value: tally.recall(kind) for kind in _anomaly_kinds(evaluated)},
        good_false_alarm_rate=tally.good_false_alarm_rate,
        auroc=_batch_auroc(evaluated),
        mean_latency_s=_mean_latency(items),
        vlm_calls=sum(i.vlm_requests for i in items),
        cache_hits=sum(1 for i in items if i.cache_hit),
        unparsed=sum(
            1
            for i in items
            if i.vlm_called and i.vlm is None and i.status is not BatchItemStatus.ERROR
        ),
        balanced_accuracy_ci=intervals.balanced_accuracy,
        recall_ci_by_kind=intervals.recall_by_kind,
        good_false_alarm_rate_ci=intervals.good_false_alarm_rate,
    )


def format_value(value: float | None, digits: int = 4) -> str:
    """A metric for the terminal: fixed digits, ``N/A`` when undefined."""
    return f"{value:.{digits}f}" if value is not None else "N/A"


def format_interval(point: float | None, ci: MetricInterval | None) -> str:
    """A metric with its 95% interval, ``point [low, high]`` (the point alone without one)."""
    if ci is None:
        return format_value(point)
    return f"{format_value(point)} [{ci.low:.4f}, {ci.high:.4f}]"


__all__ = [
    "EVALUATED_STATUSES",
    "compute_batch_metrics",
    "format_interval",
    "format_value",
]
