"""MCP tool ``open_maintenance_ticket``: audited, L2-approved maintenance ticket."""

from __future__ import annotations

from typing import Any
from uuid import uuid4

from mcp.server.fastmcp import Context, FastMCP

from src.api.mcp.audit import current_audit
from src.api.mcp.server.common import ToolDeps, _elicit_approval, _parse_uuid, logger
from src.core.errors import ValidationError
from src.db.models.session import InspectionSession
from src.schemas.common import RiskLevel
from src.schemas.skill import TicketResult
from src.services.safety import requires_approval, risk_of
from src.services.skills.audit import audit


def _format_ticket_approval_message(
    session: InspectionSession,
    summary: str,
) -> str:
    return (
        f"Approval required to open maintenance ticket for session "
        f"{session.asset_code} ({session.session_id}).\n"
        f"Summary: {summary}"
    )


def register(server: FastMCP, deps: ToolDeps) -> None:
    """Register ``open_maintenance_ticket`` on the server."""
    repo = deps.repo

    @server.tool()
    @deps.audited
    async def open_maintenance_ticket(
        session_id: str,
        summary: str,
        ctx: Context | None = None,
    ) -> dict[str, Any]:
        """Audit summary, elicit L2 approval via MCP, and record a maintenance ticket."""
        audit_state = current_audit()
        sid = _parse_uuid(session_id, "session_id")
        session = repo.get_session(sid)

        clean_summary = summary.strip()
        if not clean_summary:
            raise ValidationError("Maintenance ticket summary must not be empty")

        findings = audit(summary)
        if findings:
            finding_rules = ", ".join(sorted({finding.rule for finding in findings}))
            reason = f"Rejected by safety audit ({RiskLevel.L3.value}): {finding_rules}"
            logger.warning(
                "Maintenance ticket for session %s rejected: %s",
                session.session_id,
                reason,
            )
            if audit_state is not None:
                audit_state.risk_level = RiskLevel.L3
                audit_state.approved = False
            return TicketResult(
                opened=False,
                ticket_id=None,
                reason=reason,
            ).model_dump(mode="json")

        effective_risk = risk_of("open_maintenance_ticket")
        if audit_state is not None:
            audit_state.risk_level = effective_risk

        if effective_risk == RiskLevel.L3:
            reason = f"Rejected by safety policy ({effective_risk.value})"
            if audit_state is not None:
                audit_state.approved = False
            return TicketResult(
                opened=False,
                ticket_id=None,
                reason=reason,
            ).model_dump(mode="json")

        if requires_approval(effective_risk):
            message = _format_ticket_approval_message(session, clean_summary)
            approved, decline_reason = await _elicit_approval(
                ctx,
                message,
                label=f"maintenance ticket ({session.session_id})",
            )
            if not approved:
                if audit_state is not None:
                    audit_state.approved = False
                return TicketResult(
                    opened=False,
                    ticket_id=None,
                    reason=decline_reason,
                ).model_dump(mode="json")

        ticket_id = uuid4()
        result_payload = TicketResult(
            opened=True,
            ticket_id=ticket_id,
            reason=None,
        ).model_dump(mode="json")
        if audit_state is not None:
            audit_state.approved = True
            audit_state.flush_before_commit({**result_payload, "summary": clean_summary})

        logger.info(
            "Opened maintenance ticket %s for session %s (%s)",
            ticket_id,
            session.session_id,
            session.asset_code,
        )
        return result_payload
