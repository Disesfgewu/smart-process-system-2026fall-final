"""MCP tool ``distill_and_publish_skill``: audit, L2 approval, and SKILL.md publication."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from mcp.server.fastmcp import Context, FastMCP

from src.api.mcp.audit import current_audit
from src.api.mcp.server.common import (
    ToolDeps,
    _elicit_approval,
    _mark_approved,
    _parse_uuid,
    logger,
)
from src.core.config import Settings, storage_path, storage_uri, write_atomic
from src.core.errors import EvoSkillError, NotFoundError, ValidationError
from src.db.models import PublishResult
from src.db.models.skill import Skill
from src.db.repos import Repositories
from src.schemas.common import RiskLevel
from src.schemas.skill import SkillAuditReport, SkillSpec
from src.services.safety import max_risk, requires_approval, risk_of
from src.services.skills.audit import audit, review
from src.services.skills.compaction import compact
from src.services.skills.graph import toposort
from src.services.skills.parser import (
    parse_skill_md,
    render_skill_md,
    skill_uri,
    slugify,
    version_key,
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


def _rejection_reason(effective_risk: RiskLevel, report: SkillAuditReport) -> str:
    finding_rules = ", ".join(sorted({finding.rule for finding in report.findings}))
    if finding_rules:
        return f"Rejected by safety audit ({effective_risk.value}): {finding_rules}"
    return f"Rejected by safety policy ({effective_risk.value})"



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



def register(server: FastMCP, deps: ToolDeps) -> None:
    """Register ``distill_and_publish_skill`` on the server."""
    settings, repo, embedder = deps.settings, deps.repo, deps.embedder
    publish_lock = deps.publish_lock

    @server.tool()
    @deps.audited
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
