"""AuditLog entity (`action_audit_logs` table)."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from src.schemas.common import RiskLevel, _FrozenModel


class AuditLog(_FrozenModel):
    audit_id: UUID
    session_id: UUID | None = None
    skill_id: UUID | None = None
    router_backend: str
    risk_level: RiskLevel
    approved: bool | None = None
    tool_trace: dict[str, Any]
    created_at: datetime
