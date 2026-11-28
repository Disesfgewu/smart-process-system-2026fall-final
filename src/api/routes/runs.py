"""Inspection run start and SSE event streaming routes."""

from __future__ import annotations

from collections.abc import AsyncIterator
from uuid import UUID

from fastapi import APIRouter
from fastapi.responses import StreamingResponse

from src.api.deps import RepoDep, RunManagerDep
from src.core.errors import ValidationError
from src.schemas.api import RunRequest

router = APIRouter()


@router.post("/api/runs")
async def create_run(
    req: RunRequest,
    repo: RepoDep,
    manager: RunManagerDep,
) -> dict[str, str]:
    question = req.question.strip()
    if not question:
        raise ValidationError("question must not be empty")
    repo.get_session(req.session_id)
    run_id = manager.start_inspect(req.session_id, question)
    return {"run_id": str(run_id)}


@router.get("/api/runs/{run_id}/events")
async def stream_run_events(
    run_id: UUID,
    manager: RunManagerDep,
) -> StreamingResponse:
    manager.get_run(run_id)

    async def _sse_generator() -> AsyncIterator[str]:
        async for event in manager.stream_events(run_id):
            yield f"data: {event.model_dump_json()}\n\n"

    return StreamingResponse(
        _sse_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )
