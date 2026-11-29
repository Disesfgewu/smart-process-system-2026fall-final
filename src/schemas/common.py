"""Shared frozen base model, constants, enums, and BBox value object."""

from __future__ import annotations

from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

TEXT_DIM = 1536
IMAGE_DIM = 768

# Which evidence triggered a visual hit: the locate tool or the VLM re-check.
VisualHitSource = Literal["locate", "vlm"]

SKILL_NAME_PATTERN = r"^[a-z0-9]+(-[a-z0-9]+)*$"
SEMVER_PATTERN = r"^(?:0|[1-9][0-9]{0,5})\.(?:0|[1-9][0-9]{0,5})\.(?:0|[1-9][0-9]{0,5})$"


class _FrozenModel(BaseModel):
    """Single immutable Pydantic base model shared across entities, schemas, and DTOs."""

    model_config = ConfigDict(frozen=True)


class RiskLevel(StrEnum):
    L0 = "L0"
    L1 = "L1"
    L2 = "L2"
    L3 = "L3"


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


class SessionStatus(StrEnum):
    PENDING = "pending"
    GOOD = "good"
    DEFECT = "defect"


class SliceRole(StrEnum):
    REFERENCE = "reference"
    TEACHING = "teaching"
    HOLDOUT = "holdout"


class ApprovalKind(StrEnum):
    PUBLISH_SKILL = "publish_skill"
    MAINTENANCE_TICKET = "maintenance_ticket"


class SampleSplit(StrEnum):
    """Catalog split: LOCO train (good only), and the fixed dev/holdout halves of test."""

    TRAIN = "train"
    DEV = "dev"
    HOLDOUT = "holdout"


class SampleLabel(StrEnum):
    GOOD = "good"
    DEFECT = "defect"


class AnomalyKind(StrEnum):
    NONE = "none"
    LOGICAL = "logical"
    STRUCTURAL = "structural"


class BatchStrategy(StrEnum):
    PATCHCORE = "patchcore"
    VLM = "vlm"
    PATCHCORE_VLM = "patchcore+vlm"
    WINCLIP = "winclip"


class TrainRole(StrEnum):
    """Role of a train/good image: one-class calibration set, or the reference pool."""

    CALIBRATION = "calibration"
    REFERENCE = "reference"


class ReferencePolicy(StrEnum):
    """Which good image the VLM sees as its reference."""

    FIXED = "fixed"
    NEAREST = "nearest"


class DecisionPolicy(StrEnum):
    """How an answer becomes a defect call: the raw rule, or a calibrated threshold.

    For the VLM, raw is its own boolean (with the minimum confidence); for a local scorer
    (PatchCore, WinCLIP), raw is its fixed threshold. Calibrated thresholds the anomaly score
    with a one-class calibration on the calibration set.
    """

    RAW = "raw"
    CALIBRATED = "calibrated"


class CalibrationMethod(StrEnum):
    GOOD_MAX = "good_max"


class BatchStatus(StrEnum):
    RUNNING = "running"
    COMPLETED = "completed"
    CANCELLED = "cancelled"
    FAILED = "failed"


class BatchItemStatus(StrEnum):
    SCORED = "scored"
    UNPARSED = "unparsed"
    UNSCORED = "unscored"
    ERROR = "error"


class BatchEventType(StrEnum):
    STARTED = "started"
    PROGRESS = "progress"
    ITEM = "item"
    FINISHED = "finished"


class TrainingEventType(StrEnum):
    STARTED = "started"
    PROGRESS = "progress"
    CANDIDATE = "candidate"
    ROUND = "round"
    HOLDOUT = "holdout"
    FINISHED = "finished"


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
