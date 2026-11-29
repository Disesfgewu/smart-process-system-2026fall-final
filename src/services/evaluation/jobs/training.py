"""Prompt-training job kind (``evoskill train-prompt``)."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from src.core.config import Settings
from src.schemas.common import BatchStatus
from src.schemas.training import TrainingEvent, TrainingReport, TrainingSpec, TrainingSummary
from src.services.evaluation.jobs.base import JobKind, _Job
from src.services.evaluation.prompt_training import (
    list_training_reports,
    read_training_report,
    training_events_path,
    training_finished_payload,
    training_report_path,
    write_training_report,
)


class TrainingJobKind(JobKind):
    name = "training"
    command = "train-prompt"
    id_flag = "--training-id"
    spec_type = TrainingSpec
    event_type = TrainingEvent
    id_field = "training_id"

    def reports_dir(self, settings: Settings) -> Path:
        return settings.trainings_dir

    def report_path(self, settings: Settings, job_id: str) -> Path:
        return training_report_path(settings, job_id)

    def events_path(self, settings: Settings, job_id: str) -> Path:
        return training_events_path(settings, job_id)

    def read_report(self, path: Path) -> TrainingReport:
        return read_training_report(path)

    def write_report(self, path: Path, report: Any) -> None:
        write_training_report(path, report)

    def list_reports(self, settings: Settings) -> list[TrainingSummary]:
        return list_training_reports(settings.trainings_dir)

    def running_report(
        self, job_id: str, spec: BaseModel, started_at: datetime
    ) -> TrainingReport:
        assert isinstance(spec, TrainingSpec)
        return TrainingReport(
            training_id=job_id, spec=spec, status=BatchStatus.RUNNING, started_at=started_at
        )

    def terminal_report(
        self, job: _Job, previous: Any | None, status: BatchStatus, error: str | None
    ) -> TrainingReport:
        # The trainer checkpoints after every candidate: keep that progress, mark it final.
        base = previous if previous is not None else self.running_report(
            job.job_id, job.spec, job.started_at
        )
        return base.model_copy(
            update={
                "status": status,
                "error": error,
                "stop_reason": "cancelled" if status is BatchStatus.CANCELLED else "error",
                "finished_at": datetime.now(UTC),
            }
        )

    def finished_payload(self, report: Any) -> dict[str, Any]:
        return training_finished_payload(report)
