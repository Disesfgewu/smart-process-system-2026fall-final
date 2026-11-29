"""Skill DAG expansion and execution of one skill node (locate, re-check, sensor/RAG, verdict)."""

from __future__ import annotations

from mcp import ClientSession

from src.core.config import Settings
from src.core.errors import NotFoundError, SafetyError
from src.db.models import InspectionSession, SensorRagResult, Skill
from src.db.repos import Repositories
from src.schemas.common import RunEventType
from src.schemas.inspection import LocateResult
from src.schemas.skill import SkillSpec
from src.services.embedding.base import Embedder
from src.services.inspection._mcp_client import _extract_node_evidence
from src.services.inspection.harness.client import EmitEvent, McpToolClient
from src.services.inspection.harness.events import node_finished_payload
from src.services.inspection.harness.recheck import VisualRecheck
from src.services.inspection.harness.verdict import NodeOutcome, decide_verdict
from src.services.llm.reasoner import Reasoner
from src.services.safety import requires_approval
from src.services.skills import toposort

DEFAULT_TOP_K = 3
_DEFAULT_VISUAL_THRESHOLD = 0.6
_SKILL_SEARCH_TOP_K = 50
_MAX_SKILLS_PER_RUN = 3


def select_skill_dag(
    embedder: Embedder,
    repo: Repositories,
    process_type: str,
    question: str,
) -> list[Skill]:
    """Select up to 3 process-compatible skills and expand transitive requires via toposort."""
    query_emb = embedder.embed_text(question, role="query")
    candidates = repo.search_skills(query_emb, top_k=_SKILL_SEARCH_TOP_K)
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
            loaded = repo.get_skill(name)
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


class SkillNodeRunner:
    """Executes one skill node of an inspection run over an open MCP session."""

    def __init__(self, settings: Settings, client: McpToolClient, recheck: VisualRecheck) -> None:
        self._settings = settings
        self._client = client
        self._recheck = recheck

    def _locate_backend_name(self, process_type: str) -> str:
        """Name of the vision backend the MCP server resolves for process_type (same Settings)."""
        cfg = self._settings
        return cfg.vision_backend_by_process.get(process_type, cfg.vision_backend)

    async def _locate(
        self,
        mcp_session: ClientSession,
        reasoner: Reasoner,
        session: InspectionSession,
        spec: SkillSpec,
        emit_event: EmitEvent,
    ) -> LocateResult | None:
        """Run oneshot_visual_locate (plus optional VLM re-check) for a skill with an exemplar."""
        if spec.exemplar_id is None:
            return None
        threshold = spec.threshold if spec.threshold is not None else _DEFAULT_VISUAL_THRESHOLD
        raw_locate = await self._client.call_tool(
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
        return await self._recheck.apply(reasoner, session, spec, detection)

    async def _query_sensor_rag(
        self,
        mcp_session: ClientSession,
        session: InspectionSession,
        spec: SkillSpec,
        question: str,
        emit_event: EmitEvent,
    ) -> SensorRagResult | None:
        """Run query_sensor_and_rag when the skill has a RAG query or sensor conditions."""
        has_rag_query = spec.rag_query is not None and spec.rag_query.strip() != ""
        if not (has_rag_query or spec.sensor_conditions):
            return None
        query_text = spec.rag_query if has_rag_query and spec.rag_query else question
        raw_sr = await self._client.call_tool(
            mcp_session,
            "query_sensor_and_rag",
            {
                "session_id": str(session.session_id),
                "query_text": query_text,
                "top_k": DEFAULT_TOP_K,
            },
            emit_event=emit_event,
        )
        return SensorRagResult.model_validate(raw_sr)

    async def run(
        self,
        mcp_session: ClientSession,
        reasoner: Reasoner,
        session: InspectionSession,
        spec: SkillSpec,
        question: str,
        emit_event: EmitEvent,
    ) -> NodeOutcome:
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

        detection = await self._locate(mcp_session, reasoner, session, spec, emit_event)
        sensor_rag = await self._query_sensor_rag(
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
            node_finished_payload(
                spec,
                verdict,
                detection,
                visual_hit=visual_hit,
                has_exemplar=has_exemplar,
                n_conditions=n_conditions,
                conditions_hold=conditions_hold,
            ),
        )
        return NodeOutcome(verdict=verdict, detection=detection, sensor_rag=sensor_rag)
