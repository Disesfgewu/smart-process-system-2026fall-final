"""Prompt training routes: start, history, report, SSE progress, cancel, and promote."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse

from src.api.deps import RepoDep, RunManagerDep, SettingsDep
from src.api.routes.batches import BatchManagerDep
from src.api.routes.datasets import CatalogDep
from src.core.config import Settings
from src.core.errors import NotFoundError, ValidationError
from src.db.repos import Repositories
from src.schemas.batch import BatchMetrics
from src.schemas.common import BatchStatus, SampleSplit
from src.schemas.training import TrainingReport, TrainingSpec, TrainingSummary
from src.services.datasets import DatasetCatalog
from src.services.evaluation.batch_jobs import JobConflictError
from src.services.evaluation.prompt_training import (
    checked_training_id,
    resolve_training_calibration,
    resolve_training_split,
)

router = APIRouter()

KIND = "training"


def _training_id(training_id: str) -> str:
    try:
        return checked_training_id(training_id)
    except ValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _validate_spec(
    spec: TrainingSpec, catalog: DatasetCatalog, repo: Repositories, settings: Settings
) -> None:
    """Resolve the dev subset (samples, references, skill exemplar); holdout is only counted."""
    resolve_training_split(spec, SampleSplit.DEV, catalog, repo, settings)
    resolve_training_calibration(spec, catalog, repo, settings)
    holdout = [
        r
        for r in catalog.records(spec.dataset)
        if r.category == spec.category and r.split is SampleSplit.HOLDOUT
    ]
    if not holdout:
        raise ValidationError(f"Category {spec.category!r} has no holdout samples")


@router.post("/api/prompt-trainings")
async def create_training(
    spec: TrainingSpec,
    catalog: CatalogDep,
    repo: RepoDep,
    settings: SettingsDep,
    manager: BatchManagerDep,
) -> dict[str, str]:
    """Validate here (no torch, no LLM), then spawn `train-prompt` as a subprocess."""
    if manager.active_job_id is not None:
        raise HTTPException(
            status_code=409,
            detail=f"{manager.active_kind} job {manager.active_job_id} is still running",
        )
    await asyncio.to_thread(_validate_spec, spec, catalog, repo, settings)
    try:
        training_id = await manager.start(spec)
    except JobConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"training_id": training_id}


@router.get("/api/prompt-trainings", response_model=list[TrainingSummary])
async def list_trainings(manager: BatchManagerDep) -> list[TrainingSummary]:
    return await asyncio.to_thread(manager.list_reports, KIND)


@router.get("/api/prompt-trainings/{training_id}", response_model=TrainingReport)
async def get_training(training_id: str, manager: BatchManagerDep) -> TrainingReport:
    return await asyncio.to_thread(manager.get_report, _training_id(training_id), KIND)


@router.get("/api/prompt-trainings/{training_id}/events")
async def stream_training_events(
    training_id: str, manager: BatchManagerDep
) -> StreamingResponse:
    checked = _training_id(training_id)
    await asyncio.to_thread(manager.get_report, checked, KIND)  # 404 before the stream starts

    async def _sse() -> AsyncIterator[str]:
        async for event in manager.stream_events(checked, KIND):
            yield f"data: {event.model_dump_json()}\n\n"

    return StreamingResponse(
        _sse(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/api/prompt-trainings/{training_id}/cancel")
async def cancel_training(training_id: str, manager: BatchManagerDep) -> dict[str, str]:
    checked = _training_id(training_id)
    await manager.cancel(checked, KIND)
    return {"training_id": checked, "status": "cancelling"}


def _score(metrics: BatchMetrics | None) -> str:
    value = metrics.balanced_accuracy if metrics is not None else None
    return f"{value:.3f}" if value is not None else "N/A"


def promotion_note(report: TrainingReport) -> str:
    """Scores shown on the L2 review card next to the new/old SKILL.md diff."""
    assert report.initial is not None and report.best is not None
    return (
        f"Prompt 訓練 {report.training_id}：dev 平衡準確率 "
        f"{_score(report.initial.metrics)} → {_score(report.best.metrics)}；"
        f"holdout {_score(report.holdout_initial)} → {_score(report.holdout_best)}"
    )


@router.post("/api/prompt-trainings/{training_id}/promote")
async def promote_training(
    training_id: str,
    manager: BatchManagerDep,
    runs: RunManagerDep,
    repo: RepoDep,
) -> dict[str, str]:
    """Start a run publishing the best checklist as the skill's next version (L2 approval)."""
    report: TrainingReport = await asyncio.to_thread(
        manager.get_report, _training_id(training_id), KIND
    )
    if report.status is not BatchStatus.COMPLETED:
        raise HTTPException(
            status_code=409,
            detail=f"Training {report.training_id} is {report.status.value}, not completed",
        )
    if not report.improved or report.best is None:
        raise HTTPException(
            status_code=409,
            detail="The best checklist is the initial one; there is nothing to promote",
        )
    try:
        await asyncio.to_thread(repo.get_skill, report.spec.skill)
    except NotFoundError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    run_id = runs.start_revise(
        skill_name=report.spec.skill,
        description=report.best.checklist,
        note=promotion_note(report),
    )
    return {"run_id": str(run_id), "skill": report.spec.skill}


__all__ = ["promotion_note", "router"]
