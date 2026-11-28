"""Harness: sole MCP client orchestrating Skill DAG inspection and distillation runs."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from contextlib import AbstractAsyncContextManager, AsyncExitStack, asynccontextmanager
from datetime import UTC, datetime, timedelta
from http import HTTPStatus
from typing import Any
from uuid import UUID, uuid4

import mcp.types as types
from mcp import ClientSession
from mcp.client.session import ElicitationFnT
from mcp.client.streamable_http import streamablehttp_client
from mcp.shared.exceptions import McpError

from evoskill import __version__
from evoskill.config import Settings, storage_path, storage_uri
from evoskill.domain import (
    ApprovalKind,
    ApprovalRequest,
    AuditLog,
    BBox,
    Exemplar,
    InspectionAnswer,
    LocateResult,
    PublishResult,
    RagHit,
    RiskLevel,
    RunEvent,
    RunEventType,
    SensorRagResult,
    SensorSummary,
    SessionStatus,
    Skill,
    SkillAuditReport,
    SkillSpec,
    TicketResult,
    Verdict,
)
from evoskill.embedding import Embedder
from evoskill.errors import (
    BackendError,
    EvoSkillError,
    NotFoundError,
    SafetyError,
    ValidationError,
)
from evoskill.llm import Reasoner
from evoskill.repository import Repository
from evoskill.safety import requires_approval, risk_of
from evoskill.sensors import holds
from evoskill.skills import (
    draft_skill,
    next_version,
    render_skill_md,
    review,
    slugify,
    toposort,
)
from evoskill.vision import crop

logger = logging.getLogger(__name__)

Emit = Callable[[RunEvent], Awaitable[None]]
Approve = Callable[[ApprovalRequest], Awaitable[bool]]
ElicitationFn = ElicitationFnT
Connect = Callable[
    [ElicitationFn | None, types.Implementation],
    AbstractAsyncContextManager[ClientSession],
]

_DEFAULT_VISUAL_THRESHOLD = 0.6
_DEFAULT_TOP_K = 3
_SKILL_SEARCH_TOP_K = 50
_MAX_SKILLS_PER_RUN = 3

_VERDICT_SEVERITY: dict[Verdict, int] = {
    Verdict.INCONCLUSIVE: 0,
    Verdict.NOT_DETECTED: 1,
    Verdict.SUSPECTED: 2,
    Verdict.DEFECT_CONFIRMED: 3,
}

_TOOL_ERROR_TYPES: dict[str, type[EvoSkillError]] = {
    "ValidationError": ValidationError,
    "NotFoundError": NotFoundError,
    "SafetyError": SafetyError,
    "BackendError": BackendError,
}


def _default_connect(
    mcp_url: str,
    *,
    tool_timeout_s: float = 120.0,
    publish_timeout_s: float = 600.0,
) -> Connect:
    """Build the default streamable-HTTP MCP connector for Settings.mcp_url."""
    sse_read_timeout = max(tool_timeout_s, publish_timeout_s)

    @asynccontextmanager
    async def _connect(
        elicitation_callback: ElicitationFn | None,
        client_info: types.Implementation,
    ) -> AsyncIterator[ClientSession]:
        async with streamablehttp_client(
            mcp_url,
            sse_read_timeout=sse_read_timeout,
        ) as (read_stream, write_stream, _):
            async with ClientSession(
                read_stream,
                write_stream,
                elicitation_callback=elicitation_callback,
                client_info=client_info,
            ) as session:
                await asyncio.wait_for(session.initialize(), timeout=tool_timeout_s)
                yield session

    return _connect


def _is_mcp_timeout(exc: BaseException) -> bool:
    return isinstance(exc, TimeoutError) or (
        isinstance(exc, McpError) and exc.error.code == HTTPStatus.REQUEST_TIMEOUT
    )


def _extract_tool_text(result: types.CallToolResult) -> str:
    parts = [
        block.text
        for block in result.content
        if isinstance(block, types.TextContent) and block.text
    ]
    return "\n".join(parts)


def _error_from_tool_message(tool_name: str, message: str) -> EvoSkillError:
    prefix, sep, rest = message.partition(": ")
    if sep and prefix in _TOOL_ERROR_TYPES:
        return _TOOL_ERROR_TYPES[prefix](rest)
    detail = message or f"MCP tool {tool_name!r} returned an error"
    return BackendError(detail)


def _parse_elicitation_message(
    message: str,
    fallback_md: str,
) -> tuple[SkillAuditReport, str]:
    """Extract (SkillAuditReport, rule_md) from the server elicitation prompt."""
    skill_md = fallback_md
    marker = "\n\nSKILL.md:\n"
    if marker in message:
        header, tail = message.split(marker, 1)
        skill_md = tail
    else:
        header = message

    report: SkillAuditReport | None = None
    for line in header.splitlines():
        if line.startswith("Audit report: "):
            raw_json = line[len("Audit report: ") :].strip()
            try:
                report = SkillAuditReport.model_validate_json(raw_json)
            except Exception:
                report = None
            break

    if report is None:
        report = review(skill_md)
    return report, skill_md


def decide_verdict(
    visual_hit: bool,
    has_exemplar: bool,
    n_conditions: int,
    conditions_hold: bool,
) -> Verdict | None:
    """Pure single-node verdict function (sole verdict implementation, shared with eval)."""
    if not has_exemplar:
        return None
    has_conditions = n_conditions > 0
    effective_hold = conditions_hold if has_conditions else True
    if visual_hit and effective_hold:
        return Verdict.DEFECT_CONFIRMED
    if visual_hit or (has_conditions and effective_hold):
        return Verdict.SUSPECTED
    return Verdict.NOT_DETECTED


def _extract_node_evidence(
    spec: SkillSpec,
    detection: LocateResult | None,
    sensor: SensorSummary | None,
) -> tuple[bool, bool, int, bool]:
    """Extract (visual_hit, has_exemplar, n_conditions, conditions_hold) for a DAG node."""
    has_exemplar = spec.exemplar_id is not None
    visual_hit = detection is not None and detection.matched
    n_conditions = len(spec.sensor_conditions)
    conditions_hold = (
        sensor is not None and all(holds(cond, sensor) for cond in spec.sensor_conditions)
        if n_conditions > 0
        else True
    )
    return visual_hit, has_exemplar, n_conditions, conditions_hold


def _make_emitter(
    run_id: UUID,
    emit: Emit,
) -> Callable[[RunEventType, dict[str, Any]], Awaitable[None]]:
    seq = 0

    async def _emit(event_type: RunEventType, payload: dict[str, Any]) -> None:
        nonlocal seq
        seq += 1
        await emit(
            RunEvent(
                run_id=run_id,
                seq=seq,
                type=event_type,
                payload=payload,
                ts=datetime.now(UTC),
            )
        )

    return _emit


class Harness:
    """Sole MCP client coordinating Skill DAG inspection and distillation flows."""

    def __init__(
        self,
        settings: Settings,
        repo: Repository,
        reasoner: Reasoner,
        embedder: Embedder,
        connect: Connect | None = None,
        client_name_prefix: str = "evoskill-harness",
    ) -> None:
        self._settings = settings
        self._repo = repo
        self._reasoner = reasoner
        self._embedder = embedder
        self._connect: Connect = (
            connect
            if connect is not None
            else _default_connect(
                settings.mcp_url,
                tool_timeout_s=settings.mcp_tool_timeout_s,
                publish_timeout_s=settings.mcp_publish_timeout_s,
            )
        )
        self._client_name_prefix = client_name_prefix

    def _tool_timeout_s(self, risk: RiskLevel) -> float:
        """Select per-call MCP timeout: approval-gated publish tools use the longer window."""
        if requires_approval(risk):
            return self._settings.mcp_publish_timeout_s
        return self._settings.mcp_tool_timeout_s

    def _client_name(self) -> str:
        return f"{self._client_name_prefix}:{self._reasoner.backend}"

    async def aclose(self) -> None:
        """Close underlying reasoner resources."""
        await self._reasoner.aclose()

    @asynccontextmanager
    async def _open_session(
        self,
        elicitation_callback: ElicitationFn | None,
    ) -> AsyncIterator[ClientSession]:
        client_info = types.Implementation(
            name=self._client_name(),
            version=__version__,
        )
        stack = AsyncExitStack()
        try:
            mcp_session = await stack.enter_async_context(
                self._connect(elicitation_callback, client_info)
            )
        except EvoSkillError:
            await stack.aclose()
            raise
        except BaseException as exc:
            await stack.aclose()
            if isinstance(exc, (asyncio.CancelledError, KeyboardInterrupt, SystemExit)):
                raise
            detail = str(exc) or type(exc).__name__
            logger.error("MCP connection failed: %s", detail)
            raise BackendError(f"MCP connection failed: {detail}") from exc

        try:
            yield mcp_session
        finally:
            try:
                await stack.aclose()
            except Exception as exc:
                logger.warning("Error closing MCP session: %s", exc)

    async def _call_tool(
        self,
        mcp_session: ClientSession,
        tool_name: str,
        arguments: dict[str, Any],
        *,
        emit_event: Callable[[RunEventType, dict[str, Any]], Awaitable[None]],
    ) -> dict[str, Any]:
        """Invoke an MCP tool through the sole risk-checked client boundary."""
        risk = risk_of(tool_name)
        if risk == RiskLevel.L3:
            err_msg = f"Tool {tool_name!r} is classified as L3 and blocked by safety policy"
            raise SafetyError(err_msg)

        await emit_event(
            RunEventType.TOOL_CALL,
            {
                "tool": tool_name,
                "risk_level": risk.value,
                "arguments": arguments,
            },
        )

        timeout_s = self._tool_timeout_s(risk)
        try:
            if isinstance(mcp_session, ClientSession):
                call = mcp_session.call_tool(
                    tool_name,
                    arguments,
                    read_timeout_seconds=timedelta(seconds=timeout_s),
                )
            else:
                call = mcp_session.call_tool(tool_name, arguments)
            raw_result = await asyncio.wait_for(call, timeout=timeout_s)
        except asyncio.CancelledError as exc:
            err_text = str(exc) or type(exc).__name__
            await emit_event(
                RunEventType.TOOL_RESULT,
                {"tool": tool_name, "ok": False, "error": err_text},
            )
            raise
        except Exception as exc:
            if _is_mcp_timeout(exc):
                err_text = f"MCP tool {tool_name!r} timed out after {timeout_s}s"
                await emit_event(
                    RunEventType.TOOL_RESULT,
                    {"tool": tool_name, "ok": False, "error": err_text},
                )
                logger.error("MCP tool %s timed out after %ss", tool_name, timeout_s)
                raise BackendError(err_text) from exc
            if isinstance(exc, EvoSkillError):
                await emit_event(
                    RunEventType.TOOL_RESULT,
                    {"tool": tool_name, "ok": False, "error": str(exc) or type(exc).__name__},
                )
                raise
            detail = str(exc) or type(exc).__name__
            err_text = f"MCP tool {tool_name!r} failed: {detail}"
            await emit_event(
                RunEventType.TOOL_RESULT,
                {"tool": tool_name, "ok": False, "error": err_text},
            )
            logger.error("MCP tool %s raised transport error: %s", tool_name, detail)
            raise BackendError(err_text) from exc

        text = _extract_tool_text(raw_result)

        if raw_result.isError:
            err = _error_from_tool_message(tool_name, text)
            await emit_event(
                RunEventType.TOOL_RESULT,
                {"tool": tool_name, "ok": False, "error": text or str(err)},
            )
            raise err

        try:
            payload = json.loads(text)
        except ValueError as exc:
            err_text = f"Invalid JSON payload from MCP tool {tool_name!r}: {exc}"
            await emit_event(
                RunEventType.TOOL_RESULT,
                {"tool": tool_name, "ok": False, "error": err_text},
            )
            raise BackendError(err_text) from exc

        if not isinstance(payload, dict):
            err_text = f"Expected JSON object from MCP tool {tool_name!r}, got {type(payload)}"
            await emit_event(
                RunEventType.TOOL_RESULT,
                {"tool": tool_name, "ok": False, "error": err_text},
            )
            raise BackendError(err_text)

        await emit_event(
            RunEventType.TOOL_RESULT,
            {"tool": tool_name, "ok": True, "result": payload},
        )
        return payload

    def _select_skill_dag(self, process_type: str, question: str) -> list[Skill]:
        """Select up to 3 process-compatible skills and expand transitive requires via toposort."""
        query_emb = self._embedder.embed_text(question, role="query")
        candidates = self._repo.search_skills(query_emb, top_k=_SKILL_SEARCH_TOP_K)
        eligible = [
            (skill, sim)
            for skill, sim in candidates
            if skill.spec.process_type in (process_type, None)
        ]
        eligible.sort(key=lambda pair: pair[1], reverse=True)
        top_skills = [skill for skill, _sim in eligible[:_MAX_SKILLS_PER_RUN]]

        skill_by_name: dict[str, Skill] = {skill.spec.name: skill for skill in top_skills}

        def _lookup(name: str) -> SkillSpec | None:
            cached = skill_by_name.get(name)
            if cached is not None:
                return cached.spec
            try:
                loaded = self._repo.get_skill(name)
            except NotFoundError:
                return None
            skill_by_name[name] = loaded
            return loaded.spec

        ordered_specs = toposort([skill.spec.name for skill in top_skills], _lookup)
        foreign = [
            spec
            for spec in ordered_specs
            if spec.process_type is not None and spec.process_type != process_type
        ]
        if foreign:
            names = ", ".join(f"{spec.name} ({spec.process_type})" for spec in foreign)
            raise SafetyError(
                f"Skill DAG for process_type {process_type!r} contains skills of another "
                f"process: {names}"
            )
        return [skill_by_name[spec.name] for spec in ordered_specs]

    def _make_elicitation_callback(
        self,
        *,
        emit_event: Callable[[RunEventType, dict[str, Any]], Awaitable[None]],
        approve: Approve,
        build_request: Callable[[UUID, types.ElicitRequestParams], ApprovalRequest],
    ) -> ElicitationFn:
        """Build the unified MCP elicitation callback shared by all L2 approval flows."""

        async def _elicitation_cb(
            _ctx: Any,
            params: types.ElicitRequestParams,
        ) -> types.ElicitResult:
            approval_id = uuid4()
            request = build_request(approval_id, params)
            await emit_event(
                RunEventType.APPROVAL_REQUIRED,
                request.model_dump(mode="json"),
            )
            approved = bool(await approve(request))
            await emit_event(
                RunEventType.APPROVAL_RESOLVED,
                {"approval_id": str(approval_id), "approved": approved},
            )
            if approved:
                return types.ElicitResult(action="accept", content={"approved": True})
            return types.ElicitResult(action="decline")

        return _elicitation_cb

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
            {
                "mode": "inspect",
                "session_id": str(session_id),
                "question": question,
            },
        )

        try:
            session = self._repo.get_session(session_id)
            ordered_skills = self._select_skill_dag(session.process_type, question)

            # Edges follow [dependent, dependency] ([依賴, 被依賴者] per section 5.5).
            nodes_payload = [
                {
                    "name": skill.spec.name,
                    "version": skill.spec.version,
                    "risk_level": skill.spec.risk_level.value,
                    "has_exemplar": skill.spec.exemplar_id is not None,
                }
                for skill in ordered_skills
            ]
            edges_payload = [
                [skill.spec.name, dep]
                for skill in ordered_skills
                for dep in skill.spec.requires
            ]
            await _emit(
                RunEventType("skills_selected"),
                {"nodes": nodes_payload, "edges": edges_payload},
            )

            best_verdict: Verdict | None = None
            best_detection: LocateResult | None = None
            latest_sensor: SensorSummary | None = None
            citations_by_id: dict[UUID, RagHit] = {}

            async with self._open_session(None) as mcp_session:
                for skill in ordered_skills:
                    spec = skill.spec
                    if requires_approval(spec.risk_level):
                        raise SafetyError(
                            f"Skill {spec.name!r} declares risk_level {spec.risk_level.value} "
                            "which requires approval and cannot auto-execute"
                        )
                    await _emit(
                        RunEventType.NODE_STARTED,
                        {"skill": spec.name, "version": spec.version},
                    )

                    node_detection: LocateResult | None = None
                    if spec.exemplar_id is not None:
                        threshold = (
                            spec.threshold
                            if spec.threshold is not None
                            else _DEFAULT_VISUAL_THRESHOLD
                        )
                        raw_locate = await self._call_tool(
                            mcp_session,
                            "oneshot_visual_locate",
                            {
                                "query_uri": session.image_uri,
                                "exemplar_id": str(spec.exemplar_id),
                                "threshold": threshold,
                            },
                            emit_event=_emit,
                        )
                        node_detection = LocateResult.model_validate(raw_locate)

                    node_sensor: SensorSummary | None = None
                    has_rag_query = spec.rag_query is not None and spec.rag_query.strip() != ""
                    if has_rag_query or spec.sensor_conditions:
                        query_text = (
                            spec.rag_query if has_rag_query and spec.rag_query else question
                        )
                        raw_sr = await self._call_tool(
                            mcp_session,
                            "query_sensor_and_rag",
                            {
                                "session_id": str(session.session_id),
                                "query_text": query_text,
                                "top_k": _DEFAULT_TOP_K,
                            },
                            emit_event=_emit,
                        )
                        sr_result = SensorRagResult.model_validate(raw_sr)
                        node_sensor = sr_result.sensor
                        latest_sensor = node_sensor
                        for hit in sr_result.hits:
                            prev = citations_by_id.get(hit.chunk.chunk_id)
                            if prev is None or hit.similarity > prev.similarity:
                                citations_by_id[hit.chunk.chunk_id] = hit

                    visual_hit, has_exemplar, n_conditions, conditions_hold = (
                        _extract_node_evidence(spec, node_detection, node_sensor)
                    )
                    node_verdict = decide_verdict(
                        visual_hit=visual_hit,
                        has_exemplar=has_exemplar,
                        n_conditions=n_conditions,
                        conditions_hold=conditions_hold,
                    )
                    if node_verdict is not None and (
                        best_verdict is None
                        or _VERDICT_SEVERITY[node_verdict] > _VERDICT_SEVERITY[best_verdict]
                    ):
                        best_verdict = node_verdict
                        best_detection = node_detection

                    await _emit(
                        RunEventType.NODE_FINISHED,
                        {
                            "skill": spec.name,
                            "verdict": node_verdict.value if node_verdict is not None else None,
                            "has_exemplar": has_exemplar,
                            "visual_hit": visual_hit,
                            "n_conditions": n_conditions,
                            "conditions_hold": conditions_hold,
                        },
                    )

            overall_verdict = best_verdict if best_verdict is not None else Verdict.INCONCLUSIVE
            overall_detection = best_detection if best_verdict is not None else None
            citations = sorted(
                citations_by_id.values(),
                key=lambda hit: hit.similarity,
                reverse=True,
            )

            draft_answer = InspectionAnswer(
                session_id=session.session_id,
                verdict=overall_verdict,
                skill_names=[skill.spec.name for skill in ordered_skills],
                detection=overall_detection,
                sensor=latest_sensor,
                citations=citations,
                text="",
            )
            answer_text = await self._reasoner.compose_answer(draft_answer)
            answer = draft_answer.model_copy(update={"text": answer_text})

            await _emit(RunEventType.ANSWER, answer.model_dump(mode="json"))
            await _emit(
                RunEventType.RUN_FINISHED,
                {"mode": "inspect", "verdict": answer.verdict.value},
            )
            return answer
        except (Exception, asyncio.CancelledError) as exc:
            await _emit(
                RunEventType.ERROR,
                {"error_type": type(exc).__name__, "message": str(exc) or type(exc).__name__},
            )
            raise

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
            {
                "mode": "distill",
                "session_id": str(session_id),
                "defect_name": defect_name,
            },
        )

        try:
            session = self._repo.get_session(session_id)
            skill_slug = slugify(defect_name)
            req_list = list(requires)
            approval_state: dict[str, str | None] = {
                "rule_md": "",
                "previous_md": None,
                "summary": "",
            }

            def _build_publish_request(
                approval_id: UUID,
                params: types.ElicitRequestParams,
            ) -> ApprovalRequest:
                report, skill_md = _parse_elicitation_message(
                    params.message,
                    approval_state["rule_md"] or "",
                )
                return ApprovalRequest(
                    approval_id=approval_id,
                    kind=ApprovalKind.PUBLISH_SKILL,
                    tool="distill_and_publish_skill",
                    risk_level=report.risk_level,
                    summary=approval_state["summary"] or f"Publish skill {skill_slug}",
                    report=report,
                    rule_md=skill_md,
                    previous_md=approval_state["previous_md"],
                )

            elicitation_cb = self._make_elicitation_callback(
                emit_event=_emit,
                approve=approve,
                build_request=_build_publish_request,
            )

            async with self._open_session(elicitation_cb) as mcp_session:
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
                        router_backend=self._client_name(),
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

                raw_sr = await self._call_tool(
                    mcp_session,
                    "query_sensor_and_rag",
                    {
                        "session_id": str(session.session_id),
                        "query_text": description,
                        "top_k": _DEFAULT_TOP_K,
                    },
                    emit_event=_emit,
                )
                sr_result = SensorRagResult.model_validate(raw_sr)

                try:
                    existing_skill: Skill | None = self._repo.get_skill(skill_slug)
                except NotFoundError:
                    existing_skill = None
                current_version = (
                    existing_skill.spec.version if existing_skill is not None else None
                )
                previous_md = existing_skill.body_md if existing_skill is not None else None
                version = next_version(current_version)

                spec = draft_skill(
                    defect_name=defect_name,
                    description=description,
                    exemplar_id=exemplar.exemplar_id,
                    summary=sr_result.sensor,
                    requires=req_list,
                    process_type=session.process_type,
                    version=version,
                )
                body = await self._reasoner.describe_defect(
                    defect_name,
                    description,
                    sr_result.sensor,
                )
                rule_md = render_skill_md(spec, body)
                approval_state["rule_md"] = rule_md
                approval_state["previous_md"] = previous_md
                approval_state["summary"] = f"Publish skill {skill_slug} v{version}"

                raw_pub = await self._call_tool(
                    mcp_session,
                    "distill_and_publish_skill",
                    {
                        "defect_name": defect_name,
                        "exemplar_id": str(exemplar.exemplar_id),
                        "rule_md": rule_md,
                        "requires": req_list,
                        "session_id": str(session.session_id),
                    },
                    emit_event=_emit,
                )
                publish_result = PublishResult.model_validate(raw_pub)

                if publish_result.published and publish_result.skill is not None:
                    self._repo.set_session_status(session.session_id, SessionStatus.DEFECT)
                    await _emit(
                        RunEventType.SKILL_PUBLISHED,
                        publish_result.skill.model_dump(mode="json"),
                    )

            await _emit(
                RunEventType.RUN_FINISHED,
                {"mode": "distill", "published": publish_result.published},
            )
            return publish_result
        except (Exception, asyncio.CancelledError) as exc:
            await _emit(
                RunEventType.ERROR,
                {"error_type": type(exc).__name__, "message": str(exc) or type(exc).__name__},
            )
            raise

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
            {
                "mode": "ticket",
                "session_id": str(session_id),
                "summary": summary,
            },
        )

        try:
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

            elicitation_cb = self._make_elicitation_callback(
                emit_event=_emit,
                approve=approve,
                build_request=_build_ticket_request,
            )

            async with self._open_session(elicitation_cb) as mcp_session:
                raw_ticket = await self._call_tool(
                    mcp_session,
                    "open_maintenance_ticket",
                    {
                        "session_id": str(session.session_id),
                        "summary": clean_summary,
                    },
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
        except (Exception, asyncio.CancelledError) as exc:
            await _emit(
                RunEventType.ERROR,
                {"error_type": type(exc).__name__, "message": str(exc) or type(exc).__name__},
            )
            raise
