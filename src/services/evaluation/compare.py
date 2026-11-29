"""``evoskill compare``: batches side by side on their common samples, paired bootstrap.

Each batch's metrics (with 95% intervals) are computed on the samples every compared batch
evaluated, in one sample order, so all batches share the same stratified replicates; each
pairwise balanced-accuracy difference takes its interval from those paired replicates.
"""

from __future__ import annotations

import itertools
from collections.abc import Sequence

import numpy as np

from src.core.errors import ValidationError
from src.schemas.batch import (
    BatchComparison,
    BatchItemResult,
    BatchReport,
    ComparedBatch,
    MetricInterval,
    PairedDifference,
)
from src.schemas.common import BatchItemStatus, SampleLabel
from src.services.evaluation.batch import compute_batch_metrics
from src.services.evaluation.intervals import (
    BOOTSTRAP_RESAMPLES,
    BOOTSTRAP_SEED,
    percentile_interval,
    replicate_rates,
    stratified_resamples,
)

EVALUATED_STATUSES = (BatchItemStatus.SCORED, BatchItemStatus.UNPARSED)


def _evaluated_by_id(report: BatchReport) -> dict[str, BatchItemResult]:
    return {i.sample_id: i for i in report.items if i.status in EVALUATED_STATUSES}


def _aligned_common_items(
    reports: Sequence[BatchReport],
) -> tuple[list[str], list[list[BatchItemResult]]]:
    """Sample ids every batch evaluated (sorted) and each batch's items in that order."""
    if len(reports) < 2:
        raise ValidationError("compare needs at least two batches")
    ids = [r.batch_id for r in reports]
    if len(set(ids)) != len(ids):
        raise ValidationError(f"compare needs distinct batches, got {ids}")
    evaluated = [_evaluated_by_id(r) for r in reports]
    common = sorted(set.intersection(*(set(e) for e in evaluated)))
    if not common:
        raise ValidationError("The batches have no evaluated sample in common")
    for sample_id in common:
        if len({e[sample_id].label for e in evaluated}) != 1:
            raise ValidationError(f"Sample {sample_id} has different labels across batches")
    return common, [[e[sid] for sid in common] for e in evaluated]


def _difference(a: float | None, b: float | None) -> float | None:
    return a - b if a is not None and b is not None else None


def compare_reports(
    reports: Sequence[BatchReport],
    *,
    n_resamples: int = BOOTSTRAP_RESAMPLES,
    seed: int = BOOTSTRAP_SEED,
) -> BatchComparison:
    """Metrics of each batch on the samples all of them evaluated, plus every pairwise
    balanced-accuracy difference with its paired (same replicates) 95% interval."""
    common, aligned = _aligned_common_items(reports)
    is_defect = np.asarray([i.label is SampleLabel.DEFECT for i in aligned[0]], dtype=bool)
    indices = stratified_resamples(is_defect, n_resamples, seed)
    replicates = [replicate_rates(items, indices).balanced_accuracy for items in aligned]
    metrics = [compute_batch_metrics(items) for items in aligned]
    differences = [
        PairedDifference(
            first=reports[a].batch_id,
            second=reports[b].batch_id,
            difference=_difference(metrics[a].balanced_accuracy, metrics[b].balanced_accuracy),
            ci=percentile_interval(replicates[a] - replicates[b]),
        )
        for a, b in itertools.combinations(range(len(reports)), 2)
    ]
    return BatchComparison(
        n_common=len(common),
        n_resamples=n_resamples,
        seed=seed,
        sample_ids=common,
        batches=[
            ComparedBatch(
                batch_id=report.batch_id,
                strategy=report.spec.strategy,
                decision=report.spec.decision,
                reference_policy=report.spec.reference_policy,
                metrics=m,
            )
            for report, m in zip(reports, metrics, strict=True)
        ],
        differences=differences,
    )


def _fmt(value: float | None) -> str:
    return f"{value:.4f}" if value is not None else "N/A"


def format_interval(point: float | None, ci: MetricInterval | None) -> str:
    if ci is None:
        return _fmt(point)
    return f"{_fmt(point)} [{ci.low:.4f}, {ci.high:.4f}]"


def format_comparison(comparison: BatchComparison) -> str:
    lines = [
        f"Paired comparison on {comparison.n_common} common samples "
        f"(stratified bootstrap, {comparison.n_resamples} resamples, seed {comparison.seed}, "
        "95% intervals)",
    ]
    for entry in comparison.batches:
        m = entry.metrics
        lines.append(
            f"- {entry.batch_id} strategy={entry.strategy.value} "
            f"decision={entry.decision.value} reference={entry.reference_policy.value}"
        )
        lines.append(
            f"    balanced_accuracy     : "
            f"{format_interval(m.balanced_accuracy, m.balanced_accuracy_ci)}"
        )
        lines.append(
            f"    good_false_alarm_rate : "
            f"{format_interval(m.good_false_alarm_rate, m.good_false_alarm_rate_ci)}"
        )
        for kind, value in m.recall_by_kind.items():
            lines.append(
                f"    recall[{kind}]".ljust(26)
                + f": {format_interval(value, m.recall_ci_by_kind.get(kind))}"
            )
        lines.append(f"    auroc                 : {_fmt(m.auroc)}")
    lines.append("Balanced accuracy differences (first - second):")
    for diff in comparison.differences:
        lines.append(
            f"  {diff.first} - {diff.second} : {format_interval(diff.difference, diff.ci)}"
        )
    return "\n".join(lines)


__all__ = ["compare_reports", "format_comparison", "format_interval"]
