"""L2 maintenance ticket route."""

from __future__ import annotations

from fastapi import APIRouter

from src.api.deps import RepoDep, RunManagerDep
from src.core.errors import ValidationError
from src.schemas.api import TicketRequest

router = APIRouter()


@router.post("/api/tickets")
async def create_ticket(
    req: TicketRequest,
    repo: RepoDep,
    manager: RunManagerDep,
) -> dict[str, str]:
    summary = req.summary.strip()
    if not summary:
        raise ValidationError("summary must not be empty")
    repo.get_session(req.session_id)
    run_id = manager.start_ticket(req.session_id, summary)
    return {"run_id": str(run_id)}
