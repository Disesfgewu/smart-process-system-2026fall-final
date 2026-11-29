"""Batch-test job kind (``evoskill batch``)."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from src.core.config import Settings
from src.schemas.batch import BatchEvent, BatchItemResult, BatchReport, BatchSpec, BatchSummary
from src.schemas.common import BatchEventType, BatchItemStatus, BatchStatus
from src.services.evaluation.batch import (
    NOT_EVALUATED,
    batch_events_path,
    batch_report_path,
    compute_batch_metrics,
    list_reports,
    read_report,
    write_report,
)
from src.services.evaluation.jobs.base import JobKind, _Job


class BatchJobKind(JobKind):
    name = "batch"
    command = "batch"
    id_flag = "--batch-id"
    spec_type = BatchSpec
    event_type = BatchEvent
    id_field = "batch_id"

    def reports_dir(self, settings: Settings) -> Path:
        return settings.batches_dir

    def report_path(self, settings: Settings, job_id: str) -> Path:
        return batch_report_path(settings, job_id)

    def events_path(self, settings: Settings, job_id: str) -> Path:
        return batch_events_path(settings, job_id)

    def read_report(self, path: Path) -> BatchReport:
        return read_report(path)

    def write_report(self, path: Path, report: Any) -> None:
        write_report(path, report)

    def list_reports(self, settings: Settings) -> list[BatchSummary]:
        return list_reports(settings.batches_dir)

    def running_report(self, job_id: str, spec: BaseModel, started_at: datetime) -> BatchReport:
        assert isinstance(spec, BatchSpec)
        return BatchReport(
            batch_id=job_id, spec=spec, status=BatchStatus.RUNNING, started_at=started_at
        )

    @staticmethod
    def _items_from_events(job: _Job) -> list[BatchItemResult]:
        """Rebuild per-sample results from the streamed events (unfinished ones unscored)."""
        samples: list[dict[str, object]] = []
        results: dict[str, BatchItemResult] = {}
        for event in job.events:
            if event.type is BatchEventType.STARTED:
                samples = list(event.payload.get("samples", []))
            elif event.type is BatchEventType.ITEM:
                item = BatchItemResult.model_validate(event.payload.get("item"))
                results[item.sample_id] = item
        items: list[BatchItemResult] = []
        for sample in samples:
            done = results.pop(str(sample.get("sample_id")), None)
            items.append(
                done
                or BatchItemResult.model_validate(
                    {**sample, "status": BatchItemStatus.UNSCORED, "error": NOT_EVALUATED}
                )
            )
        return [*items, *results.values()]

    def terminal_report(
        self, job: _Job, previous: Any | None, status: BatchStatus, error: str | None
    ) -> BatchReport:
        assert isinstance(job.spec, BatchSpec)
        items = self._items_from_events(job)
        return BatchReport(
            batch_id=job.job_id,
            spec=job.spec,
            status=status,
            started_at=previous.started_at if previous is not None else job.started_at,
            finished_at=datetime.now(UTC),
            patchcore_threshold=previous.patchcore_threshold if previous is not None else None,
            vlm_min_confidence=previous.vlm_min_confidence if previous is not None else None,
            decision_threshold=previous.decision_threshold if previous is not None else None,
            calibration_id=previous.calibration_id if previous is not None else None,
            references=previous.references if previous is not None else [],
            items=items,
            metrics=compute_batch_metrics(items),
            error=error,
        )

    def finished_payload(self, report: Any) -> dict[str, Any]:
        return {
            "status": report.status.value,
            "error": report.error,
            "metrics": report.metrics.model_dump(mode="json") if report.metrics else None,
        }
