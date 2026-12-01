"""MCP tool ``open_maintenance_ticket``: audited, L2-approved maintenance ticket."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

from mcp.server.fastmcp import Context, FastMCP

from src.api.mcp.audit import current_audit
from src.api.mcp.server.common import ToolDeps, _elicit_approval, _parse_uuid, logger
from src.core.errors import ValidationError
from src.db.models import MaintenanceTicket
from src.db.repos import Repositories
from src.schemas.common import RiskLevel
from src.schemas.skill import TicketResult
from src.services.machines import require_machine
from src.services.safety import requires_approval, risk_of
from src.services.skills.audit import audit


@dataclass(frozen=True)
class _TicketTarget:
    """What a ticket is for: exactly one of an inspection session or an AI4I machine."""

    label: str
    session_id: UUID | None = None
    machine_id: str | None = None


def _resolve_target(
    repo: Repositories, session_id: str | None, machine_id: str | None
) -> _TicketTarget:
    has_session = bool(session_id and session_id.strip())
    has_machine = bool(machine_id and machine_id.strip())
    if has_session == has_machine:
        raise ValidationError(
            "Pass exactly one of session_id or machine_id",
            field="session_id" if has_session else "machine_id",
        )
    if has_session:
        session = repo.get_session(_parse_uuid(session_id or "", "session_id"))
        return _TicketTarget(
            label=f"session {session.asset_code} ({session.session_id})",
            session_id=session.session_id,
        )
    machine = require_machine(repo, machine_id or "")
    return _TicketTarget(label=f"machine {machine}", machine_id=machine)


def _rejected(reason: str | None) -> dict[str, Any]:
    return TicketResult(opened=False, ticket_id=None, reason=reason).model_dump(mode="json")


def register(server: FastMCP, deps: ToolDeps) -> None:
    """Register ``open_maintenance_ticket`` on the server."""
    repo = deps.repo

    @server.tool()
    @deps.audited
    async def open_maintenance_ticket(
        summary: str,
        session_id: str | None = None,
        machine_id: str | None = None,
        ctx: Context | None = None,
    ) -> dict[str, Any]:
        """Open a maintenance ticket after human (L2) approval; the ticket is stored and audited.

        Args:
            summary: what is wrong and what maintenance is requested (plain text, not empty).
            session_id: UUID of an inspection session, or null.
            machine_id: AI4I machine id "M01".."M10", or null.
        Pass exactly one of session_id or machine_id. Returns opened, ticket_id and, when
        not opened (approval declined, or summary rejected by the safety audit), reason.
        """
        audit_state = current_audit()
        target = _resolve_target(repo, session_id, machine_id)

        clean_summary = summary.strip()
        if not clean_summary:
            raise ValidationError("Maintenance ticket summary must not be empty", field="summary")

        findings = audit(summary)
        if findings:
            finding_rules = ", ".join(sorted({finding.rule for finding in findings}))
            reason = f"Rejected by safety audit ({RiskLevel.L3.value}): {finding_rules}"
            logger.warning("Maintenance ticket for %s rejected: %s", target.label, reason)
            if audit_state is not None:
                audit_state.risk_level = RiskLevel.L3
                audit_state.approved = False
            return _rejected(reason)

        effective_risk = risk_of("open_maintenance_ticket")
        if audit_state is not None:
            audit_state.risk_level = effective_risk

        if effective_risk == RiskLevel.L3:
            if audit_state is not None:
                audit_state.approved = False
            return _rejected(f"Rejected by safety policy ({effective_risk.value})")

        if requires_approval(effective_risk):
            message = (
                f"Approval required to open maintenance ticket for {target.label}.\n"
                f"Summary: {clean_summary}"
            )
            approved, decline_reason = await _elicit_approval(
                ctx, message, label=f"maintenance ticket ({target.label})"
            )
            if not approved:
                if audit_state is not None:
                    audit_state.approved = False
                return _rejected(decline_reason)

        ticket_id = uuid4()
        result_payload = TicketResult(
            opened=True,
            ticket_id=ticket_id,
            reason=None,
        ).model_dump(mode="json")
        if audit_state is not None:
            audit_state.approved = True
            audit_state.flush_before_commit(
                {**result_payload, "summary": clean_summary, "machine_id": target.machine_id}
            )
        repo.add_ticket(
            MaintenanceTicket(
                ticket_id=ticket_id,
                machine_id=target.machine_id,
                session_id=target.session_id,
                summary=clean_summary,
                created_at=datetime.now(UTC),
            )
        )
        logger.info("Opened maintenance ticket %s for %s", ticket_id, target.label)
        return result_payload
