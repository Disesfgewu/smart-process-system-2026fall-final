"""Publish steps shared by distill and revise_skill: L2 review card and the publish call."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from uuid import UUID

import mcp.types as types
from mcp import ClientSession

from src.core.errors import NotFoundError, ValidationError
from src.db.models import PublishResult, Skill
from src.db.repos import Repositories
from src.schemas.common import ApprovalKind, RunEventType
from src.schemas.inspection import ApprovalRequest
from src.schemas.skill import SkillSpec
from src.services.inspection._mcp_client import ElicitationFn, _parse_elicitation_message
from src.services.inspection.harness.client import (
    Approve,
    EmitEvent,
    McpToolClient,
    make_elicitation_callback,
)
from src.services.skills import render_skill_md


@dataclass
class PublishApproval:
    """What the L2 review card shows for a publish: summary, draft and previous SKILL.md."""

    summary: str
    rule_md: str = ""
    previous_md: str | None = None


class SkillPublisher:
    """Renders a SKILL.md and publishes it through MCP behind the L2 approval card."""

    def __init__(self, client: McpToolClient, repo: Repositories) -> None:
        self._client = client
        self._repo = repo

    def existing_skill(self, name: str) -> Skill | None:
        try:
            return self._repo.get_skill(name)
        except NotFoundError:
            return None

    def elicitation(
        self,
        emit_event: EmitEvent,
        approve: Approve,
        approval: PublishApproval,
    ) -> ElicitationFn:
        """L2 elicitation callback whose ApprovalRequest carries the draft and previous md."""

        def _build_publish_request(
            approval_id: UUID,
            params: types.ElicitRequestParams,
        ) -> ApprovalRequest:
            report, skill_md = _parse_elicitation_message(params.message, approval.rule_md)
            return ApprovalRequest(
                approval_id=approval_id,
                kind=ApprovalKind.PUBLISH_SKILL,
                tool="distill_and_publish_skill",
                risk_level=report.risk_level,
                summary=approval.summary,
                report=report,
                rule_md=skill_md,
                previous_md=approval.previous_md,
            )

        return make_elicitation_callback(
            emit_event=emit_event, approve=approve, build_request=_build_publish_request
        )

    async def publish(
        self,
        mcp_session: ClientSession,
        *,
        spec: SkillSpec,
        body: str,
        defect_name: str,
        previous: Skill | None,
        session_id: UUID | None,
        approval: PublishApproval,
        emit_event: EmitEvent,
    ) -> PublishResult:
        """Render the SKILL.md, call distill_and_publish_skill (audit + L2), emit the result."""
        if spec.exemplar_id is None:
            raise ValidationError(f"Skill {spec.name!r} has no exemplar to publish with")
        rule_md = render_skill_md(spec, body)
        approval.rule_md = rule_md
        approval.previous_md = previous.body_md if previous is not None else None
        arguments: dict[str, Any] = {
            "defect_name": defect_name,
            "exemplar_id": str(spec.exemplar_id),
            "rule_md": rule_md,
            "requires": list(spec.requires),
        }
        if session_id is not None:
            arguments["session_id"] = str(session_id)
        raw_pub = await self._client.call_tool(
            mcp_session, "distill_and_publish_skill", arguments, emit_event=emit_event
        )
        publish_result = PublishResult.model_validate(raw_pub)
        if publish_result.published and publish_result.skill is not None:
            await emit_event(
                RunEventType.SKILL_PUBLISHED,
                publish_result.skill.model_dump(mode="json"),
            )
        return publish_result
