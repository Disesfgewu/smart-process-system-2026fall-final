"""Inspection, telemetry summary, locate, event, approval, and slice schemas."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import UUID

from pydantic import field_validator, model_validator

from src.schemas.common import (
    ApprovalKind,
    BBox,
    Metric,
    RiskLevel,
    RunEventType,
    SessionStatus,
    SliceRole,
    _FrozenModel,
)
from src.schemas.skill import SkillAuditReport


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


class LocateResult(_FrozenModel):
    bbox: BBox | None
    score: float
    overlay_uri: str | None
    matched: bool


class ApprovalRequest(_FrozenModel):
    approval_id: UUID
    kind: ApprovalKind
    tool: str
    risk_level: RiskLevel
    summary: str
    report: SkillAuditReport | None = None
    rule_md: str | None = None
    previous_md: str | None = None


class RunEvent(_FrozenModel):
    run_id: UUID
    seq: int
    type: RunEventType
    payload: dict[str, Any]
    ts: datetime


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
