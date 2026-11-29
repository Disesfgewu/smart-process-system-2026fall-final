"""Batch report storage (one JSON file per batch, plus its JSONL events) and terminal summary."""

from __future__ import annotations

import logging
from pathlib import Path

from src.core.config import Settings
from src.schemas.batch import BatchReport, BatchSummary
from src.services.evaluation.batch.jobs import (
    JOB_ID_RE,
    job_file,
    read_json_report,
    write_json_report,
)
from src.services.evaluation.batch.metrics import format_interval, format_value

logger = logging.getLogger(__name__)


def batch_report_path(settings: Settings, batch_id: str) -> Path:
    return job_file(settings.batches_dir, batch_id, "batch", ".json")


def batch_events_path(settings: Settings, batch_id: str) -> Path:
    return job_file(settings.batches_dir, batch_id, "batch", ".events.jsonl")


def write_report(path: Path, report: BatchReport) -> None:
    write_json_report(path, report)


def read_report(path: Path) -> BatchReport:
    return read_json_report(path, BatchReport, "Batch")


def list_reports(batches_dir: Path) -> list[BatchSummary]:
    """History rows for every readable report, newest first."""
    summaries: list[BatchSummary] = []
    if not batches_dir.is_dir():
        return summaries
    for path in batches_dir.glob("*.json"):
        if not JOB_ID_RE.fullmatch(path.stem):
            continue
        try:
            report = read_report(path)
        except (OSError, ValueError) as exc:
            logger.warning("Skipping unreadable batch report %s: %s", path, exc)
            continue
        summaries.append(summarize(report))
    summaries.sort(key=lambda s: (s.started_at, s.batch_id), reverse=True)
    return summaries


def summarize(report: BatchReport) -> BatchSummary:
    return BatchSummary(
        batch_id=report.batch_id,
        status=report.status,
        strategy=report.spec.strategy,
        dataset=report.spec.dataset,
        categories=sorted({item.category for item in report.items})
        or list(report.spec.categories),
        started_at=report.started_at,
        finished_at=report.finished_at,
        metrics=report.metrics,
    )


def _metric_rows(report: BatchReport) -> list[tuple[str, str]]:
    m = report.metrics
    assert m is not None
    return [
        ("samples (total/evaluated/unscored/error)",
         f"{m.n_total}/{m.n_evaluated}/{m.n_unscored}/{m.n_error}"),
        ("TP/FP/TN/FN", f"{m.tp}/{m.fp}/{m.tn}/{m.fn}"),
        ("accuracy", format_value(m.accuracy)),
        (
            "balanced_accuracy [95% CI]",
            format_interval(m.balanced_accuracy, m.balanced_accuracy_ci),
        ),
        *(
            (f"recall[{kind}] [95% CI]", format_interval(val, m.recall_ci_by_kind.get(kind)))
            for kind, val in m.recall_by_kind.items()
        ),
        (
            "good_false_alarm_rate [95% CI]",
            format_interval(m.good_false_alarm_rate, m.good_false_alarm_rate_ci),
        ),
        ("auroc", format_value(m.auroc)),
        ("mean_latency_s", format_value(m.mean_latency_s, 3)),
        ("vlm_calls / unparsed", f"{m.vlm_calls} / {m.unparsed}"),
        ("cache_hits", str(m.cache_hits)),
    ]


def format_batch_summary(report: BatchReport, report_path: Path | None = None) -> str:
    lines = [
        f"Batch {report.batch_id} [{report.status.value}] strategy={report.spec.strategy.value} "
        f"dataset={report.spec.dataset} reference={report.spec.reference_policy.value} "
        f"decision={report.spec.decision.value}",
    ]
    if report.decision_threshold is not None:
        lines.append(
            f"Decision threshold: {report.decision_threshold:.4f}"
            + (f" (calibration {report.calibration_id})" if report.calibration_id else "")
        )
    if report.error:
        lines.append(f"Error: {report.error}")
    if report.metrics is not None:
        rows = _metric_rows(report)
        width = max(len(k) for k, _ in rows)
        lines.extend(f"  {k.ljust(width)} : {v}" for k, v in rows)
    if report_path is not None:
        lines.append(f"Report: {report_path}")
    return "\n".join(lines)


__all__ = [
    "batch_events_path",
    "batch_report_path",
    "format_batch_summary",
    "list_reports",
    "read_report",
    "summarize",
    "write_report",
]
