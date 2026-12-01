"""95% bootstrap intervals of batch rates (the core shared by batches and comparisons).

Resampling is stratified by label: each replicate draws, with replacement, as many good items
from the good items and as many defect items from the defect items as the batch has, so both
class sizes stay fixed. ``BOOTSTRAP_RESAMPLES`` replicates with a fixed seed; the interval is
the 2.5/97.5 percentile of the replicate rates. The draw depends only on the item labels in
order and the seed, so batches over the same samples in the same order share every replicate:
that is what makes ``compare_reports`` (src/services/evaluation/compare.py) paired.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

import numpy as np

from src.schemas.batch import BatchItemResult, MetricInterval
from src.schemas.common import AnomalyKind, BatchItemStatus, SampleLabel

BOOTSTRAP_RESAMPLES = 2000
BOOTSTRAP_SEED = 42
CI_LEVEL = 0.95



def _predictions(items: Sequence[BatchItemResult]) -> np.ndarray:
    """Predicted defect per item; an unparsed answer counts as wrong (as in the tally)."""
    return np.asarray(
        [
            item.predicted_defect
            if item.status is BatchItemStatus.SCORED and item.predicted_defect is not None
            else item.label is not SampleLabel.DEFECT
            for item in items
        ],
        dtype=bool,
    )


def grouped_resamples(
    groups: Sequence[object] | np.ndarray,
    n_resamples: int = BOOTSTRAP_RESAMPLES,
    seed: int = BOOTSTRAP_SEED,
) -> np.ndarray:
    """(n_resamples, n) item indices, resampled with replacement within each group.

    Groups are visited in sorted order and each keeps its size, so every replicate holds
    the same number of items of each group (the columns of one group are contiguous).
    """
    labels = np.asarray(groups)
    rng = np.random.default_rng(seed)
    columns = []
    for label in sorted(set(labels.tolist())):
        members = np.flatnonzero(labels == label)
        if members.size:
            columns.append(members[rng.integers(0, members.size, (n_resamples, members.size))])
    if not columns:
        return np.zeros((n_resamples, 0), dtype=np.int64)
    return np.concatenate(columns, axis=1)


def stratified_resamples(
    is_defect: np.ndarray, n_resamples: int = BOOTSTRAP_RESAMPLES, seed: int = BOOTSTRAP_SEED
) -> np.ndarray:
    """(n_resamples, n) item indices, resampled with replacement within each label."""
    return grouped_resamples(np.asarray(is_defect, dtype=bool), n_resamples, seed)


@dataclass(frozen=True)
class ReplicateRates:
    """Per-replicate rates (NaN where a rate is undefined in that replicate)."""

    balanced_accuracy: np.ndarray
    good_false_alarm_rate: np.ndarray
    recall_by_kind: Mapping[str, np.ndarray]


def _mean_where(values: np.ndarray, mask: np.ndarray) -> np.ndarray:
    counts = mask.sum(axis=1)
    sums = (values & mask).sum(axis=1)
    with np.errstate(invalid="ignore", divide="ignore"):
        return np.where(counts > 0, sums / np.maximum(counts, 1), np.nan)


def replicate_rates(
    items: Sequence[BatchItemResult], indices: np.ndarray
) -> ReplicateRates:
    """Rates of every replicate of ``indices`` over the evaluated ``items``."""
    is_defect = np.asarray([i.label is SampleLabel.DEFECT for i in items], dtype=bool)
    predicted = _predictions(items)
    defect = is_defect[indices]
    pred = predicted[indices]
    recall = _mean_where(pred, defect)
    false_alarm = _mean_where(pred, ~defect)
    # Mean of the class rates present (as ConfusionTally.balanced_accuracy).
    rates = np.stack([recall, 1.0 - false_alarm])
    present = np.isfinite(rates)
    with np.errstate(invalid="ignore"):
        balanced = np.where(present, rates, 0.0).sum(axis=0) / present.sum(axis=0)
    kinds = np.asarray([i.anomaly_kind.value for i in items])
    by_kind = {
        kind.value: _mean_where(pred, defect & (kinds[indices] == kind.value))
        for kind in sorted({i.anomaly_kind for i in items}, key=lambda k: k.value)
        if kind is not AnomalyKind.NONE
    }
    return ReplicateRates(
        balanced_accuracy=balanced, good_false_alarm_rate=false_alarm, recall_by_kind=by_kind
    )


def percentile_interval(values: np.ndarray, level: float = CI_LEVEL) -> MetricInterval | None:
    finite = values[np.isfinite(values)]
    if finite.size == 0:
        return None
    tail = (1.0 - level) / 2.0 * 100.0
    low, high = np.percentile(finite, [tail, 100.0 - tail])
    return MetricInterval(low=float(low), high=float(high))


@dataclass(frozen=True)
class MetricIntervals:
    balanced_accuracy: MetricInterval | None
    good_false_alarm_rate: MetricInterval | None
    recall_by_kind: dict[str, MetricInterval | None]


def metric_intervals(
    evaluated: Sequence[BatchItemResult],
    *,
    n_resamples: int = BOOTSTRAP_RESAMPLES,
    seed: int = BOOTSTRAP_SEED,
) -> MetricIntervals:
    """95% intervals of balanced accuracy, good false-alarm rate and recall per kind."""
    if not evaluated:
        return MetricIntervals(None, None, {})
    is_defect = np.asarray([i.label is SampleLabel.DEFECT for i in evaluated], dtype=bool)
    rates = replicate_rates(evaluated, stratified_resamples(is_defect, n_resamples, seed))
    return MetricIntervals(
        balanced_accuracy=percentile_interval(rates.balanced_accuracy),
        good_false_alarm_rate=percentile_interval(rates.good_false_alarm_rate),
        recall_by_kind={
            kind: percentile_interval(values) for kind, values in rates.recall_by_kind.items()
        },
    )


__all__ = [
    "BOOTSTRAP_RESAMPLES",
    "BOOTSTRAP_SEED",
    "MetricIntervals",
    "ReplicateRates",
    "grouped_resamples",
    "metric_intervals",
    "percentile_interval",
    "replicate_rates",
    "stratified_resamples",
]
