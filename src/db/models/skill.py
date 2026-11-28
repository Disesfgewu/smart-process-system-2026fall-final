"""Skill entity (`skill_registry` table) and the publish result that carries it."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from src.schemas.common import _FrozenModel
from src.schemas.skill import SkillAuditReport, SkillSpec


class Skill(_FrozenModel):
    skill_id: UUID
    spec: SkillSpec
    mcp_uri: str
    body_md: str
    cp_score: float
    created_at: datetime


class PublishResult(_FrozenModel):
    published: bool
    skill: Skill | None
    report: SkillAuditReport
    reason: str | None = None
