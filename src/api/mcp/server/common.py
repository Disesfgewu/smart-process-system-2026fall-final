"""Shared dependencies and helpers of the EvoSkill MCP tool modules."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol
from uuid import UUID

from mcp.server.elicitation import (
    AcceptedElicitation,
    CancelledElicitation,
    DeclinedElicitation,
)
from mcp.server.fastmcp import Context
from pydantic import BaseModel, Field

from src.api.mcp.audit import current_audit
from src.core.config import Settings
from src.core.errors import SafetyError, ValidationError
from src.db.repos import Repositories
from src.schemas.common import RiskLevel
from src.schemas.inspection import ReferenceMatch
from src.services.embedding.base import Embedder
from src.services.safety import requires_approval, risk_of
from src.services.vision.registry import VisionRegistry

# Every tool module logs under the server's logger name, as the single-module server did.
logger = logging.getLogger("src.api.mcp.server")


class ReferenceFinder(Protocol):
    """Finds the good reference image a session's VLM re-check is shown (None: none)."""

    def find(self, process_type: str, query_path: Path) -> ReferenceMatch | None: ...


@dataclass(frozen=True)
class ToolDeps:
    """Dependencies injected into every tool module by ``build_server``."""

    settings: Settings
    repo: Repositories
    embedder: Embedder
    vision: VisionRegistry
    references: ReferenceFinder
    storage_root: Path
    publish_lock: asyncio.Lock
    audited: Callable[[Callable[..., Any]], Callable[..., Any]]


class _ApprovalDecision(BaseModel):
    """Pydantic schema required by FastMCP Context.elicit for L2 action approval."""

    approved: bool = Field(
        description="Set true to approve this L2 action, or false to reject.",
    )


def _parse_uuid(raw: str, field_name: str) -> UUID:
    try:
        return UUID(str(raw))
    except (ValueError, TypeError) as exc:
        raise ValidationError(f"Invalid {field_name}: {raw!r}") from exc


def _assert_auto_executable(tool_name: str) -> None:
    level = risk_of(tool_name)
    if level == RiskLevel.L3 or requires_approval(level):
        raise SafetyError(
            f"Tool {tool_name!r} at risk level {level.value} cannot auto-execute without approval"
        )


def _mark_approved(approved: bool) -> None:
    """Record the approval outcome on the current tool call's audit row, if audited."""
    audit_state = current_audit()
    if audit_state is not None:
        audit_state.approved = approved


async def _elicit_approval(
    ctx: Context | None,
    message: str,
    *,
    label: str,
) -> tuple[bool, str | None]:
    if ctx is None:
        logger.warning("Elicitation context missing for %s; failing closed", label)
        return False, "Elicitation unavailable"

    try:
        result = await ctx.elicit(message=message, schema=_ApprovalDecision)
    except Exception as exc:
        logger.warning("Elicitation failed for %s: %s", label, exc)
        return False, f"Approval elicitation failed: {exc}"

    if isinstance(result, AcceptedElicitation):
        if result.data.approved:
            return True, None
        return False, "Approval rejected by client"
    if isinstance(result, DeclinedElicitation):
        return False, "Approval declined by client"
    if isinstance(result, CancelledElicitation):
        return False, "Approval cancelled by client"
    return False, f"Unexpected elicitation action: {getattr(result, 'action', None)!r}"
