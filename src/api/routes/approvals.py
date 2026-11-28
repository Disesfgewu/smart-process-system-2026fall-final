"""Pending L2 approval decision route."""

from __future__ import annotations

from fastapi import APIRouter, Response

from src.api.deps import RunManagerDep
from src.schemas.api import ApprovalDecisionBody

router = APIRouter()


@router.post("/api/approvals/{approval_id}", status_code=204)
async def submit_approval(
    approval_id: str,
    req: ApprovalDecisionBody,
    manager: RunManagerDep,
) -> Response:
    manager.resolve_approval(approval_id, req.approved)
    return Response(status_code=204)
