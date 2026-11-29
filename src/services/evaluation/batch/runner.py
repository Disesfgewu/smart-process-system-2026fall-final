"""BatchRunner: the local scorer over every sample first, then lazily the VLM re-check.

Ordering matters: every local (PatchCore / WinCLIP, torch) score is computed before the
reasoner (whose LLM router loads faiss) is created, which avoids the macOS faiss+torch OpenMP
crash. A local strategy with the calibrated decision first scores the category's calibration
set (train/good only) with the same scorer and stores its ``good_max`` threshold.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Protocol
from uuid import uuid4

from src.core.config import Settings
from src.db.models import ScoreCalibration
from src.schemas.batch import VLM_STRATEGIES, BatchEvent, BatchItemResult, BatchReport
from src.schemas.common import (
    BatchEventType,
    BatchItemStatus,
    BatchStatus,
    CalibrationMethod,
    VisualHitSource,
)
from src.schemas.dataset import SampleRecord
from src.schemas.inspection import VisualCheckResult
from src.services.datasets import DatasetCatalog
from src.services.evaluation.batch.jobs import EmitEvent, checked_batch_id, new_batch_id
from src.services.evaluation.batch.local import (
    LocalScoreCache,
    LocalScorerFactory,
    Located,
    local_scorer_factories,
    no_local_scorer,
)
from src.services.evaluation.batch.metrics import compute_batch_metrics
from src.services.evaluation.batch.reports import batch_report_path, write_report
from src.services.evaluation.batch.resolve import ResolvedBatch
from src.services.evaluation.batch.scoring import SCORING_STRATEGIES
from src.services.evaluation.batch.vlm import BUDGET_EXHAUSTED, VlmPhase
from src.services.evaluation.benchmarks.vlm_clients import vlm_anomaly_score
from src.services.llm.decision import (
    CALIBRATORS,
    CalibratedDecision,
    DecisionRule,
    RawDecision,
    local_calibration_scope,
)
from src.services.llm.observations import ObservationStore
from src.services.vision.base import VisionBackend

if TYPE_CHECKING:
    from src.services.llm.reasoner import Reasoner

logger = logging.getLogger(__name__)

PHASE_PATCHCORE = "patchcore"
PHASE_LOCAL_CALIBRATION = "calibration"
NOT_EVALUATED = "not evaluated (batch ended early)"


class CalibrationStore(Protocol):
    def add_calibration(self, calibration: ScoreCalibration) -> ScoreCalibration: ...


class BatchRunner:
    """Scores a resolved batch: the local scorer over every sample, then lazily the VLM.

    ``calibrations`` stores the ``good_max`` threshold a calibrated local strategy computes
    on the calibration set at run time (scope: the scorer id).
    """

    def __init__(
        self,
        settings: Settings,
        catalog: DatasetCatalog,
        resolved: ResolvedBatch,
        *,
        patchcore_factory: Callable[[], VisionBackend],
        reasoner_factory: Callable[[], Reasoner],
        winclip_factory: LocalScorerFactory | None = None,
        batch_id: str | None = None,
        emit: EmitEvent | None = None,
        report_path: Path | None = None,
        local_cache: LocalScoreCache | None = None,
        persist: bool = True,
        observations: ObservationStore | None = None,
        calibrations: CalibrationStore | None = None,
    ) -> None:
        self._settings = settings
        self._catalog = catalog
        self._resolved = resolved
        self._spec = resolved.spec
        self._strategy = SCORING_STRATEGIES[self._spec.strategy](settings)
        scorer_factory = (
            local_scorer_factories(patchcore_factory, winclip_factory)[self._strategy.local_scorer]
            if self._strategy.local_scorer is not None
            else no_local_scorer
        )
        self._local = (
            local_cache if local_cache is not None else LocalScoreCache(catalog, scorer_factory)
        )
        self._local_rule: DecisionRule = RawDecision(resolved.threshold)
        self._calibrations = calibrations
        self._persist = persist
        self._reasoner_factory = reasoner_factory
        self._observations = observations
        self.batch_id = checked_batch_id(batch_id) if batch_id else new_batch_id()
        self._emit_sink = emit
        self._report_path = (
            report_path if report_path is not None else batch_report_path(settings, self.batch_id)
        )
        self._seq = 0
        self._results: dict[str, BatchItemResult] = {}
        self._started_at = datetime.now(UTC)

    @property
    def report_path(self) -> Path:
        return self._report_path

    async def _emit(self, event_type: BatchEventType, payload: dict[str, object]) -> None:
        if self._emit_sink is None:
            return
        self._seq += 1
        await self._emit_sink(
            BatchEvent(
                batch_id=self.batch_id,
                seq=self._seq,
                type=event_type,
                payload=dict(payload),
                ts=datetime.now(UTC),
            )
        )

    async def progress(self, phase: str, done: int, total: int) -> None:
        await self._emit(BatchEventType.PROGRESS, {"phase": phase, "done": done, "total": total})

    async def _finish(
        self,
        record: SampleRecord,
        status: BatchItemStatus,
        *,
        predicted: bool | None = None,
        anomaly_score: float | None = None,
        located: Located | None = None,
        check: VisualCheckResult | None = None,
        vlm_called: bool = False,
        vlm_requests: int = 0,
        hit_by: VisualHitSource | None = None,
        latency_s: float = 0.0,
        error: str | None = None,
        cache_hit: bool = False,
    ) -> None:
        reference = self._resolved.vlm_references.get(record.sample_id) if vlm_called else None
        item = BatchItemResult(
            sample_id=record.sample_id,
            category=record.category,
            split=record.split,
            label=record.label,
            anomaly_kind=record.anomaly_kind,
            status=status,
            predicted_defect=predicted if status is BatchItemStatus.SCORED else None,
            anomaly_score=anomaly_score,
            patchcore_score=(
                located.score
                if located is not None and self._strategy.local_scorer == "patchcore"
                else None
            ),
            vlm=check,
            vlm_called=vlm_called,
            vlm_requests=vlm_requests,
            hit_by=hit_by,
            latency_s=round(latency_s, 6),
            error=error,
            reference_id=reference.sample_id if reference is not None else None,
            cache_hit=cache_hit,
        )
        self._results[record.sample_id] = item
        await self._emit(
            BatchEventType.ITEM,
            {
                "item": item.model_dump(mode="json"),
                "done": len(self._results),
                "total": len(self._resolved.samples),
            },
        )

    async def record_decision(
        self,
        record: SampleRecord,
        located: Located | None,
        check: VisualCheckResult | None,
        *,
        vlm_requests: int | None,
        latency_s: float,
        cache_hit: bool = False,
    ) -> None:
        """Decide and record one sample; ``vlm_requests`` is None when the VLM was not run."""
        matched = located.matched if located is not None else False
        decision = self._strategy.decide(matched, check, rule=self._resolved.decision)
        score = located.score if located is not None else vlm_anomaly_score(check)
        await self._finish(
            record,
            decision.status,
            predicted=decision.predicted_defect,
            anomaly_score=score,
            located=located,
            check=check,
            vlm_called=vlm_requests is not None,
            vlm_requests=vlm_requests or 0,
            hit_by=decision.hit_by,
            latency_s=latency_s,
            cache_hit=cache_hit,
        )

    # --- local phase ---------------------------------------------------------------------

    async def _calibrate_local(self) -> None:
        """Score the calibration set with the local scorer and keep its good_max threshold."""
        samples = self._resolved.calibration_samples
        scores: list[tuple[str, float]] = []
        for done, record in enumerate(samples, start=1):
            observed = await self._local.observe(record, self._resolved.references[record.category])
            if observed.score is not None:
                scores.append((record.sample_id, observed.score))
            await self.progress(PHASE_LOCAL_CALIBRATION, done, len(samples))
        method = CalibrationMethod.GOOD_MAX
        calibration = ScoreCalibration(
            calibration_id=uuid4(),
            scope=local_calibration_scope(self._local.scorer.scorer_id),
            method=method,
            threshold=CALIBRATORS[method]([score for _sid, score in scores]),
            dataset=self._spec.dataset,
            category=samples[0].category,
            sample_ids=[sid for sid, _score in scores],
            created_at=datetime.now(UTC),
        )
        if self._calibrations is not None:
            calibration = await asyncio.to_thread(self._calibrations.add_calibration, calibration)
        self._local_rule = CalibratedDecision(calibration)

    async def _locate(self, record: SampleRecord) -> Located | None:
        """Score one sample locally; a failure is recorded as an error (None returned)."""
        observed = await self._local.observe(record, self._resolved.references[record.category])
        if observed.score is None:
            await self._finish(
                record,
                BatchItemStatus.ERROR,
                latency_s=observed.elapsed,
                error=observed.error or "local scorer failed",
            )
            return None
        matched = self._local_rule.score_defect(observed.score)
        obs = Located(score=observed.score, matched=matched, elapsed=observed.elapsed)
        if not self._strategy.needs_vlm(obs.matched):
            await self.record_decision(record, obs, None, vlm_requests=None, latency_s=obs.elapsed)
        return obs

    async def _local_phase(self) -> dict[str, Located]:
        if self._resolved.calibration_samples:
            await self._calibrate_local()
        located: dict[str, Located] = {}
        samples = self._resolved.samples
        for done, record in enumerate(samples, start=1):
            obs = await self._locate(record)
            if obs is not None:
                located[record.sample_id] = obs
            await self.progress(PHASE_PATCHCORE, done, len(samples))
        return located

    # --- VLM phase (VlmItemSink) ---------------------------------------------------------

    async def record_vlm_error(
        self,
        record: SampleRecord,
        located: Located | None,
        *,
        vlm_requests: int,
        latency_s: float,
        error: str,
    ) -> None:
        await self._finish(
            record,
            BatchItemStatus.ERROR,
            located=located,
            anomaly_score=located.score if located is not None else None,
            vlm_called=True,
            vlm_requests=vlm_requests,
            latency_s=latency_s,
            error=error,
        )

    async def record_unscored(self, record: SampleRecord, located: Located | None) -> None:
        await self._finish(
            record,
            BatchItemStatus.UNSCORED,
            located=located,
            anomaly_score=located.score if located is not None else None,
            error=BUDGET_EXHAUSTED,
        )

    def result(self, sample_id: str) -> BatchItemResult:
        return self._results[sample_id]

    async def _vlm_phase(self, located: Mapping[str, Located]) -> None:
        pending = [r for r in self._resolved.samples if r.sample_id not in self._results]
        if not pending:
            return
        phase = VlmPhase(
            self._catalog,
            self._resolved,
            self,
            reasoner_factory=self._reasoner_factory,
            observations=self._observations,
        )
        await phase.run(pending, located)

    # --- report --------------------------------------------------------------------------

    @property
    def _final_rule(self) -> DecisionRule:
        """The rule of the final call: the VLM's when the strategy calls it, else the local."""
        if self._spec.strategy in VLM_STRATEGIES:
            return self._resolved.decision
        return self._local_rule

    def _items(self) -> list[BatchItemResult]:
        """Every sample's result; one the batch never reached is unscored."""
        return [
            self._results.get(r.sample_id)
            or BatchItemResult(
                sample_id=r.sample_id,
                category=r.category,
                split=r.split,
                label=r.label,
                anomaly_kind=r.anomaly_kind,
                status=BatchItemStatus.UNSCORED,
                error=NOT_EVALUATED,
            )
            for r in self._resolved.samples
        ]

    def _report(self, status: BatchStatus, error: str | None = None) -> BatchReport:
        items = self._items()
        running = status is BatchStatus.RUNNING
        return BatchReport(
            batch_id=self.batch_id,
            spec=self._spec,
            status=status,
            started_at=self._started_at,
            finished_at=None if running else datetime.now(UTC),
            patchcore_threshold=(
                self._local_rule.threshold
                if self._strategy.local_scorer == "patchcore"
                else None
            ),
            vlm_min_confidence=(
                self._settings.vlm_min_confidence
                if self._spec.strategy in VLM_STRATEGIES
                else None
            ),
            decision_threshold=self._final_rule.threshold,
            calibration_id=self._final_rule.calibration_id,
            references=[
                r.sample_id for refs in self._resolved.references.values() for r in refs
            ],
            items=[] if running else items,
            metrics=None if running else compute_batch_metrics(items),
            error=error,
        )

    async def _emit_started(self) -> None:
        await self._emit(
            BatchEventType.STARTED,
            {
                "strategy": self._spec.strategy.value,
                "total": len(self._resolved.samples),
                "samples": [
                    r.model_dump(
                        mode="json",
                        include={"sample_id", "category", "split", "label", "anomaly_kind"},
                    )
                    for r in self._resolved.samples
                ],
            },
        )

    async def run(self) -> BatchReport:
        """Run every phase and write the report; cancellation yields a CANCELLED report.

        With ``persist=False`` (prompt-training candidates) nothing is written to disk and a
        cancellation propagates to the caller after the CANCELLED report is built.
        """
        self._started_at = datetime.now(UTC)
        if self._persist:
            write_report(self._report_path, self._report(BatchStatus.RUNNING))
        await self._emit_started()
        status = BatchStatus.COMPLETED
        error: str | None = None
        try:
            located = await self._local_phase() if self._strategy.local_scorer is not None else {}
            await self._vlm_phase(located)
        except asyncio.CancelledError:
            if not self._persist:
                raise
            status = BatchStatus.CANCELLED
        except Exception as exc:
            if not self._persist:
                raise
            logger.exception("Batch %s failed", self.batch_id)
            status, error = BatchStatus.FAILED, f"{type(exc).__name__}: {exc}"
        report = self._report(status, error)
        if self._persist:
            write_report(self._report_path, report)
        await self._emit(
            BatchEventType.FINISHED,
            {
                "status": status.value,
                "error": error,
                "metrics": report.metrics.model_dump(mode="json") if report.metrics else None,
            },
        )
        return report


__all__ = [
    "NOT_EVALUATED",
    "PHASE_LOCAL_CALIBRATION",
    "PHASE_PATCHCORE",
    "BatchRunner",
    "CalibrationStore",
]
