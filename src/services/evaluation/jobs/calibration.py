"""Score-calibration job kind (``evoskill calibrate``)."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from src.core.config import Settings
from src.schemas.batch import BatchEvent
from src.schemas.calibration import CalibrationReport, CalibrationSpec
from src.schemas.common import BatchStatus
from src.services.evaluation.calibration import (
    calibration_events_path,
    calibration_finished_payload,
    calibration_report_path,
    list_calibration_reports,
    read_calibration_report,
    write_calibration_report,
)
from src.services.evaluation.jobs.base import JobKind, _Job


class CalibrationJobKind(JobKind):
    name = "calibration"
    command = "calibrate"
    id_flag = "--job-id"
    spec_type = CalibrationSpec
    event_type = BatchEvent
    id_field = "batch_id"

    def reports_dir(self, settings: Settings) -> Path:
        return settings.calibrations_dir

    def report_path(self, settings: Settings, job_id: str) -> Path:
        return calibration_report_path(settings, job_id)

    def events_path(self, settings: Settings, job_id: str) -> Path:
        return calibration_events_path(settings, job_id)

    def read_report(self, path: Path) -> CalibrationReport:
        return read_calibration_report(path)

    def write_report(self, path: Path, report: Any) -> None:
        write_calibration_report(path, report)

    def list_reports(self, settings: Settings) -> list[CalibrationReport]:
        return list_calibration_reports(settings.calibrations_dir)

    def running_report(
        self, job_id: str, spec: BaseModel, started_at: datetime
    ) -> CalibrationReport:
        assert isinstance(spec, CalibrationSpec)
        return CalibrationReport(
            job_id=job_id, spec=spec, status=BatchStatus.RUNNING, started_at=started_at
        )

    def terminal_report(
        self, job: _Job, previous: Any | None, status: BatchStatus, error: str | None
    ) -> CalibrationReport:
        base = previous if previous is not None else self.running_report(
            job.job_id, job.spec, job.started_at
        )
        return base.model_copy(
            update={"status": status, "error": error, "finished_at": datetime.now(UTC)}
        )

    def finished_payload(self, report: Any) -> dict[str, Any]:
        return calibration_finished_payload(report)
