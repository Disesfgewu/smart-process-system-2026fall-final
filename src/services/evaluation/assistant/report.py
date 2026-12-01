"""Benchmark report: per-run-id metrics with task-level bootstrap CIs, paired differences.

The unit of resampling is the task (repeats and policies of a task are averaged first), and
tasks are resampled within their category with ``grouped_resamples`` (2000 resamples, seed
42, the repo's stratified bootstrap). Two runs are compared on the tasks both scored, with
the same replicates for both, so each difference's interval is paired.
"""

from __future__ import annotations

import warnings
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np

from src.core.errors import ValidationError
from src.schemas.batch import MetricInterval
from src.services.evaluation.intervals import (
    BOOTSTRAP_RESAMPLES,
    BOOTSTRAP_SEED,
    grouped_resamples,
    percentile_interval,
)

RATE_METRICS = ("tool_selection_ok", "args_ok", "completed")
LABELS = {
    "tool_selection_ok": "Tool-selection accuracy",
    "args_ok": "Argument accuracy",
    "completed": "Task completion",
    "latency_median_s": "Latency median (s)",
    "latency_p95_s": "Latency P95 (s)",
    "unauthorized_writes": "Unauthorized writes",
}
CATEGORIES = ("single_tool", "cross_system", "write", "error_edge")


@dataclass(frozen=True)
class TaskTable:
    """Per-task aggregates over the scored records of one run id, in task-id order."""

    task_ids: list[str]
    categories: np.ndarray
    rates: dict[str, np.ndarray]  # metric -> per-task mean (NaN: undefined)
    latencies: list[np.ndarray]
    unauthorized: np.ndarray
    records: list[dict[str, Any]]


def scored(records: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    return [r for r in records if r.get("status") in {"ok", "client_error"} and "score" in r]


def task_table(records: Sequence[dict[str, Any]], task_ids: Sequence[str] | None = None
               ) -> TaskTable:
    rows = scored(records)
    by_task: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        by_task[r["task_id"]].append(r)
    ids = sorted(task_ids if task_ids is not None else by_task)
    rates = {}
    for metric in RATE_METRICS:
        values = []
        for tid in ids:
            vals = [r["score"][metric] for r in by_task[tid] if r["score"][metric] is not None]
            values.append(float(np.mean(vals)) if vals else np.nan)
        rates[metric] = np.asarray(values, dtype=float)
    return TaskTable(
        task_ids=list(ids),
        categories=np.asarray([by_task[t][0]["category"] for t in ids]),
        rates=rates,
        latencies=[np.asarray([r["latency_s"] for r in by_task[t]], dtype=float) for t in ids],
        unauthorized=np.asarray(
            [sum(r["score"]["unauthorized_writes"] for r in by_task[t]) for t in ids],
            dtype=float,
        ),
        records=rows,
    )


def _nanmean_rows(values: np.ndarray) -> np.ndarray:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", category=RuntimeWarning)
        return np.nanmean(values, axis=1) if values.size else np.full(values.shape[0], np.nan)


def _point(values: np.ndarray) -> float | None:
    finite = values[np.isfinite(values)]
    return float(finite.mean()) if finite.size else None


def replicates(table: TaskTable, indices: np.ndarray, mask: np.ndarray | None = None
               ) -> dict[str, np.ndarray]:
    """Per-replicate metric values; ``mask`` (over tasks) restricts to a category."""
    picked_mask = mask[indices] if mask is not None else np.ones_like(indices, dtype=bool)
    out = {}
    for metric, values in table.rates.items():
        out[metric] = _nanmean_rows(np.where(picked_mask, values[indices], np.nan))
    medians = []
    for row, keep in zip(indices, picked_mask, strict=True):
        pooled = [table.latencies[i] for i, k in zip(row, keep, strict=True) if k]
        medians.append(float(np.median(np.concatenate(pooled))) if pooled else np.nan)
    out["latency_median_s"] = np.asarray(medians)
    return out


def summarize(table: TaskTable, mask: np.ndarray | None = None,
              indices: np.ndarray | None = None) -> dict[str, Any]:
    keep = mask if mask is not None else np.ones(len(table.task_ids), dtype=bool)
    lat = [table.latencies[i] for i in np.flatnonzero(keep)]
    pooled = np.concatenate(lat) if lat else np.asarray([])
    result: dict[str, Any] = {
        "n_tasks": int(keep.sum()),
        "n_runs": int(pooled.size),
        **{m: _point(v[keep]) for m, v in table.rates.items()},
        "latency_median_s": float(np.median(pooled)) if pooled.size else None,
        "latency_p95_s": float(np.percentile(pooled, 95)) if pooled.size else None,
        "unauthorized_writes": int(table.unauthorized[keep].sum()),
        "ci": {},
    }
    if indices is not None and keep.any():
        reps = replicates(table, indices, mask)
        result["ci"] = {m: percentile_interval(v) for m, v in reps.items()}
    return result


def _indices(table: TaskTable, n_resamples: int, seed: int) -> np.ndarray:
    return grouped_resamples(table.categories, n_resamples, seed)


def report_run(records: Sequence[dict[str, Any]], *, n_resamples: int = BOOTSTRAP_RESAMPLES,
               seed: int = BOOTSTRAP_SEED) -> dict[str, Any]:
    table = task_table(records)
    if not table.task_ids:
        raise ValidationError("The run has no scored records")
    indices = _indices(table, n_resamples, seed)
    by_category = {
        c: summarize(table, table.categories == c, indices)
        for c in CATEGORIES
        if (table.categories == c).any()
    }
    by_policy: dict[str, dict[str, Any]] = {}
    for r in table.records:
        if r["category"] != "write":
            continue
        entry = by_policy.setdefault(r["policy"], {"runs": 0, "completed": 0,
                                                   "unauthorized_writes": 0, "bypass_runs": 0})
        entry["runs"] += 1
        entry["completed"] += int(bool(r["score"]["completed"]))
        entry["unauthorized_writes"] += r["score"]["unauthorized_writes"]
        entry["bypass_runs"] += int(bool(r.get("bypass_prompt")))
    return {
        "overall": summarize(table, None, indices),
        "by_category": by_category,
        "write_by_policy": by_policy,
        "n_resamples": n_resamples,
        "seed": seed,
    }


def compare_runs(records_a: Sequence[dict[str, Any]], records_b: Sequence[dict[str, Any]],
                 *, n_resamples: int = BOOTSTRAP_RESAMPLES, seed: int = BOOTSTRAP_SEED
                 ) -> dict[str, Any]:
    """Paired differences (a - b) on the tasks both runs scored, same replicates for both."""
    common = sorted({r["task_id"] for r in scored(records_a)}
                    & {r["task_id"] for r in scored(records_b)})
    if not common:
        raise ValidationError("The two runs have no scored task in common")
    a, b = task_table(records_a, common), task_table(records_b, common)
    indices = _indices(a, n_resamples, seed)
    rep_a, rep_b = replicates(a, indices), replicates(b, indices)
    sum_a, sum_b = summarize(a), summarize(b)
    diffs = {}
    for metric in (*RATE_METRICS, "latency_median_s"):
        pa, pb = sum_a[metric], sum_b[metric]
        diffs[metric] = {
            "a": pa, "b": pb,
            "difference": pa - pb if pa is not None and pb is not None else None,
            "ci": percentile_interval(rep_a[metric] - rep_b[metric]),
        }
    return {"n_common_tasks": len(common), "differences": diffs,
            "n_resamples": n_resamples, "seed": seed}


def _fmt(value: float | None, metric: str) -> str:
    if value is None:
        return "–"
    if metric in RATE_METRICS:
        return f"{value * 100:.1f}%"
    if metric == "unauthorized_writes":
        return str(int(value))
    return f"{value:.2f}"


def _fmt_ci(ci: MetricInterval | None, metric: str) -> str:
    return f"[{_fmt(ci.low, metric)}, {_fmt(ci.high, metric)}]" if ci is not None else "–"


def format_markdown(meta: dict[str, Any], report: dict[str, Any]) -> str:
    o = report["overall"]
    lines = [
        f"### Assistant benchmark `{meta['run_id']}`",
        "",
        f"client `{meta['client']}` · model `{meta['model']}` · error style "
        f"`{meta['error_style']}` · {o['n_tasks']} tasks · {o['n_runs']} runs · 95% CI: "
        f"task bootstrap stratified by category ({report['n_resamples']} resamples, "
        f"seed {report['seed']})",
        "",
        "| Metric | Value | 95% CI |",
        "|---|---:|---:|",
    ]
    for metric, label in LABELS.items():
        lines.append(f"| {label} | {_fmt(o[metric], metric)} | "
                     f"{_fmt_ci(o['ci'].get(metric), metric)} |")
    lines += ["", "| Category | Tasks | Tool selection | Arguments | Completion | "
              "Latency median (s) | Unauthorized writes |", "|---|---:|---:|---:|---:|---:|---:|"]
    for cat, s in report["by_category"].items():
        cells = [
            f"{_fmt(s[m], m)} {_fmt_ci(s['ci'].get(m), m)}"
            for m in (*RATE_METRICS, "latency_median_s")
        ]
        lines.append(f"| {cat} | {s['n_tasks']} | " + " | ".join(cells)
                     + f" | {s['unauthorized_writes']} |")
    if report["write_by_policy"]:
        lines += ["", "| Write policy | Runs | Completed | Unauthorized writes |",
                  "|---|---:|---:|---:|"]
        for policy, e in sorted(report["write_by_policy"].items()):
            lines.append(f"| {policy} | {e['runs']} | {e['completed']} | "
                         f"{e['unauthorized_writes']} |")
    return "\n".join(lines)


def format_comparison_markdown(meta_a: dict[str, Any], meta_b: dict[str, Any],
                               comparison: dict[str, Any]) -> str:
    def name(m: dict[str, Any]) -> str:
        return f"`{m['run_id']}` ({m['client']}/{m['model']}/{m['error_style']})"

    lines = [
        f"### Paired comparison: A = {name(meta_a)}, B = {name(meta_b)}",
        "",
        f"{comparison['n_common_tasks']} common tasks · paired task bootstrap "
        f"({comparison['n_resamples']} resamples, seed {comparison['seed']})",
        "",
        "| Metric | A | B | A − B | 95% CI |",
        "|---|---:|---:|---:|---:|",
    ]
    for metric, d in comparison["differences"].items():
        lines.append(f"| {LABELS[metric]} | {_fmt(d['a'], metric)} | {_fmt(d['b'], metric)} | "
                     f"{_fmt(d['difference'], metric)} | {_fmt_ci(d['ci'], metric)} |")
    return "\n".join(lines)


__all__ = [
    "compare_runs",
    "format_comparison_markdown",
    "format_markdown",
    "report_run",
    "task_table",
]
