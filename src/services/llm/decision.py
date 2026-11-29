"""DecisionRule (Strategy + Registry): how one VLM answer becomes a defect call.

``raw`` keeps the model's own boolean (defect and confidence >= vlm_min_confidence);
``calibrated`` thresholds the anomaly score with a one-class ``good_max`` calibration
(defect when ``anomaly_score > threshold``) and needs a calibration for its scope.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

from src.core.config import Settings
from src.core.errors import ValidationError
from src.db.models import CalibrationScope, ScoreCalibration
from src.schemas.common import DecisionPolicy, ReferencePolicy
from src.schemas.inspection import VisualCheckResult
from src.schemas.llm import ModelIdentity


class DecisionRule(Protocol):
    policy: DecisionPolicy

    @property
    def threshold(self) -> float: ...

    @property
    def calibration_id(self) -> UUID | None: ...

    def vlm_defect(self, check: VisualCheckResult) -> bool: ...


@dataclass(frozen=True)
class RawDecision:
    min_confidence: float
    policy: DecisionPolicy = DecisionPolicy.RAW

    @property
    def threshold(self) -> float:
        return self.min_confidence

    @property
    def calibration_id(self) -> UUID | None:
        return None

    def vlm_defect(self, check: VisualCheckResult) -> bool:
        return check.defect and check.confidence >= self.min_confidence


@dataclass(frozen=True)
class CalibratedDecision:
    calibration: ScoreCalibration
    policy: DecisionPolicy = DecisionPolicy.CALIBRATED

    @property
    def threshold(self) -> float:
        return self.calibration.threshold

    @property
    def calibration_id(self) -> UUID | None:
        return self.calibration.calibration_id

    def vlm_defect(self, check: VisualCheckResult) -> bool:
        return check.anomaly_score > self.calibration.threshold


def _raw(settings: Settings, _calibration: ScoreCalibration | None) -> DecisionRule:
    return RawDecision(settings.vlm_min_confidence)


def _calibrated(settings: Settings, calibration: ScoreCalibration | None) -> DecisionRule:
    del settings
    if calibration is None:
        raise ValidationError(
            "decision 'calibrated' needs a score calibration for this checklist, model, effort "
            "and reference policy; run `evoskill calibrate` first"
        )
    return CalibratedDecision(calibration)


DecisionRuleFactory = Callable[[Settings, ScoreCalibration | None], DecisionRule]
DECISION_RULES: dict[DecisionPolicy, DecisionRuleFactory] = {
    DecisionPolicy.RAW: _raw,
    DecisionPolicy.CALIBRATED: _calibrated,
}


def checklist_sha256(checklist: str) -> str:
    """Digest of the checklist text exactly as the VLM receives it (cache and scope key)."""
    return hashlib.sha256(checklist.encode("utf-8")).hexdigest()


def calibration_scope(
    checklist: str, model: ModelIdentity, reference_policy: ReferencePolicy
) -> CalibrationScope:
    return CalibrationScope(
        checklist_sha256=checklist_sha256(checklist),
        model=model,
        reference_policy=reference_policy,
    )


def make_decision_rule(
    policy: DecisionPolicy, settings: Settings, calibration: ScoreCalibration | None
) -> DecisionRule:
    return DECISION_RULES[policy](settings, calibration)


__all__ = [
    "DECISION_RULES",
    "CalibratedDecision",
    "DecisionRule",
    "RawDecision",
    "calibration_scope",
    "checklist_sha256",
    "make_decision_rule",
]
