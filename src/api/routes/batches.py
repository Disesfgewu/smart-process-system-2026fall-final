"""Batch test routes: start, history, report, SSE progress, and cancel."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse

from src.api.deps import RepoDep, SettingsDep
from src.api.routes.datasets import CatalogDep
from src.core.errors import ValidationError
from src.schemas.batch import BatchReport, BatchSpec, BatchSummary
from src.services.evaluation.batch import checked_batch_id, resolve_batch
from src.services.evaluation.batch_jobs import JobConflictError, JobManager

router = APIRouter()


def get_batch_manager(request: Request) -> JobManager:
    return request.app.state.batch_manager


# The one JobManager (batch + training jobs share its single slot).
BatchManagerDep = Annotated[JobManager, Depends(get_batch_manager)]


def _batch_id(batch_id: str) -> str:
    try:
        return checked_batch_id(batch_id)
    except ValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/batches")
async def create_batch(
    spec: BatchSpec,
    catalog: CatalogDep,
    repo: RepoDep,
    settings: SettingsDep,
    manager: BatchManagerDep,
) -> dict[str, str]:
    """Validate the spec (samples, skill, audited checklist) here, then spawn the batch."""
    if manager.active_job_id is not None:
        raise HTTPException(
            status_code=409,
            detail=f"{manager.active_kind} job {manager.active_job_id} is still running",
        )
    await asyncio.to_thread(resolve_batch, spec, catalog, repo, settings)
    try:
        batch_id = await manager.start(spec)
    except JobConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"batch_id": batch_id}


@router.get("/api/batches", response_model=list[BatchSummary])
async def list_batches(manager: BatchManagerDep) -> list[BatchSummary]:
    return await asyncio.to_thread(manager.list_reports)


@router.get("/api/batches/{batch_id}", response_model=BatchReport)
async def get_batch(batch_id: str, manager: BatchManagerDep) -> BatchReport:
    return await asyncio.to_thread(manager.get_report, _batch_id(batch_id))


@router.get("/api/batches/{batch_id}/events")
async def stream_batch_events(batch_id: str, manager: BatchManagerDep) -> StreamingResponse:
    checked = _batch_id(batch_id)
    await asyncio.to_thread(manager.get_report, checked)  # 404 before the stream starts

    async def _sse() -> AsyncIterator[str]:
        async for event in manager.stream_events(checked):
            yield f"data: {event.model_dump_json()}\n\n"

    return StreamingResponse(
        _sse(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/api/batches/{batch_id}/cancel")
async def cancel_batch(batch_id: str, manager: BatchManagerDep) -> dict[str, str]:
    checked = _batch_id(batch_id)
    await manager.cancel(checked)
    return {"batch_id": checked, "status": "cancelling"}


__all__ = ["get_batch_manager", "router"]
