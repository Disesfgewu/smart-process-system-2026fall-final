"""FastAPI HTTP request body DTOs."""

from __future__ import annotations

from uuid import UUID

from pydantic import Field

from src.schemas.common import BBox, _FrozenModel


class RunRequest(_FrozenModel):
    """Request body for starting an inspection run."""

    session_id: UUID
    question: str = Field(min_length=1)


class DistillRequest(_FrozenModel):
    """Request body for starting a skill distillation run."""

    session_id: UUID
    defect_name: str = Field(min_length=1)
    description: str = Field(min_length=1)
    bbox: BBox
    requires: list[str] = Field(default_factory=list)


class TicketRequest(_FrozenModel):
    """Request body for opening an L2 maintenance ticket."""

    session_id: UUID
    summary: str = Field(min_length=1)


class ApprovalDecisionBody(_FrozenModel):
    """Request body for approving or rejecting a pending L2 approval request."""

    approved: bool
