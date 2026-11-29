"""Score calibration routes: start a calibration job, list calibrations, job report and SSE."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import StreamingResponse

from src.api.deps import RepoDep, SettingsDep
from src.api.routes.batches import BatchManagerDep, ensure_idle
from src.api.routes.datasets import CatalogDep
from src.api.routes.llm import job_identity
from src.core.errors import ValidationError
from src.db.models import ScoreCalibration
from src.schemas.calibration import CalibrationReport, CalibrationSpec
from src.services.evaluation.batch import checked_job_id
from src.services.evaluation.batch_jobs import JobConflictError
from src.services.evaluation.calibration import resolve_calibration

router = APIRouter()

KIND = "calibration"


def _job_id(job_id: str) -> str:
    try:
        return checked_job_id(job_id, KIND)
    except ValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/calibrations")
async def create_calibration(
    spec: CalibrationSpec,
    request: Request,
    catalog: CatalogDep,
    repo: RepoDep,
    settings: SettingsDep,
    manager: BatchManagerDep,
) -> dict[str, str]:
    """Validate here (calibration set, checklist, references), then spawn `calibrate`."""
    ensure_idle(manager)
    await asyncio.to_thread(job_identity, request, settings)
    await asyncio.to_thread(resolve_calibration, spec, catalog, repo, settings)
    try:
        job_id = await manager.start(spec)
    except JobConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"job_id": job_id}


@router.get("/api/calibrations", response_model=list[ScoreCalibration])
async def list_calibrations(
    repo: RepoDep, limit: int = Query(default=100, ge=1, le=1000)
) -> list[ScoreCalibration]:
    """Stored calibrations, newest first (the newest of each scope is the one in force)."""
    return await asyncio.to_thread(repo.list_calibrations, limit)


@router.get("/api/calibrations/jobs/{job_id}", response_model=CalibrationReport)
async def get_calibration_job(job_id: str, manager: BatchManagerDep) -> CalibrationReport:
    return await asyncio.to_thread(manager.get_report, _job_id(job_id), KIND)


@router.get("/api/calibrations/jobs/{job_id}/events")
async def stream_calibration_events(job_id: str, manager: BatchManagerDep) -> StreamingResponse:
    checked = _job_id(job_id)
    await asyncio.to_thread(manager.get_report, checked, KIND)  # 404 before the stream starts

    async def _sse() -> AsyncIterator[str]:
        async for event in manager.stream_events(checked, KIND):
            yield f"data: {event.model_dump_json()}\n\n"

    return StreamingResponse(
        _sse(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


__all__ = ["router"]
