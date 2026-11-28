"""Factories for constructing Skill entities and drafting SkillSpec from telemetry."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime
from uuid import UUID, uuid4

import pydantic

from src.core.errors import ValidationError
from src.db.models.skill import Skill
from src.schemas.common import Comparator, RiskLevel
from src.schemas.inspection import SensorSummary
from src.schemas.skill import SensorCondition, SkillSpec
from src.services.skills.compaction import cp_score
from src.services.skills.parser import render_skill_md, skill_uri, slugify


def make_skill(
    spec: SkillSpec,
    body: str,
    *,
    created_at: datetime | None = None,
) -> Skill:
    """Build a Skill entity from (spec, body) with rendered SKILL.md, URI, and CP score."""
    full_md = render_skill_md(spec, body)
    return Skill(
        skill_id=uuid4(),
        spec=spec,
        mcp_uri=skill_uri(spec.name),
        body_md=full_md,
        cp_score=cp_score(spec, full_md),
        created_at=created_at if created_at is not None else datetime.now(UTC),
    )


def draft_skill(
    defect_name: str,
    description: str,
    exemplar_id: UUID | None,
    summary: SensorSummary,
    requires: Sequence[str] = (),
    process_type: str | None = None,
    version: str = "1.0.0",
) -> SkillSpec:
    """Draft a SkillSpec from a defect description and anomalous sensor metrics."""
    slug = slugify(defect_name)

    conditions: list[SensorCondition] = []
    for item in summary.metrics:
        if not item.anomalous:
            continue
        if item.normal_high is not None and item.mean > item.normal_high:
            conditions.append(
                SensorCondition(
                    metric=item.metric,
                    op=Comparator.GT,
                    value=(item.normal_high + item.mean) / 2.0,
                )
            )
        elif item.normal_low is not None and item.mean < item.normal_low:
            conditions.append(
                SensorCondition(
                    metric=item.metric,
                    op=Comparator.LT,
                    value=(item.normal_low + item.mean) / 2.0,
                )
            )

    try:
        return SkillSpec(
            name=slug,
            description=description,
            version=version,
            requires=list(requires),
            risk_level=RiskLevel.L0,
            process_type=process_type,
            exemplar_id=exemplar_id,
            threshold=0.6,
            sensor_conditions=conditions,
            rag_query=description,
        )
    except pydantic.ValidationError as exc:
        raise ValidationError(f"Invalid drafted SkillSpec: {exc}") from exc
