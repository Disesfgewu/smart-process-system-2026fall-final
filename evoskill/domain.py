"""Single source of truth for all EvoSkill-MCP domain types."""

from __future__ import annotations

import re
from datetime import datetime
from enum import StrEnum
from pathlib import Path
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

SKILL_NAME_PATTERN = r"^[a-z0-9]+(-[a-z0-9]+)*$"
SEMVER_PATTERN = r"^(?:0|[1-9][0-9]{0,5})\.(?:0|[1-9][0-9]{0,5})\.(?:0|[1-9][0-9]{0,5})$"
_SKILL_NAME_RE = re.compile(SKILL_NAME_PATTERN)


class _FrozenModel(BaseModel):
    model_config = ConfigDict(frozen=True)


class RiskLevel(StrEnum):
    L0 = "L0"
    L1 = "L1"
    L2 = "L2"
    L3 = "L3"


class SessionStatus(StrEnum):
    PENDING = "pending"
    GOOD = "good"
    DEFECT = "defect"


class Verdict(StrEnum):
    INCONCLUSIVE = "inconclusive"
    NOT_DETECTED = "not_detected"
    SUSPECTED = "suspected"
    DEFECT_CONFIRMED = "defect_confirmed"


class Metric(StrEnum):
    BED_TEMP_C = "bed_temp_c"
    FLOW_RATE_PCT = "flow_rate_pct"
    Z_OFFSET_MM = "z_offset_mm"
    SPINDLE_AMP = "spindle_amp"


class Comparator(StrEnum):
    GT = "gt"
    LT = "lt"


class RunEventType(StrEnum):
    RUN_STARTED = "run_started"
    SKILLS_SELECTED = "skills_selected"
    NODE_STARTED = "node_started"
    TOOL_CALL = "tool_call"
    TOOL_RESULT = "tool_result"
    NODE_FINISHED = "node_finished"
    APPROVAL_REQUIRED = "approval_required"
    APPROVAL_RESOLVED = "approval_resolved"
    SKILL_PUBLISHED = "skill_published"
    ANSWER = "answer"
    RUN_FINISHED = "run_finished"
    ERROR = "error"


class SliceRole(StrEnum):
    REFERENCE = "reference"
    TEACHING = "teaching"
    HOLDOUT = "holdout"


class ApprovalKind(StrEnum):
    PUBLISH_SKILL = "publish_skill"
    MAINTENANCE_TICKET = "maintenance_ticket"


class BBox(_FrozenModel):
    x1: int = Field(ge=0)
    y1: int = Field(ge=0)
    x2: int
    y2: int

    @model_validator(mode="after")
    def _validate_bounds(self) -> BBox:
        if self.x2 <= self.x1 or self.y2 <= self.y1:
            raise ValueError("BBox requires x2 > x1 and y2 > y1")
        return self


class InspectionSession(_FrozenModel):
    session_id: UUID
    asset_code: str
    process_type: str
    image_uri: str
    status: SessionStatus
    created_at: datetime


class SensorReading(_FrozenModel):
    reading_id: UUID
    session_id: UUID
    ts: datetime
    bed_temp_c: float | None = None
    flow_rate_pct: float | None = None
    z_offset_mm: float | None = None
    spindle_amp: float | None = None


class Exemplar(_FrozenModel):
    exemplar_id: UUID
    defect_name: str
    crop_uri: str
    created_at: datetime


class Detection(_FrozenModel):
    det_id: UUID
    session_id: UUID
    exemplar_id: UUID
    bbox: BBox
    score: float
    overlay_uri: str
    created_at: datetime


class RagChunk(_FrozenModel):
    chunk_id: UUID
    doc_title: str
    page_no: int
    content_text: str


class RagHit(_FrozenModel):
    chunk: RagChunk
    similarity: float


class SensorCondition(_FrozenModel):
    metric: Metric
    op: Comparator
    value: float


class MetricSummary(_FrozenModel):
    metric: Metric
    mean: float
    min: float
    max: float
    normal_low: float | None = None
    normal_high: float | None = None
    anomalous: bool


class SensorSummary(_FrozenModel):
    session_id: UUID
    n_readings: int
    metrics: list[MetricSummary]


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


class Skill(_FrozenModel):
    skill_id: UUID
    spec: SkillSpec
    mcp_uri: str
    body_md: str
    cp_score: float
    created_at: datetime


class AuditFinding(_FrozenModel):
    rule: str
    excerpt: str


class SkillAuditReport(_FrozenModel):
    risk_level: RiskLevel
    findings: list[AuditFinding]
    tokens_before: int
    tokens_after: int
    cp_score: float


class LocateResult(_FrozenModel):
    bbox: BBox | None
    score: float
    overlay_uri: str | None
    matched: bool


class SensorRagResult(_FrozenModel):
    sensor: SensorSummary
    hits: list[RagHit]


class PublishResult(_FrozenModel):
    published: bool
    skill: Skill | None
    report: SkillAuditReport
    reason: str | None = None


class ApprovalRequest(_FrozenModel):
    approval_id: UUID
    kind: ApprovalKind
    tool: str
    risk_level: RiskLevel
    summary: str
    report: SkillAuditReport | None = None
    rule_md: str | None = None
    previous_md: str | None = None


class TicketResult(_FrozenModel):
    opened: bool
    ticket_id: UUID | None = None
    reason: str | None = None


class AuditLog(_FrozenModel):
    audit_id: UUID
    session_id: UUID | None = None
    skill_id: UUID | None = None
    router_backend: str
    risk_level: RiskLevel
    approved: bool | None = None
    tool_trace: dict[str, Any]
    created_at: datetime


class RunEvent(_FrozenModel):
    run_id: UUID
    seq: int
    type: RunEventType
    payload: dict[str, Any]
    ts: datetime


class InspectionAnswer(_FrozenModel):
    session_id: UUID
    verdict: Verdict
    skill_names: list[str]
    detection: LocateResult | None = None
    sensor: SensorSummary | None = None
    citations: list[RagHit] = Field(default_factory=list)
    text: str


class SliceRecord(_FrozenModel):
    asset_code: str
    process_type: str
    image_path: Path
    flow_rate_pct: float | None = None
    truth: SessionStatus
    defect_name: str | None = None
    role: SliceRole
    teaching_bbox: BBox | None = None

    @field_validator("truth")
    @classmethod
    def _validate_truth(cls, value: SessionStatus) -> SessionStatus:
        if value not in (SessionStatus.GOOD, SessionStatus.DEFECT):
            raise ValueError("SliceRecord.truth must be SessionStatus.GOOD or SessionStatus.DEFECT")
        return value

    @model_validator(mode="after")
    def _validate_teaching_bbox(self) -> SliceRecord:
        if self.role != SliceRole.TEACHING and self.teaching_bbox is not None:
            raise ValueError("teaching_bbox is only allowed when role is SliceRole.TEACHING")
        return self
