"""FastMCP streamable-HTTP server exposing EvoSkill tools and skill:// resources."""

from __future__ import annotations

import asyncio
import json
import logging
import math
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse
from uuid import UUID, uuid4

from mcp.server.elicitation import (
    AcceptedElicitation,
    CancelledElicitation,
    DeclinedElicitation,
)
from mcp.server.fastmcp import Context, FastMCP
from pydantic import BaseModel, Field

from src.api.mcp.audit import current_audit, make_audited_tool_boundary, mcp_resource_boundary
from src.core.config import Settings, storage_path, storage_uri, write_atomic
from src.core.errors import EvoSkillError, NotFoundError, SafetyError, ValidationError
from src.db.models import PublishResult, SensorRagResult
from src.db.models.detection import Detection
from src.db.models.session import InspectionSession
from src.db.models.skill import Skill
from src.db.repos import Repositories
from src.schemas.common import RiskLevel, SessionStatus
from src.schemas.inspection import LocateResult
from src.schemas.skill import SkillAuditReport, SkillSpec, TicketResult
from src.services.embedding.base import Embedder
from src.services.safety import max_risk, requires_approval, risk_of
from src.services.sensors import summarize
from src.services.skills.audit import audit, review
from src.services.skills.compaction import compact
from src.services.skills.graph import toposort
from src.services.skills.parser import (
    parse_skill_md,
    parse_skill_uri,
    render_skill_md,
    skill_uri,
    slugify,
    version_key,
)
from src.services.vision.base import draw_overlay
from src.services.vision.registry import VisionRegistry

logger = logging.getLogger(__name__)

SKILL_RESOURCE_TEMPLATE = "skill://machining/{name}/SKILL.md"
MAX_VISUAL_REFERENCES = 16


class _ApprovalDecision(BaseModel):
    """Pydantic schema required by FastMCP Context.elicit for L2 action approval."""

    approved: bool = Field(
        description="Set true to approve this L2 action, or false to reject.",
    )


def _check_publish_preconditions(
    repo: Repositories,
    spec: SkillSpec,
    defect_name: str,
    exemplar_id: str,
    requires: list[str],
) -> None:
    """Single implementation of every publish precondition; run before and after approval.

    Raises ValidationError / NotFoundError when the draft cannot be published against the
    current registry state (name/exemplar/requires mismatch, unpublished or cross-process
    dependencies, dependency cycle, process change for an existing name, non-increasing version).
    """
    expected_slug = slugify(defect_name)
    if spec.name != expected_slug:
        raise ValidationError(
            f"Skill spec.name {spec.name!r} does not match defect_name slug {expected_slug!r}"
        )

    ex_uuid = _parse_uuid(exemplar_id, "exemplar_id")
    if spec.exemplar_id != ex_uuid:
        raise ValidationError(
            f"Skill spec.exemplar_id {spec.exemplar_id!r} does not match {ex_uuid!r}"
        )
    repo.get_exemplar(ex_uuid)

    if list(spec.requires) != requires:
        raise ValidationError(
            f"Skill spec.requires {spec.requires!r} does not match requires {requires!r}"
        )

    registry: dict[str, SkillSpec | None] = {}

    def _published(name: str) -> SkillSpec | None:
        if name not in registry:
            try:
                registry[name] = repo.get_skill(name).spec
            except NotFoundError:
                registry[name] = None
        return registry[name]

    for dep in requires:
        if _published(dep) is None:
            raise ValidationError(f"Required skill is not published: {dep!r}")

    existing = _published(spec.name)
    if existing is not None:
        if existing.process_type != spec.process_type:
            raise ValidationError(
                f"Skill {spec.name!r} is published for process_type "
                f"{existing.process_type!r}; a new version cannot change it to "
                f"{spec.process_type!r}"
            )
        if version_key(spec.version) <= version_key(existing.version):
            raise ValidationError(
                f"Skill {spec.name!r} version {spec.version!r} must be higher than "
                f"current version {existing.version!r}"
            )

    def _lookup(name: str) -> SkillSpec | None:
        return spec if name == spec.name else _published(name)

    for node in toposort([spec.name], _lookup):
        if node.name != spec.name and node.process_type not in (None, spec.process_type):
            raise ValidationError(
                f"Skill {spec.name!r} (process_type {spec.process_type!r}) cannot depend on "
                f"{node.name!r} (process_type {node.process_type!r})"
            )


def _audit_published_text(report: SkillAuditReport, published_md: str) -> SkillAuditReport:
    """Re-run the security audit on the compacted text that would actually be published."""
    seen = {(finding.rule, finding.excerpt) for finding in report.findings}
    extra = [f for f in audit(published_md) if (f.rule, f.excerpt) not in seen]
    if not extra:
        return report
    return report.model_copy(
        update={"findings": [*report.findings, *extra], "risk_level": RiskLevel.L3}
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


def _parse_mcp_url(mcp_url: str) -> tuple[str, int, str]:
    parsed = urlparse(mcp_url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValidationError(f"Invalid mcp_url: {mcp_url!r}")
    port = parsed.port if parsed.port is not None else (443 if parsed.scheme == "https" else 80)
    path = parsed.path if parsed.path else "/mcp"
    return parsed.hostname, port, path


def _rejection_reason(effective_risk: RiskLevel, report: SkillAuditReport) -> str:
    finding_rules = ", ".join(sorted({finding.rule for finding in report.findings}))
    if finding_rules:
        return f"Rejected by safety audit ({effective_risk.value}): {finding_rules}"
    return f"Rejected by safety policy ({effective_risk.value})"


def _mark_approved(approved: bool) -> None:
    """Record the approval outcome on the current tool call's audit row, if audited."""
    audit_state = current_audit()
    if audit_state is not None:
        audit_state.approved = approved


def _write_skill_mirror(skill: Skill, settings: Settings) -> None:
    """Mirror a published SKILL.md under storage (the database copy stays authoritative)."""
    try:
        skill_file_path = storage_path(
            storage_uri(f"skills/{skill.spec.name}/SKILL.md"),
            settings,
        )
        write_atomic(skill_file_path, skill.body_md.encode("utf-8"))
    except (EvoSkillError, OSError) as exc:
        logger.error(
            "Failed to write mirror SKILL.md for %s v%s: %s",
            skill.spec.name,
            skill.spec.version,
            exc,
        )


def _format_approval_message(
    spec: SkillSpec,
    report: SkillAuditReport,
    skill_md: str,
) -> str:
    report_json = json.dumps(report.model_dump(mode="json"), ensure_ascii=False)
    return (
        f"Approval required to publish skill {spec.name!r} v{spec.version}.\n"
        f"Audit report: {report_json}\n\n"
        f"SKILL.md:\n{skill_md}"
    )


def _format_ticket_approval_message(
    session: InspectionSession,
    summary: str,
) -> str:
    return (
        f"Approval required to open maintenance ticket for session "
        f"{session.asset_code} ({session.session_id}).\n"
        f"Summary: {summary}"
    )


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


def _collect_reference_images(
    repo: Repositories,
    settings: Settings,
    process_type: str,
    *,
    limit: int = MAX_VISUAL_REFERENCES,
) -> tuple[Path, ...]:
    good_sessions = [
        sess
        for sess in repo.list_sessions()
        if sess.process_type == process_type and sess.status == SessionStatus.GOOD
    ]
    good_sessions.sort(key=lambda sess: (sess.created_at, str(sess.session_id)))
    return tuple(storage_path(sess.image_uri, settings) for sess in good_sessions[:limit])


def build_server(
    settings: Settings,
    repo: Repositories,
    embedder: Embedder,
    vision: VisionRegistry | None = None,
) -> FastMCP:
    """Create and configure the EvoSkill FastMCP server with injected dependencies."""
    host, port, streamable_http_path = _parse_mcp_url(settings.mcp_url)
    server = FastMCP(
        name="evoskill",
        host=host,
        port=port,
        log_level=settings.log_level,
        streamable_http_path=streamable_http_path,
    )
    storage_root = settings.storage_dir.resolve()
    publish_lock = asyncio.Lock()
    vision_registry = vision if vision is not None else VisionRegistry(settings)
    _audited_tool_boundary = make_audited_tool_boundary(server, repo, settings)

    @server.tool()
    @_audited_tool_boundary
    async def oneshot_visual_locate(
        query_uri: str,
        exemplar_id: str,
        threshold: float = 0.6,
    ) -> dict[str, Any]:
        """Locate a few-shot defect exemplar inside a query image."""
        _assert_auto_executable("oneshot_visual_locate")
        if not math.isfinite(threshold):
            raise ValidationError(f"threshold must be finite, got {threshold!r}")

        ex_uuid = _parse_uuid(exemplar_id, "exemplar_id")
        query_path = storage_path(query_uri, settings)
        exemplar = repo.get_exemplar(ex_uuid)
        exemplar_path = storage_path(exemplar.crop_uri, settings)

        canonical_query_uri = storage_uri(query_path.relative_to(storage_root).as_posix())
        session = repo.find_session_by_image_uri(canonical_query_uri)
        if session is not None:
            process_type: str | None = session.process_type
            references = _collect_reference_images(repo, settings, session.process_type)
        else:
            process_type = None
            references = ()

        backend = vision_registry.resolve(process_type)
        t0 = time.perf_counter()
        bbox, score = backend.locate(
            query_path,
            exemplar_path,
            threshold,
            references=references,
        )
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        logger.info(
            "oneshot_visual_locate asset=%s process=%s backend=%s n_refs=%d score=%.4f "
            "matched=%s elapsed_ms=%.1f",
            session.asset_code if session is not None else "untracked",
            process_type or "default",
            type(backend).__name__,
            len(references),
            score,
            bbox is not None,
            elapsed_ms,
        )
        if bbox is None:
            return LocateResult(
                bbox=None,
                score=score,
                overlay_uri=None,
                matched=False,
            ).model_dump(mode="json")

        overlay_uri: str | None = None

        if session is not None:
            det_id = uuid4()
            overlay_uri = storage_uri(f"overlays/{det_id}.png")
            overlay_path = storage_path(overlay_uri, settings)
            draw_overlay(query_path, bbox, score, overlay_path)
            try:
                visual_emb = embedder.embed_image(query_path)
                detection = Detection(
                    det_id=det_id,
                    session_id=session.session_id,
                    exemplar_id=exemplar.exemplar_id,
                    bbox=bbox,
                    score=score,
                    overlay_uri=overlay_uri,
                    created_at=datetime.now(UTC),
                )
                repo.add_detection(detection, visual_emb)
            except Exception:
                overlay_path.unlink(missing_ok=True)
                raise

        return LocateResult(
            bbox=bbox,
            score=score,
            overlay_uri=overlay_uri,
            matched=True,
        ).model_dump(mode="json")

    @server.tool()
    @_audited_tool_boundary
    async def query_sensor_and_rag(
        session_id: str,
        query_text: str,
        top_k: int = 3,
    ) -> dict[str, Any]:
        """Summarize session sensor telemetry against reference bounds and search RAG chunks."""
        _assert_auto_executable("query_sensor_and_rag")
        if top_k < 0:
            raise ValidationError("top_k must be non-negative")

        sid = _parse_uuid(session_id, "session_id")
        session = repo.get_session(sid)
        readings = repo.list_readings(session.session_id)
        ranges = repo.reference_ranges(session.process_type)
        summary = summarize(session.session_id, readings, ranges)

        if top_k == 0:
            hits = []
        else:
            query_emb = embedder.embed_text(query_text, role="query")
            hits = repo.search_chunks(query_emb, top_k=top_k, query_text=query_text)

        return SensorRagResult(sensor=summary, hits=hits).model_dump(mode="json")

    @server.tool()
    @_audited_tool_boundary
    async def distill_and_publish_skill(
        defect_name: str,
        exemplar_id: str,
        rule_md: str,
        requires: tuple[str, ...] = (),
        session_id: str | None = None,
        ctx: Context | None = None,
    ) -> dict[str, Any]:
        """Audit, obtain L2 approval via MCP elicitation, and publish a SKILL.md document.

        ``session_id`` (optional) only attributes the audit row to an inspection session.
        """
        audit_state = current_audit()
        if session_id is not None:
            repo.get_session(_parse_uuid(session_id, "session_id"))
        spec, body = parse_skill_md(rule_md)
        if audit_state is not None:
            audit_state.risk_level = max_risk(audit_state.risk_level, spec.risk_level)

        req_list = list(requires)
        _check_publish_preconditions(repo, spec, defect_name, exemplar_id, req_list)

        compacted_md = render_skill_md(spec, compact(body))
        report = _audit_published_text(review(rule_md), compacted_md)
        effective_risk = max_risk(
            max_risk(risk_of("distill_and_publish_skill"), report.risk_level),
            spec.risk_level,
        )
        if audit_state is not None:
            audit_state.risk_level = effective_risk

        if effective_risk == RiskLevel.L3 or report.findings:
            reason = _rejection_reason(effective_risk, report)
            logger.warning("Skill %s v%s rejected: %s", spec.name, spec.version, reason)
            _mark_approved(False)
            return PublishResult(
                published=False,
                skill=None,
                report=report,
                reason=reason,
            ).model_dump(mode="json")

        if requires_approval(effective_risk):
            message = _format_approval_message(spec, report, compacted_md)
            approved, decline_reason = await _elicit_approval(
                ctx,
                message,
                label=f"skill {spec.name} v{spec.version}",
            )
            if not approved:
                _mark_approved(False)
                return PublishResult(
                    published=False,
                    skill=None,
                    report=report,
                    reason=decline_reason,
                ).model_dump(mode="json")

        async with publish_lock:
            # The registry may have changed while waiting for approval: re-run every check.
            _check_publish_preconditions(repo, spec, defect_name, exemplar_id, req_list)
            _mark_approved(True)
            compacted_spec, _ = parse_skill_md(compacted_md)
            skill = Skill(
                skill_id=uuid4(),
                spec=compacted_spec,
                mcp_uri=skill_uri(compacted_spec.name),
                body_md=compacted_md,
                cp_score=report.cp_score,
                created_at=datetime.now(UTC),
            )
            desc_emb = embedder.embed_text(skill.spec.description, role="document")

            planned_payload = PublishResult(
                published=True,
                skill=skill,
                report=report,
                reason=None,
            ).model_dump(mode="json")
            if audit_state is not None:
                audit_state.flush_before_commit(planned_payload)

            published_skill = repo.publish_skill(skill, desc_emb)
            _write_skill_mirror(published_skill, settings)

        logger.info(
            "Published skill %s v%s (cp_score=%.2f)",
            published_skill.spec.name,
            published_skill.spec.version,
            published_skill.cp_score,
        )
        return PublishResult(
            published=True,
            skill=published_skill,
            report=report,
            reason=None,
        ).model_dump(mode="json")

    @server.tool()
    @_audited_tool_boundary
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

    @server.resource(
        SKILL_RESOURCE_TEMPLATE,
        name="machining-skill",
        description="Read the latest published SKILL.md document for a machining skill.",
        mime_type="text/markdown",
    )
    @mcp_resource_boundary
    def read_skill_resource(name: str) -> str:
        canonical_uri = skill_uri(name)
        skill_name = parse_skill_uri(canonical_uri)
        return repo.get_skill(skill_name).body_md

    return server
