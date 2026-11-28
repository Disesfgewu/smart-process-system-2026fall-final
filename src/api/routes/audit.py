"""Audit log listing route."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Query

from src.api.deps import RepoDep
from src.core.errors import ValidationError
from src.db.models.audit import AuditLog

router = APIRouter()


def _parse_optional_uuid(raw: str | None, field_name: str) -> UUID | None:
    if raw is None or raw.strip() == "":
        return None
    try:
        return UUID(raw.strip())
    except ValueError as exc:
        raise ValidationError(f"Invalid {field_name}: {raw!r}") from exc


@router.get("/api/audit-logs", response_model=list[AuditLog])
def list_audit_logs(
    repo: RepoDep,
    session_id: str | None = Query(default=None),
    limit: int = Query(default=100, ge=0, le=500),
) -> list[AuditLog]:
    parsed_sid = _parse_optional_uuid(session_id, "session_id")
    return repo.list_audit_logs(session_id=parsed_sid, limit=limit)
