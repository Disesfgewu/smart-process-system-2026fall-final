"""Harness: sole MCP client orchestrating Skill DAG inspection and distillation runs."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from uuid import UUID, uuid4

import mcp.types as types
from pydantic import ValidationError as PydanticValidationError

from src.core.config import Settings, storage_path, storage_uri
from src.core.errors import ValidationError
from src.db.models import AuditLog, Exemplar, InspectionAnswer, PublishResult, SensorRagResult
from src.db.repos import Repositories
from src.schemas.common import ApprovalKind, BBox, RiskLevel, RunEventType, SessionStatus, Verdict
from src.schemas.inspection import ApprovalRequest, VisualCheckRequest
from src.schemas.skill import SkillSpec, TicketResult
from src.services.embedding.base import Embedder
from src.services.inspection._mcp_client import Connect, Emit, _make_emitter
from src.services.inspection.harness.client import (
    Approve,
    EmitEvent,
    McpToolClient,
    make_elicitation_callback,
)
from src.services.inspection.harness.events import skills_selected_payload
from src.services.inspection.harness.nodes import DEFAULT_TOP_K, SkillNodeRunner, select_skill_dag
from src.services.inspection.harness.publish import PublishApproval, SkillPublisher
from src.services.inspection.harness.recheck import VisualRecheck
from src.services.inspection.harness.verdict import InspectionTally
from src.services.llm.decision import DecisionRule
from src.services.llm.reasoner import Reasoner, pin_reasoner
from src.services.safety import risk_of
from src.services.skills import draft_skill, next_version, parse_skill_md, slugify
from src.services.vision.base import crop


@asynccontextmanager
async def _reporting_errors(emit_event: EmitEvent) -> AsyncIterator[None]:
    """Emit an ERROR event for any failure (cancellation included) of a run, then re-raise."""
    try:
        yield
    except (Exception, asyncio.CancelledError) as exc:
        await emit_event(
            RunEventType.ERROR,
            {"error_type": type(exc).__name__, "message": str(exc) or type(exc).__name__},
        )
        raise


class Harness:
    """Sole MCP client coordinating Skill DAG inspection and distillation flows.

    Each inspect / distill / revise run pins one reasoner instance (``pin_reasoner``) when it
    starts and uses it throughout; a provider switch only affects runs started later.
    """

    def __init__(
        self,
        settings: Settings,
        repo: Repositories,
        reasoner: Reasoner,
        embedder: Embedder,
        connect: Connect | None = None,
        client_name_prefix: str = "evoskill-harness",
    ) -> None:
        self._settings = settings
        self._repo = repo
        self._reasoner = reasoner
        self._embedder = embedder
        self._client = McpToolClient(settings, connect, client_name_prefix)
        self._recheck = VisualRecheck(settings, repo, self._client.client_name)
        self._nodes = SkillNodeRunner(settings, self._client, self._recheck)
        self._publisher = SkillPublisher(self._client, repo)

    async def aclose(self) -> None:
        """Close underlying reasoner resources."""
        await self._reasoner.aclose()

    def _decision_rule(self, reasoner: Reasoner, request: VisualCheckRequest) -> DecisionRule:
        """The re-check decision rule for ``request`` (calibrated when one matches, else raw)."""
        return self._recheck.decision_rule(reasoner, request)

    async def inspect(
        self,
        session_id: UUID,
        question: str,
        emit: Emit,
    ) -> InspectionAnswer:
        """Execute a Skill DAG inspection run over MCP and return an InspectionAnswer."""
        _emit = _make_emitter(uuid4(), emit)
        await _emit(
            RunEventType.RUN_STARTED,
            {"mode": "inspect", "session_id": str(session_id), "question": question},
        )

        async with _reporting_errors(_emit), pin_reasoner(self._reasoner) as reasoner:
            session = self._repo.get_session(session_id)
            ordered_skills = select_skill_dag(
                self._embedder, self._repo, session.process_type, question
            )
            await _emit(RunEventType.SKILLS_SELECTED, skills_selected_payload(ordered_skills))

            tally = InspectionTally()
            async with self._client.open_session(None, reasoner) as mcp_session:
                for skill in ordered_skills:
                    outcome = await self._nodes.run(
                        mcp_session, reasoner, session, skill.spec, question, _emit
                    )
                    tally.add(outcome)

            best_verdict = tally.best_verdict
            draft_answer = InspectionAnswer(
                session_id=session.session_id,
                verdict=best_verdict if best_verdict is not None else Verdict.INCONCLUSIVE,
                skill_names=[skill.spec.name for skill in ordered_skills],
                detection=tally.best_detection if best_verdict is not None else None,
                sensor=tally.latest_sensor,
                citations=tally.citations(),
                text="",
            )
            answer_text = await reasoner.compose_answer(draft_answer)
            answer = draft_answer.model_copy(update={"text": answer_text})

            await _emit(RunEventType.ANSWER, answer.model_dump(mode="json"))
            await _emit(
                RunEventType.RUN_FINISHED,
                {"mode": "inspect", "verdict": answer.verdict.value},
            )
            return answer

    async def distill(
        self,
        session_id: UUID,
        defect_name: str,
        description: str,
        bbox: BBox,
        requires: Sequence[str],
        emit: Emit,
        approve: Approve,
    ) -> PublishResult:
        """Crop an exemplar, draft a SKILL.md, elicit L2 approval, and publish via MCP."""
        _emit = _make_emitter(uuid4(), emit)
        await _emit(
            RunEventType.RUN_STARTED,
            {"mode": "distill", "session_id": str(session_id), "defect_name": defect_name},
        )

        async with _reporting_errors(_emit), pin_reasoner(self._reasoner) as reasoner:
            session = self._repo.get_session(session_id)
            skill_slug = slugify(defect_name)
            req_list = list(requires)
            approval = PublishApproval(f"Publish skill {skill_slug}")
            elicitation_cb = self._publisher.elicitation(_emit, approve, approval)

            async with self._client.open_session(elicitation_cb, reasoner) as mcp_session:
                exemplar_id = uuid4()
                crop_uri = storage_uri(f"exemplars/{exemplar_id}.png")
                src_path = storage_path(session.image_uri, self._settings)
                crop_path = storage_path(crop_uri, self._settings)
                crop(src_path, bbox, crop_path)

                try:
                    clip_emb = self._embedder.embed_image(crop_path)
                    exemplar = self._repo.create_exemplar(
                        Exemplar(
                            exemplar_id=exemplar_id,
                            defect_name=defect_name,
                            crop_uri=crop_uri,
                            created_at=datetime.now(UTC),
                        ),
                        clip_emb,
                    )
                except Exception:
                    crop_path.unlink(missing_ok=True)
                    raise

                self._repo.add_audit_log(
                    AuditLog(
                        audit_id=uuid4(),
                        session_id=session.session_id,
                        skill_id=None,
                        router_backend=self._client.client_name(reasoner),
                        risk_level=RiskLevel.L2,
                        approved=True,
                        tool_trace={
                            "tool": "register_exemplar",
                            "arguments": {
                                "session_id": str(session.session_id),
                                "defect_name": defect_name,
                                "bbox": bbox.model_dump(mode="json"),
                            },
                            "result": exemplar.model_dump(mode="json"),
                        },
                        created_at=datetime.now(UTC),
                    )
                )

                raw_sr = await self._client.call_tool(
                    mcp_session,
                    "query_sensor_and_rag",
                    {
                        "session_id": str(session.session_id),
                        "query_text": description,
                        "top_k": DEFAULT_TOP_K,
                    },
                    emit_event=_emit,
                )
                sr_result = SensorRagResult.model_validate(raw_sr)

                existing_skill = self._publisher.existing_skill(skill_slug)
                spec = draft_skill(
                    defect_name=defect_name,
                    description=description,
                    exemplar_id=exemplar.exemplar_id,
                    summary=sr_result.sensor,
                    requires=req_list,
                    process_type=session.process_type,
                    version=next_version(
                        existing_skill.spec.version if existing_skill is not None else None
                    ),
                )
                body = await reasoner.describe_defect(defect_name, description, sr_result.sensor)
                approval.summary = f"Publish skill {skill_slug} v{spec.version}"
                publish_result = await self._publisher.publish(
                    mcp_session,
                    spec=spec,
                    body=body,
                    defect_name=defect_name,
                    previous=existing_skill,
                    session_id=session.session_id,
                    approval=approval,
                    emit_event=_emit,
                )
                if publish_result.published and publish_result.skill is not None:
                    self._repo.set_session_status(session.session_id, SessionStatus.DEFECT)

            await _emit(
                RunEventType.RUN_FINISHED,
                {"mode": "distill", "published": publish_result.published},
            )
            return publish_result

    async def revise_skill(
        self,
        skill_name: str,
        description: str,
        emit: Emit,
        approve: Approve,
        note: str | None = None,
    ) -> PublishResult:
        """Publish the next version of an existing visual skill with a new description.

        Keeps the skill's exemplar, process, requires, threshold, sensor conditions and body;
        goes through the same distill_and_publish_skill audit and L2 approval as distill.
        """
        _emit = _make_emitter(uuid4(), emit)
        await _emit(
            RunEventType.RUN_STARTED,
            {"mode": "revise", "skill": skill_name},
        )
        async with _reporting_errors(_emit), pin_reasoner(self._reasoner) as reasoner:
            clean = description.strip()
            if not clean:
                raise ValidationError("Revised skill description must not be empty")
            current = self._repo.get_skill(skill_name)
            if current.spec.exemplar_id is None:
                raise ValidationError(f"Skill {skill_name!r} has no visual exemplar to keep")
            version = next_version(current.spec.version)
            try:
                spec = SkillSpec.model_validate(
                    current.spec.model_dump() | {"description": clean, "version": version}
                )
            except PydanticValidationError as exc:
                raise ValidationError(f"Invalid revised SkillSpec: {exc}") from exc
            title = f"Publish skill {spec.name} v{version}"
            approval = PublishApproval(f"{title} · {note}" if note else title)
            elicitation_cb = self._publisher.elicitation(_emit, approve, approval)
            async with self._client.open_session(elicitation_cb, reasoner) as mcp_session:
                _current_spec, current_body = parse_skill_md(current.body_md)
                publish_result = await self._publisher.publish(
                    mcp_session,
                    spec=spec,
                    body=current_body,
                    defect_name=spec.name,
                    previous=current,
                    session_id=None,
                    approval=approval,
                    emit_event=_emit,
                )
            await _emit(
                RunEventType.RUN_FINISHED,
                {"mode": "revise", "published": publish_result.published},
            )
            return publish_result

    async def open_ticket(
        self,
        session_id: UUID,
        summary: str,
        emit: Emit,
        approve: Approve,
    ) -> TicketResult:
        """Open a maintenance ticket via MCP using the unified L2 elicitation flow."""
        _emit = _make_emitter(uuid4(), emit)
        await _emit(
            RunEventType.RUN_STARTED,
            {"mode": "ticket", "session_id": str(session_id), "summary": summary},
        )

        async with _reporting_errors(_emit):
            clean_summary = summary.strip()
            if not clean_summary:
                raise ValidationError("Maintenance ticket summary must not be empty")
            session = self._repo.get_session(session_id)

            def _build_ticket_request(
                approval_id: UUID,
                _params: types.ElicitRequestParams,
            ) -> ApprovalRequest:
                return ApprovalRequest(
                    approval_id=approval_id,
                    kind=ApprovalKind.MAINTENANCE_TICKET,
                    tool="open_maintenance_ticket",
                    risk_level=risk_of("open_maintenance_ticket"),
                    summary=clean_summary,
                )

            elicitation_cb = make_elicitation_callback(
                emit_event=_emit, approve=approve, build_request=_build_ticket_request
            )

            async with self._client.open_session(elicitation_cb, self._reasoner) as mcp_session:
                raw_ticket = await self._client.call_tool(
                    mcp_session,
                    "open_maintenance_ticket",
                    {"session_id": str(session.session_id), "summary": clean_summary},
                    emit_event=_emit,
                )
                ticket_result = TicketResult.model_validate(raw_ticket)

            await _emit(
                RunEventType.RUN_FINISHED,
                {
                    "mode": "ticket",
                    "opened": ticket_result.opened,
                    "ticket_id": (
                        str(ticket_result.ticket_id)
                        if ticket_result.ticket_id is not None
                        else None
                    ),
                    "reason": ticket_result.reason,
                },
            )
            return ticket_result
