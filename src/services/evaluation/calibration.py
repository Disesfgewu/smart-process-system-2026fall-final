"""Score calibration: VLM anomaly scores on the calibration set (good only) -> a threshold.

One-class: only train/good images of the category's calibration set are scored (never the
reference pool, dev or holdout), so no defect label is needed. ``good_max`` keeps the highest
good anomaly score; the calibrated decision then calls a defect when the score exceeds it.
The run is an ordinary VLM batch (BatchRunner, observation cache, budget, events), followed
by one ``score_calibrations`` row whose scope is (checklist, model, effort, reference policy).
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from src.core.config import Settings, write_atomic
from src.core.errors import NotFoundError, ValidationError
from src.db.models import ScoreCalibration
from src.schemas.batch import BatchEvent, BatchItemResult, BatchSpec
from src.schemas.calibration import CalibrationReport, CalibrationSpec
from src.schemas.common import (
    BatchEventType,
    BatchItemStatus,
    BatchStatus,
    BatchStrategy,
    CalibrationMethod,
    ReferencePolicy,
    SampleLabel,
    SampleSplit,
    TrainRole,
)
from src.schemas.llm import ModelIdentity
from src.services.datasets import DatasetCatalog
from src.services.evaluation.batch import (
    BatchRunner,
    EmitEvent,
    ResolvedBatch,
    checked_job_id,
    new_job_id,
    resolve_batch,
)
from src.services.llm.decision import CALIBRATORS, calibration_scope, good_max
from src.services.llm.reasoner import reasoner_identity

if TYPE_CHECKING:
    from src.db.repos import Repositories
    from src.services.llm.reasoner import Reasoner

logger = logging.getLogger(__name__)


def calibration_scores(items: Sequence[BatchItemResult]) -> list[tuple[str, float]]:
    """(sample_id, anomaly score) of every scored good item (unparsed/failed ones excluded)."""
    return [
        (item.sample_id, item.vlm.anomaly_score)
        for item in items
        if item.status is BatchItemStatus.SCORED
        and item.label is SampleLabel.GOOD
        and item.vlm is not None
    ]


def vlm_calibration(
    items: Sequence[BatchItemResult],
    resolved: ResolvedBatch,
    identity: ModelIdentity,
    *,
    method: CalibrationMethod = CalibrationMethod.GOOD_MAX,
    reference_policy: ReferencePolicy,
) -> ScoreCalibration:
    """The calibration row of a scored calibration set (not stored yet)."""
    scored = calibration_scores(items)
    source = next(iter(resolved.checklists.values()))
    record = resolved.samples[0]
    return ScoreCalibration(
        calibration_id=uuid4(),
        scope=calibration_scope(source.checklist, identity, reference_policy),
        method=method,
        threshold=CALIBRATORS[method]([score for _sid, score in scored]),
        dataset=record.dataset,
        category=record.category,
        sample_ids=[sid for sid, _score in scored],
        created_at=datetime.now(UTC),
    )


# --- files ---------------------------------------------------------------------------------


def calibration_report_path(settings: Settings, job_id: str) -> Path:
    return settings.calibrations_dir / f"{checked_job_id(job_id, 'calibration')}.json"


def calibration_events_path(settings: Settings, job_id: str) -> Path:
    return settings.calibrations_dir / f"{checked_job_id(job_id, 'calibration')}.events.jsonl"


def write_calibration_report(path: Path, report: CalibrationReport) -> None:
    write_atomic(path, (report.model_dump_json(indent=2) + "\n").encode("utf-8"))


def read_calibration_report(path: Path) -> CalibrationReport:
    if not path.is_file():
        raise NotFoundError(f"Calibration report not found: {path.stem}")
    return CalibrationReport.model_validate_json(path.read_text(encoding="utf-8"))


def calibration_finished_payload(report: CalibrationReport) -> dict[str, Any]:
    return {
        "status": report.status.value,
        "error": report.error,
        "threshold": report.threshold,
        "calibration_id": str(report.calibration_id) if report.calibration_id else None,
        "metrics": report.metrics.model_dump(mode="json") if report.metrics else None,
    }


# --- resolution ----------------------------------------------------------------------------


def resolve_calibration(
    spec: CalibrationSpec,
    catalog: DatasetCatalog,
    repo: Repositories,
    settings: Settings,
) -> ResolvedBatch:
    """The category's calibration set as a VLM batch (references from the reference pool)."""
    batch_spec = BatchSpec(
        dataset=spec.dataset,
        categories=[spec.category],
        splits=[SampleSplit.TRAIN],
        labels=[SampleLabel.GOOD],
        strategy=BatchStrategy.VLM,
        checklist_skill=spec.checklist_skill,
        checklist_text=spec.checklist_text,
        checklist_generic=spec.checklist_generic,
        reference_policy=spec.reference_policy,
        sample_seed=spec.sample_seed,
        max_vlm_calls=spec.max_vlm_calls,
        concurrency=spec.concurrency,
    )
    try:
        samples = catalog.train_good(spec.dataset, spec.category, TrainRole.CALIBRATION)
    except NotFoundError as exc:
        raise ValidationError(str(exc)) from exc
    if not samples:
        raise ValidationError(
            f"Category {spec.category!r} of {spec.dataset!r} has no calibration set "
            "(it needs more than 40 train/good images)"
        )
    return resolve_batch(batch_spec, catalog, repo, settings, samples=samples)


def list_calibration_reports(calibrations_dir: Path) -> list[CalibrationReport]:
    """Every readable calibration job report, newest first."""
    reports: list[CalibrationReport] = []
    if not calibrations_dir.is_dir():
        return reports
    for path in calibrations_dir.glob("*.json"):
        try:
            checked_job_id(path.stem, "calibration")
            reports.append(read_calibration_report(path))
        except (ValidationError, OSError, ValueError) as exc:
            if not path.name.endswith(".spec.json"):
                logger.warning("Skipping unreadable calibration report %s: %s", path, exc)
    reports.sort(key=lambda r: (r.started_at, r.job_id), reverse=True)
    return reports


# --- runner --------------------------------------------------------------------------------


def _no_patchcore() -> Any:
    raise ValidationError("A calibration run never scores PatchCore")


class CalibrationRunner:
    """Scores the calibration set, then stores the method's threshold for the spec's scope."""

    def __init__(
        self,
        settings: Settings,
        catalog: DatasetCatalog,
        repo: Repositories,
        spec: CalibrationSpec,
        resolved: ResolvedBatch,
        identity: ModelIdentity,
        *,
        reasoner_factory: Callable[[], Reasoner],
        job_id: str | None = None,
        emit: EmitEvent | None = None,
        report_path: Path | None = None,
    ) -> None:
        self._settings = settings
        self._catalog = catalog
        self._repo = repo
        self._spec = spec
        self._resolved = resolved
        self._identity = identity
        self._reasoner_factory = reasoner_factory
        self.job_id = checked_job_id(job_id, "calibration") if job_id else new_job_id()
        self._emit_sink = emit
        self._report_path = (
            report_path
            if report_path is not None
            else calibration_report_path(settings, self.job_id)
        )
        self._started_at = datetime.now(UTC)
        self._last_seq = 0

    @property
    def report_path(self) -> Path:
        return self._report_path

    def _reasoner(self) -> Reasoner:
        reasoner = self._reasoner_factory()
        actual = reasoner_identity(reasoner)
        if actual is not None and actual != self._identity:
            raise ValidationError(
                f"The reasoner answers as {actual}, but the calibration scope is {self._identity}"
            )
        return reasoner

    async def _forward(self, event: BatchEvent) -> None:
        """Pass the batch's events on, except its FINISHED (sent once the row is stored)."""
        self._last_seq = event.seq
        if self._emit_sink is not None and event.type is not BatchEventType.FINISHED:
            await self._emit_sink(event)

    def _report(self, status: BatchStatus, **fields: Any) -> CalibrationReport:
        return CalibrationReport(
            job_id=self.job_id,
            spec=self._spec,
            status=status,
            started_at=self._started_at,
            finished_at=None if status is BatchStatus.RUNNING else datetime.now(UTC),
            **fields,
        )

    def _store(self, items: Sequence[BatchItemResult]) -> ScoreCalibration:
        return self._repo.add_calibration(
            vlm_calibration(
                items,
                self._resolved,
                self._identity,
                method=self._spec.method,
                reference_policy=self._spec.reference_policy,
            )
        )

    async def run(self) -> CalibrationReport:
        self._started_at = datetime.now(UTC)
        write_calibration_report(self._report_path, self._report(BatchStatus.RUNNING))
        runner = BatchRunner(
            self._settings,
            self._catalog,
            self._resolved,
            patchcore_factory=_no_patchcore,
            reasoner_factory=self._reasoner,
            batch_id=self.job_id,
            emit=self._forward,
            persist=False,
            observations=self._repo,
        )
        fields: dict[str, Any] = {}
        status = BatchStatus.COMPLETED
        try:
            batch = await runner.run()
            fields = {"items": list(batch.items), "metrics": batch.metrics}
            calibration = await asyncio.to_thread(self._store, batch.items)
            fields |= {
                "threshold": calibration.threshold,
                "calibration_id": calibration.calibration_id,
            }
        except asyncio.CancelledError:
            status = BatchStatus.CANCELLED
        except Exception as exc:
            logger.exception("Calibration %s failed", self.job_id)
            status = BatchStatus.FAILED
            fields["error"] = f"{type(exc).__name__}: {exc}"
        report = self._report(status, **fields)
        write_calibration_report(self._report_path, report)
        if self._emit_sink is not None:
            await self._emit_sink(
                BatchEvent(
                    batch_id=self.job_id,
                    seq=self._last_seq + 1,
                    type=BatchEventType.FINISHED,
                    payload=calibration_finished_payload(report),
                    ts=datetime.now(UTC),
                )
            )
        return report


def format_calibration_summary(report: CalibrationReport, report_path: Path | None = None) -> str:
    spec = report.spec
    m = report.metrics
    lines = [
        f"Calibration {report.job_id} [{report.status.value}] {spec.dataset}/{spec.category} "
        f"method={spec.method.value} reference={spec.reference_policy.value}",
    ]
    if m is not None:
        lines.append(
            f"  calibration set: {m.n_total} good images, {m.n_evaluated} evaluated, "
            f"{m.unparsed} unparsed, {m.n_error} errors; vlm_calls={m.vlm_calls} "
            f"cache_hits={m.cache_hits}"
        )
    if report.threshold is not None:
        lines.append(f"  threshold (anomaly_score > t is a defect): {report.threshold:.4f}")
        lines.append(f"  calibration_id: {report.calibration_id}")
    if report.error:
        lines.append(f"Error: {report.error}")
    if report_path is not None:
        lines.append(f"Report: {report_path}")
    return "\n".join(lines)


__all__ = [
    "CALIBRATORS",
    "CalibrationRunner",
    "calibration_events_path",
    "calibration_finished_payload",
    "calibration_report_path",
    "calibration_scores",
    "format_calibration_summary",
    "good_max",
    "list_calibration_reports",
    "read_calibration_report",
    "resolve_calibration",
    "vlm_calibration",
    "write_calibration_report",
]
