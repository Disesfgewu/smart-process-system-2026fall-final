"""Inspection, telemetry summary, locate, event, approval, and slice schemas."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import UUID

from pydantic import Field, StrictBool, StrictStr, field_validator, model_validator

from src.schemas.common import (
    ApprovalKind,
    BBox,
    DecisionPolicy,
    Metric,
    ReferencePolicy,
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


VLM_REASON_MAX_CHARS = 500


class VisualCheckRequest(_FrozenModel):
    """Inputs for a multimodal check of one image against a checklist.

    ``exemplar_path`` is the engineer's defect crop; None for the generic checklist (no
    skill, no exemplar), whose prompt then never mentions an exemplar.
    """

    query_path: Path
    exemplar_path: Path | None = None
    reference_path: Path | None = None
    skill_name: str
    checklist: str


class VisualCheckResult(_FrozenModel):
    """The single validated form of an untrusted multimodal verdict {defect, confidence, reason}.

    Used by the harness re-check and the VLM benchmark alike (``parse_vlm_response`` returns
    it). Types are strict (no bool-as-number, no string-as-bool) and ``reason`` is stripped
    and truncated to ``VLM_REASON_MAX_CHARS``.
    """

    defect: StrictBool
    confidence: float = Field(ge=0.0, le=1.0, allow_inf_nan=False, strict=True)
    reason: StrictStr = Field(max_length=VLM_REASON_MAX_CHARS)
    backend: str = "vlm"

    @field_validator("reason", mode="before")
    @classmethod
    def _truncate_reason(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip()[:VLM_REASON_MAX_CHARS]
        return value

    @property
    def anomaly_score(self) -> float:
        """Defect-ness in [0, 1]: the confidence when judged defect, else 1 - confidence."""
        return self.confidence if self.defect else 1.0 - self.confidence


class ReferenceMatch(_FrozenModel):
    """The good image a VLM re-check is shown: the ``nearest`` reference-pool image.

    The locate tool picks it in the dataset category the session's process maps to;
    ``reference_id`` is that pool's identity exactly as a batch's calibration scope names it.
    """

    policy: ReferencePolicy = ReferencePolicy.NEAREST
    dataset: str
    category: str
    sample_id: str
    image_uri: str
    reference_id: str
    similarity: float


class VisualCheckDecision(_FrozenModel):
    """How the VLM re-check answer became a call: rule, threshold, calibration, reference."""

    policy: DecisionPolicy
    threshold: float
    calibration_id: UUID | None = None
    reference_policy: ReferencePolicy
    reference_sample_id: str | None = None


class LocateResult(_FrozenModel):
    """Visual evidence of one skill node.

    ``bbox``/``score``/``overlay_uri``/``matched`` come from the MCP locate tool, and
    ``reference`` too when the process maps to an indexed dataset category (older servers
    never send it); the harness enriches ``threshold``, ``backend``, ``visual_check``,
    ``visual_check_hit`` and ``visual_decision``.
    """

    bbox: BBox | None
    score: float
    overlay_uri: str | None
    matched: bool
    reference: ReferenceMatch | None = None
    threshold: float | None = None
    backend: str | None = None
    visual_check: VisualCheckResult | None = None
    visual_check_hit: bool = False
    visual_decision: VisualCheckDecision | None = None

    @property
    def visual_hit(self) -> bool:
        """Node-level visual hit: locate matched or the VLM re-check confirmed a defect."""
        return self.matched or self.visual_check_hit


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
