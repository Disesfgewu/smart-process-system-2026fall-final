"""Harness: sole MCP client orchestrating Skill DAG inspection and distillation runs."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import mcp.types as types
from mcp import ClientSession
from pydantic import ValidationError as PydanticValidationError

from src.core.config import Settings, storage_path, storage_uri
from src.core.errors import (
    BackendError,
    EvoSkillError,
    NotFoundError,
    SafetyError,
    ValidationError,
)
from src.core.version import __version__
from src.db.models import (
    AuditLog,
    Exemplar,
    InspectionAnswer,
    InspectionSession,
    PublishResult,
    RagHit,
    SensorRagResult,
    Skill,
)
from src.db.repos import Repositories
from src.schemas.common import (
    ApprovalKind,
    BBox,
    DecisionPolicy,
    ReferencePolicy,
    RiskLevel,
    RunEventType,
    SessionStatus,
    Verdict,
    VisualHitSource,
)
from src.schemas.inspection import (
    ApprovalRequest,
    LocateResult,
    SensorSummary,
    VisualCheckRequest,
)
from src.schemas.skill import SkillSpec, TicketResult
from src.services.embedding.base import Embedder
from src.services.inspection._mcp_client import (
    _VERDICT_SEVERITY,
    Connect,
    ElicitationFn,
    Emit,
    _default_connect,
    _error_from_tool_message,
    _extract_node_evidence,
    _extract_tool_text,
    _is_mcp_timeout,
    _make_emitter,
    _parse_elicitation_message,
    decide_visual_hit,
    needs_visual_recheck,
)
from src.services.llm.decision import (
    DecisionRule,
    VisualInputs,
    calibration_scope,
    image_digest,
    make_decision_rule,
)
from src.services.llm.observations import ObservationCache
from src.services.llm.reasoner import Reasoner, pin_reasoner, reasoner_identity
from src.services.safety import requires_approval, risk_of
from src.services.skills import (
    draft_skill,
    next_version,
    parse_skill_md,
    render_skill_md,
    slugify,
    toposort,
)
from src.services.vision.base import crop

logger = logging.getLogger(__name__)

Approve = Callable[[ApprovalRequest], Awaitable[bool]]

_DEFAULT_VISUAL_THRESHOLD = 0.6
_DEFAULT_TOP_K = 3
_SKILL_SEARCH_TOP_K = 50
_MAX_SKILLS_PER_RUN = 3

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


@dataclass
class _PublishApproval:
    """What the L2 review card shows for a publish: summary, draft and previous SKILL.md."""

    summary: str
    rule_md: str = ""
    previous_md: str | None = None


def _visual_hit_source(detection: LocateResult | None) -> VisualHitSource | None:
    """Which evidence triggered the node's visual hit: 'locate', 'vlm' or None."""
    if detection is None:
        return None
    if detection.matched:
        return "locate"
    if detection.visual_check_hit:
        return "vlm"
    return None


def _skills_selected_payload(ordered_skills: Sequence[Skill]) -> dict[str, Any]:
    """SKILLS_SELECTED event body: DAG nodes and their `requires` edges."""
    return {
        "nodes": [
            {
                "name": skill.spec.name,
                "version": skill.spec.version,
                "risk_level": skill.spec.risk_level.value,
                "has_exemplar": skill.spec.exemplar_id is not None,
            }
            for skill in ordered_skills
        ],
        "edges": [
            [skill.spec.name, dep] for skill in ordered_skills for dep in skill.spec.requires
        ],
    }


def _node_finished_payload(
    spec: SkillSpec,
    verdict: Verdict | None,
    detection: LocateResult | None,
    *,
    visual_hit: bool,
    has_exemplar: bool,
    n_conditions: int,
    conditions_hold: bool,
) -> dict[str, Any]:
    """NODE_FINISHED event body for one executed skill node."""
    visual_check = detection.visual_check if detection is not None else None
    return {
        "skill": spec.name,
        "verdict": verdict.value if verdict is not None else None,
        "has_exemplar": has_exemplar,
        "visual_hit": visual_hit,
        "visual_hit_by": _visual_hit_source(detection),
        "locate": (
            detection.model_dump(mode="json", exclude={"visual_check"})
            if detection is not None
            else None
        ),
        "visual_check": visual_check.model_dump(mode="json") if visual_check is not None else None,
        "n_conditions": n_conditions,
        "conditions_hold": conditions_hold,
    }


@dataclass
class _NodeOutcome:
    """Evidence produced by one skill node; sensor_rag is None when the node did not query it."""

    verdict: Verdict | None
    detection: LocateResult | None
    sensor_rag: SensorRagResult | None


@dataclass
class _InspectionTally:
    """Folds node outcomes into the run's most severe verdict, latest sensor and citations."""

    best_verdict: Verdict | None = None
    best_detection: LocateResult | None = None
    latest_sensor: SensorSummary | None = None
    citations_by_id: dict[UUID, RagHit] = field(default_factory=dict)

    def add(self, outcome: _NodeOutcome) -> None:
        if outcome.sensor_rag is not None:
            self.latest_sensor = outcome.sensor_rag.sensor
            for hit in outcome.sensor_rag.hits:
                prev = self.citations_by_id.get(hit.chunk.chunk_id)
                if prev is None or hit.similarity > prev.similarity:
                    self.citations_by_id[hit.chunk.chunk_id] = hit
        verdict = outcome.verdict
        if verdict is not None and (
            self.best_verdict is None
            or _VERDICT_SEVERITY[verdict] > _VERDICT_SEVERITY[self.best_verdict]
        ):
            self.best_verdict = verdict
            self.best_detection = outcome.detection

    def citations(self) -> list[RagHit]:
        return sorted(self.citations_by_id.values(), key=lambda hit: hit.similarity, reverse=True)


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

    def _client_name(self, reasoner: Reasoner) -> str:
        return f"{self._client_name_prefix}:{reasoner.backend}"

    async def aclose(self) -> None:
        """Close underlying reasoner resources."""
        await self._reasoner.aclose()

    @asynccontextmanager
    async def _open_session(
        self,
        elicitation_callback: ElicitationFn | None,
        reasoner: Reasoner,
    ) -> AsyncIterator[ClientSession]:
        client_info = types.Implementation(name=self._client_name(reasoner), version=__version__)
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
            raise SafetyError(
                f"Tool {tool_name!r} is classified as L3 and blocked by safety policy"
            )

        await emit_event(
            RunEventType.TOOL_CALL,
            {"tool": tool_name, "risk_level": risk.value, "arguments": arguments},
        )

        async def _emit_error(err_text: str) -> None:
            await emit_event(
                RunEventType.TOOL_RESULT,
                {"tool": tool_name, "ok": False, "error": err_text},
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
            await _emit_error(str(exc) or type(exc).__name__)
            raise
        except Exception as exc:
            if _is_mcp_timeout(exc):
                err_text = f"MCP tool {tool_name!r} timed out after {timeout_s}s"
                await _emit_error(err_text)
                logger.error("MCP tool %s timed out after %ss", tool_name, timeout_s)
                raise BackendError(err_text) from exc
            if isinstance(exc, EvoSkillError):
                await _emit_error(str(exc) or type(exc).__name__)
                raise
            detail = str(exc) or type(exc).__name__
            err_text = f"MCP tool {tool_name!r} failed: {detail}"
            await _emit_error(err_text)
            logger.error("MCP tool %s raised transport error: %s", tool_name, detail)
            raise BackendError(err_text) from exc

        text = _extract_tool_text(raw_result)
        if raw_result.isError:
            err = _error_from_tool_message(tool_name, text)
            await _emit_error(text or str(err))
            raise err

        try:
            payload = json.loads(text)
        except ValueError as exc:
            err_text = f"Invalid JSON payload from MCP tool {tool_name!r}: {exc}"
            await _emit_error(err_text)
            raise BackendError(err_text) from exc

        if not isinstance(payload, dict):
            err_text = f"Expected JSON object from MCP tool {tool_name!r}, got {type(payload)}"
            await _emit_error(err_text)
            raise BackendError(err_text)

        await emit_event(
            RunEventType.TOOL_RESULT,
            {"tool": tool_name, "ok": True, "result": payload},
        )
        return payload

    def _locate_backend_name(self, process_type: str) -> str:
        """Name of the vision backend the MCP server resolves for process_type (same Settings)."""
        cfg = self._settings
        return cfg.vision_backend_by_process.get(process_type, cfg.vision_backend)

    def _reference_image_path(self, session: InspectionSession) -> Path | None:
        """First GOOD session image of the same process (deterministic order), if any."""
        good = sorted(
            (
                sess
                for sess in self._repo.list_sessions()
                if sess.process_type == session.process_type
                and sess.status == SessionStatus.GOOD
                and sess.session_id != session.session_id
            ),
            key=lambda sess: (sess.created_at, str(sess.session_id)),
        )
        for sess in good:
            path = storage_path(sess.image_uri, self._settings)
            if path.is_file():
                return path
        return None

    def _build_visual_check_request(
        self,
        session: InspectionSession,
        spec: SkillSpec,
    ) -> VisualCheckRequest:
        if spec.exemplar_id is None:
            raise ValidationError(f"Skill {spec.name!r} has no exemplar to re-check")
        exemplar = self._repo.get_exemplar(spec.exemplar_id)
        return VisualCheckRequest(
            query_path=storage_path(session.image_uri, self._settings),
            exemplar_path=storage_path(exemplar.crop_uri, self._settings),
            reference_path=self._reference_image_path(session),
            skill_name=spec.name,
            checklist=spec.description,
        )

    async def _recheck_visual(
        self,
        reasoner: Reasoner,
        session: InspectionSession,
        spec: SkillSpec,
        detection: LocateResult,
    ) -> LocateResult:
        """Run the configured VLM re-check and fold its verdict into the node evidence.

        The answer goes through the shared ObservationCache. Visual hit = locate matched or
        the decision rule: calibrated (anomaly score above the newest calibration of this
        checklist, model, exemplar and fixed reference image) when one exists, else raw (VLM defect
        and confidence >= vlm_min_confidence). Any failure means "no opinion": the locate
        evidence is returned unchanged.
        """
        if not needs_visual_recheck(self._settings.vlm_recheck, detection.matched):
            return detection
        try:
            request = self._build_visual_check_request(session, spec)
            check = await ObservationCache(reasoner, self._repo).visual_check(request)
            rule = self._decision_rule(reasoner, request)
        except Exception as exc:
            logger.warning("VLM re-check skipped for skill %s: %s", spec.name, exc)
            return detection
        if check is None:
            return detection
        vlm_hit = decide_visual_hit(detection.matched, check, rule=rule).vlm_hit
        logger.info(
            "VLM re-check skill=%s locate_matched=%s defect=%s confidence=%.2f "
            "decision=%s threshold=%.3f vlm_hit=%s",
            spec.name,
            detection.matched,
            check.defect,
            check.confidence,
            rule.policy.value,
            rule.threshold,
            vlm_hit,
        )
        return detection.model_copy(update={"visual_check": check, "visual_check_hit": vlm_hit})

    def _decision_rule(self, reasoner: Reasoner, request: VisualCheckRequest) -> DecisionRule:
        """Calibrated when a calibration matches this checklist, model and the images the VLM
        is shown (exemplar, the one fixed reference), else raw."""
        identity = reasoner_identity(reasoner)
        calibration = (
            self._repo.latest_calibration(
                calibration_scope(
                    request.checklist,
                    identity,
                    VisualInputs(
                        exemplar_sha256=image_digest(request.exemplar_path),
                        reference_policy=ReferencePolicy.FIXED,
                        reference_id=image_digest(request.reference_path),
                    ),
                )
            )
            if identity is not None
            else None
        )
        policy = DecisionPolicy.CALIBRATED if calibration is not None else DecisionPolicy.RAW
        return make_decision_rule(policy, self._settings, calibration)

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
            await emit_event(RunEventType.APPROVAL_REQUIRED, request.model_dump(mode="json"))
            approved = bool(await approve(request))
            await emit_event(
                RunEventType.APPROVAL_RESOLVED,
                {"approval_id": str(approval_id), "approved": approved},
            )
            if approved:
                return types.ElicitResult(action="accept", content={"approved": True})
            return types.ElicitResult(action="decline")

        return _elicitation_cb

    async def _locate_node(
        self,
        mcp_session: ClientSession,
        reasoner: Reasoner,
        session: InspectionSession,
        spec: SkillSpec,
        emit_event: Callable[[RunEventType, dict[str, Any]], Awaitable[None]],
    ) -> LocateResult | None:
        """Run oneshot_visual_locate (plus optional VLM re-check) for a skill with an exemplar."""
        if spec.exemplar_id is None:
            return None
        threshold = spec.threshold if spec.threshold is not None else _DEFAULT_VISUAL_THRESHOLD
        raw_locate = await self._call_tool(
            mcp_session,
            "oneshot_visual_locate",
            {
                "query_uri": session.image_uri,
                "exemplar_id": str(spec.exemplar_id),
                "threshold": threshold,
            },
            emit_event=emit_event,
        )
        detection = LocateResult.model_validate(raw_locate).model_copy(
            update={
                "threshold": threshold,
                "backend": self._locate_backend_name(session.process_type),
            }
        )
        return await self._recheck_visual(reasoner, session, spec, detection)

    async def _query_node_sensor_rag(
        self,
        mcp_session: ClientSession,
        session: InspectionSession,
        spec: SkillSpec,
        question: str,
        emit_event: Callable[[RunEventType, dict[str, Any]], Awaitable[None]],
    ) -> SensorRagResult | None:
        """Run query_sensor_and_rag when the skill has a RAG query or sensor conditions."""
        has_rag_query = spec.rag_query is not None and spec.rag_query.strip() != ""
        if not (has_rag_query or spec.sensor_conditions):
            return None
        query_text = spec.rag_query if has_rag_query and spec.rag_query else question
        raw_sr = await self._call_tool(
            mcp_session,
            "query_sensor_and_rag",
            {
                "session_id": str(session.session_id),
                "query_text": query_text,
                "top_k": _DEFAULT_TOP_K,
            },
            emit_event=emit_event,
        )
        return SensorRagResult.model_validate(raw_sr)

    async def _run_skill_node(
        self,
        mcp_session: ClientSession,
        reasoner: Reasoner,
        session: InspectionSession,
        spec: SkillSpec,
        question: str,
        emit_event: Callable[[RunEventType, dict[str, Any]], Awaitable[None]],
    ) -> _NodeOutcome:
        """Execute one skill node: locate, sensor/RAG query, verdict, NODE_* events."""
        if requires_approval(spec.risk_level):
            raise SafetyError(
                f"Skill {spec.name!r} declares risk_level {spec.risk_level.value} "
                "which requires approval and cannot auto-execute"
            )
        await emit_event(
            RunEventType.NODE_STARTED,
            {"skill": spec.name, "version": spec.version},
        )

        detection = await self._locate_node(mcp_session, reasoner, session, spec, emit_event)
        sensor_rag = await self._query_node_sensor_rag(
            mcp_session, session, spec, question, emit_event
        )
        node_sensor = sensor_rag.sensor if sensor_rag is not None else None

        visual_hit, has_exemplar, n_conditions, conditions_hold = _extract_node_evidence(
            spec, detection, node_sensor
        )
        verdict = decide_verdict(
            visual_hit=visual_hit,
            has_exemplar=has_exemplar,
            n_conditions=n_conditions,
            conditions_hold=conditions_hold,
        )
        await emit_event(
            RunEventType.NODE_FINISHED,
            _node_finished_payload(
                spec,
                verdict,
                detection,
                visual_hit=visual_hit,
                has_exemplar=has_exemplar,
                n_conditions=n_conditions,
                conditions_hold=conditions_hold,
            ),
        )
        return _NodeOutcome(verdict=verdict, detection=detection, sensor_rag=sensor_rag)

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

        try:
            async with pin_reasoner(self._reasoner) as reasoner:
                session = self._repo.get_session(session_id)
                ordered_skills = self._select_skill_dag(session.process_type, question)
                await _emit(RunEventType.SKILLS_SELECTED, _skills_selected_payload(ordered_skills))

                tally = _InspectionTally()
                async with self._open_session(None, reasoner) as mcp_session:
                    for skill in ordered_skills:
                        outcome = await self._run_skill_node(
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
            {"mode": "distill", "session_id": str(session_id), "defect_name": defect_name},
        )

        try:
            async with pin_reasoner(self._reasoner) as reasoner:
                session = self._repo.get_session(session_id)
                skill_slug = slugify(defect_name)
                req_list = list(requires)
                approval = _PublishApproval(f"Publish skill {skill_slug}")
                elicitation_cb = self._publish_elicitation(_emit, approve, approval)

                async with self._open_session(elicitation_cb, reasoner) as mcp_session:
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
                            router_backend=self._client_name(reasoner),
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

                    existing_skill = self._existing_skill(skill_slug)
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
                    body = await reasoner.describe_defect(
                        defect_name, description, sr_result.sensor
                    )
                    approval.summary = f"Publish skill {skill_slug} v{spec.version}"
                    publish_result = await self._publish_skill(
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
        except (Exception, asyncio.CancelledError) as exc:
            await _emit(
                RunEventType.ERROR,
                {"error_type": type(exc).__name__, "message": str(exc) or type(exc).__name__},
            )
            raise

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
        try:
            async with pin_reasoner(self._reasoner) as reasoner:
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
                approval = _PublishApproval(f"{title} · {note}" if note else title)
                elicitation_cb = self._publish_elicitation(_emit, approve, approval)
                async with self._open_session(elicitation_cb, reasoner) as mcp_session:
                    _current_spec, current_body = parse_skill_md(current.body_md)
                    publish_result = await self._publish_skill(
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
        except (Exception, asyncio.CancelledError) as exc:
            await _emit(
                RunEventType.ERROR,
                {"error_type": type(exc).__name__, "message": str(exc) or type(exc).__name__},
            )
            raise

    # --- publish steps shared by distill and revise_skill --------------------------------

    def _existing_skill(self, name: str) -> Skill | None:
        try:
            return self._repo.get_skill(name)
        except NotFoundError:
            return None

    def _publish_elicitation(
        self,
        emit_event: Callable[[RunEventType, dict[str, Any]], Awaitable[None]],
        approve: Approve,
        approval: _PublishApproval,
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

        return self._make_elicitation_callback(
            emit_event=emit_event, approve=approve, build_request=_build_publish_request
        )

    async def _publish_skill(
        self,
        mcp_session: ClientSession,
        *,
        spec: SkillSpec,
        body: str,
        defect_name: str,
        previous: Skill | None,
        session_id: UUID | None,
        approval: _PublishApproval,
        emit_event: Callable[[RunEventType, dict[str, Any]], Awaitable[None]],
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
        raw_pub = await self._call_tool(
            mcp_session, "distill_and_publish_skill", arguments, emit_event=emit_event
        )
        publish_result = PublishResult.model_validate(raw_pub)
        if publish_result.published and publish_result.skill is not None:
            await emit_event(
                RunEventType.SKILL_PUBLISHED,
                publish_result.skill.model_dump(mode="json"),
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
                emit_event=_emit, approve=approve, build_request=_build_ticket_request
            )

            async with self._open_session(elicitation_cb, self._reasoner) as mcp_session:
                raw_ticket = await self._call_tool(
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
        except (Exception, asyncio.CancelledError) as exc:
            await _emit(
                RunEventType.ERROR,
                {"error_type": type(exc).__name__, "message": str(exc) or type(exc).__name__},
            )
            raise
