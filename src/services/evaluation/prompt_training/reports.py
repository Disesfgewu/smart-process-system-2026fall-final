"""Training report files, history rows, the FINISHED payload and the terminal summary."""

from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path
from typing import Any

from src.core.config import Settings
from src.core.errors import ValidationError
from src.schemas.batch import BatchMetrics
from src.schemas.training import CandidateResult, TrainingReport, TrainingSummary
from src.services.evaluation.batch.jobs import (
    checked_job_id,
    job_file,
    new_job_id,
    read_json_report,
    write_json_report,
)
from src.services.evaluation.batch.metrics import format_value
from src.services.evaluation.prompt_training.candidates import beats

logger = logging.getLogger(__name__)


def new_training_id(now: datetime | None = None) -> str:
    return new_job_id(now)


def checked_training_id(training_id: str) -> str:
    return checked_job_id(training_id, "training")


def training_report_path(settings: Settings, training_id: str) -> Path:
    return job_file(settings.trainings_dir, training_id, "training", ".json")


def training_events_path(settings: Settings, training_id: str) -> Path:
    return job_file(settings.trainings_dir, training_id, "training", ".events.jsonl")


def write_training_report(path: Path, report: TrainingReport) -> None:
    write_json_report(path, report)


def read_training_report(path: Path) -> TrainingReport:
    return read_json_report(path, TrainingReport, "Training")


def _reward(metrics: BatchMetrics | None) -> float | None:
    return metrics.balanced_accuracy if metrics is not None else None


def summarize_training(report: TrainingReport) -> TrainingSummary:
    spec = report.spec
    return TrainingSummary(
        training_id=report.training_id,
        status=report.status,
        dataset=spec.dataset,
        category=spec.category,
        skill=spec.skill,
        strategy=spec.strategy,
        started_at=report.started_at,
        finished_at=report.finished_at,
        initial_reward=report.initial.reward if report.initial else None,
        best_reward=report.best.reward if report.best else None,
        holdout_initial_reward=_reward(report.holdout_initial),
        holdout_best_reward=_reward(report.holdout_best),
        n_candidates=len(report.candidates),
        vlm_calls=report.vlm_calls,
        no_best_reason=report.no_best_reason,
    )


def list_training_reports(trainings_dir: Path) -> list[TrainingSummary]:
    """History rows for every readable training report, newest first."""
    summaries: list[TrainingSummary] = []
    if not trainings_dir.is_dir():
        return summaries
    for path in trainings_dir.glob("*.json"):
        try:
            checked_training_id(path.stem)
            report = read_training_report(path)
        except (ValidationError, OSError, ValueError) as exc:
            if not path.name.endswith(".spec.json"):
                logger.warning("Skipping unreadable training report %s: %s", path, exc)
            continue
        summaries.append(summarize_training(report))
    summaries.sort(key=lambda s: (s.started_at, s.training_id), reverse=True)
    return summaries


def training_finished_payload(report: TrainingReport) -> dict[str, Any]:
    return {
        "status": report.status.value,
        "error": report.error,
        "stop_reason": report.stop_reason,
        "initial_reward": report.initial.reward if report.initial else None,
        "best_reward": report.best.reward if report.best else None,
        "holdout_initial_reward": _reward(report.holdout_initial),
        "holdout_best_reward": _reward(report.holdout_best),
        "no_best_reason": report.no_best_reason,
        "vlm_calls": report.vlm_calls,
    }


# --- terminal summary -----------------------------------------------------------------------


def format_candidate_line(candidate: CandidateResult) -> str:
    if candidate.rejected_reason is not None:
        return (
            f"  round {candidate.round} candidate #{candidate.candidate_id}: "
            f"rejected ({candidate.rejected_reason})"
        )
    m = candidate.metrics
    fa = m.good_false_alarm_rate if m is not None else None
    threshold = (
        f" threshold={candidate.decision_threshold:.4f}"
        if candidate.decision_threshold is not None
        else ""
    )
    excluded = f" excluded ({candidate.excluded_reason})" if candidate.excluded_reason else ""
    return (
        f"  round {candidate.round} candidate #{candidate.candidate_id}: "
        f"reward={format_value(candidate.reward)} false_alarm={format_value(fa)} "
        f"vlm_calls={m.vlm_calls if m is not None else 0}{threshold}{excluded}"
    )


def _dev_reward_lines(report: TrainingReport) -> list[str]:
    """Dev reward per candidate and the running best (within the cap) per round."""
    if report.initial is None:
        return []
    lines = ["Dev rewards (balanced accuracy):", format_candidate_line(report.initial)]
    lines.extend(format_candidate_line(c) for c in report.candidates)
    best = report.initial if beats(report.initial, None) else None
    rounds: dict[int, float | None] = {0: best.reward if best else None}
    for cand in report.candidates:
        if beats(cand, best):
            best = cand
        rounds[cand.round] = best.reward if best else None
    lines.append(
        "Best reward per round: "
        + ", ".join(f"r{r}={format_value(v)}" for r, v in sorted(rounds.items()))
    )
    return lines


def _holdout_lines(report: TrainingReport) -> list[str]:
    """Initial vs best checklist metrics on the holdout split (empty when not evaluated);
    without a best within the cap only the initial (baseline) column is shown."""
    hi, hb = report.holdout_initial, report.holdout_best
    if hi is None:
        return []
    kinds = sorted(set(hi.recall_by_kind) | set(hb.recall_by_kind if hb else {}))
    rows = [
        ("balanced_accuracy", hi.balanced_accuracy, hb.balanced_accuracy if hb else None),
        ("accuracy", hi.accuracy, hb.accuracy if hb else None),
        *(
            (
                f"recall[{kind}]",
                hi.recall_by_kind.get(kind),
                hb.recall_by_kind.get(kind) if hb else None,
            )
            for kind in kinds
        ),
        (
            "good_false_alarm_rate",
            hi.good_false_alarm_rate,
            hb.good_false_alarm_rate if hb else None,
        ),
    ]
    width = max(len(name) for name, _a, _b in rows)
    if hb is None:
        return [
            f"Holdout ({len(report.holdout_samples)} samples): initial only "
            f"(best not checked: {report.no_best_reason or 'no best'})",
            *(f"  {name.ljust(width)} : {format_value(a)}" for name, a, _b in rows),
        ]
    return [
        f"Holdout ({len(report.holdout_samples)} samples): initial -> best",
        *(
            f"  {name.ljust(width)} : {format_value(a)} -> {format_value(b)}"
            for name, a, b in rows
        ),
    ]


def format_training_summary(report: TrainingReport, report_path: Path | None = None) -> str:
    spec = report.spec
    lines = [
        f"Prompt training {report.training_id} [{report.status.value}] "
        f"skill={spec.skill} category={spec.category} strategy={spec.strategy.value}",
        f"Stop reason: {report.stop_reason or '-'}; VLM calls {report.vlm_calls} "
        f"(cap {spec.max_vlm_calls}); proposal calls {report.proposal_calls}",
    ]
    if report.error:
        lines.append(f"Error: {report.error}")
    lines.extend(_dev_reward_lines(report))
    if report.best is not None:
        tag = (
            f"candidate #{report.best.candidate_id}" if report.improved else "initial checklist"
        )
        lines.append(f"Best: {tag} reward={format_value(report.best.reward)}")
    elif report.no_best_reason is not None:
        lines.append(f"Best: none ({report.no_best_reason})")
    lines.extend(_holdout_lines(report))
    if report_path is not None:
        lines.append(f"Report: {report_path}")
    return "\n".join(lines)


__all__ = [
    "checked_training_id",
    "format_candidate_line",
    "format_training_summary",
    "list_training_reports",
    "new_training_id",
    "read_training_report",
    "summarize_training",
    "training_events_path",
    "training_finished_payload",
    "training_report_path",
    "write_training_report",
]
