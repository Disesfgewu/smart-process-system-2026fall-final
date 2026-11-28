"""Skill value objects, audit/ticket schemas, and frontmatter parsing."""

from __future__ import annotations

import re
from typing import Any
from uuid import UUID

import pydantic
import yaml
from pydantic import ConfigDict, Field, field_validator

from src.core.errors import ValidationError
from src.schemas.common import (
    SEMVER_PATTERN,
    SKILL_NAME_PATTERN,
    Comparator,
    Metric,
    RiskLevel,
    _FrozenModel,
)

_SKILL_NAME_RE = re.compile(SKILL_NAME_PATTERN)


class SensorCondition(_FrozenModel):
    metric: Metric
    op: Comparator
    value: float


class SkillSpec(_FrozenModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str = Field(pattern=SKILL_NAME_PATTERN)
    description: str = Field(min_length=1)
    version: str = Field(pattern=SEMVER_PATTERN)
    requires: list[str] = Field(default_factory=list)
    risk_level: RiskLevel
    process_type: str | None = None
    exemplar_id: UUID | None = None
    threshold: float | None = Field(default=None, ge=0.0, le=1.0)
    sensor_conditions: list[SensorCondition] = Field(default_factory=list)
    rag_query: str | None = None

    @field_validator("requires")
    @classmethod
    def _validate_requires(cls, value: list[str]) -> list[str]:
        for dep in value:
            if not _SKILL_NAME_RE.match(dep):
                raise ValueError(f"Invalid required skill name: {dep!r}")
        return value


class AuditFinding(_FrozenModel):
    rule: str
    excerpt: str


class SkillAuditReport(_FrozenModel):
    risk_level: RiskLevel
    findings: list[AuditFinding]
    tokens_before: int
    tokens_after: int
    cp_score: float


class TicketResult(_FrozenModel):
    opened: bool
    ticket_id: UUID | None = None
    reason: str | None = None


def split_frontmatter(text: str) -> tuple[str, str]:
    """Split a SKILL.md document into raw YAML frontmatter and markdown body."""
    if not isinstance(text, str):
        raise ValidationError("SKILL.md content must be a string")

    normalized = text.replace("\r\n", "\n")
    if not normalized.startswith("---\n"):
        raise ValidationError("SKILL.md must start with YAML frontmatter delimited by '---'")

    lines = normalized[4:].split("\n")
    closing_idx = next((idx for idx, line in enumerate(lines) if line.strip() == "---"), None)
    if closing_idx is None:
        raise ValidationError("SKILL.md frontmatter is missing closing '---'")

    return "\n".join(lines[:closing_idx]), "\n".join(lines[closing_idx + 1 :])


def parse_skill_md(text: str) -> tuple[SkillSpec, str]:
    """Parse a SKILL.md document into (SkillSpec, body_markdown)."""
    fm_text, body = split_frontmatter(text)

    try:
        raw = yaml.safe_load(fm_text)
    except yaml.YAMLError as exc:
        raise ValidationError(f"Invalid YAML in SKILL.md frontmatter: {exc}") from exc

    if not isinstance(raw, dict):
        raise ValidationError("SKILL.md frontmatter must be a YAML mapping")

    merged: dict[str, Any] = dict(raw)
    if "metadata" in merged:
        meta = merged.pop("metadata")
        if meta is not None:
            if not isinstance(meta, dict):
                raise ValidationError("SKILL.md frontmatter 'metadata' must be a mapping")
            for key, value in meta.items():
                if key in merged:
                    raise ValidationError(f"Duplicate frontmatter field: {key!r}")
                merged[key] = value

    try:
        spec = SkillSpec.model_validate(merged)
    except pydantic.ValidationError as exc:
        raise ValidationError(f"Invalid SKILL.md frontmatter: {exc}") from exc

    return spec, body
