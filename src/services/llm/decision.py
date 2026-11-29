"""DecisionRule (Strategy + Registry): how one answer becomes a defect call.

``raw`` keeps the scorer's own rule: for the VLM its boolean (defect and confidence >=
vlm_min_confidence), for a local scorer its fixed threshold (score >= threshold).
``calibrated`` thresholds the anomaly score with a one-class ``good_max`` calibration
(defect when ``anomaly_score > threshold``) and needs a calibration for its scope.
The calibrators (threshold from good-only scores) live here too, the one threshold module.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol
from uuid import UUID

from src.core.config import Settings
from src.core.errors import ValidationError
from src.db.models import NO_REFERENCE, CalibrationScope, ScoreCalibration
from src.schemas.common import CalibrationMethod, DecisionPolicy, ReferencePolicy
from src.schemas.inspection import VisualCheckResult
from src.schemas.llm import ModelIdentity
from src.services.datasets.base import sha256_file
from src.services.llm.reasoner import VISUAL_CHECK_PROMPT_VERSION


class DecisionRule(Protocol):
    policy: DecisionPolicy

    @property
    def threshold(self) -> float: ...

    @property
    def calibration_id(self) -> UUID | None: ...

    def vlm_defect(self, check: VisualCheckResult) -> bool: ...

    def score_defect(self, score: float) -> bool:
        """A local scorer's anomaly score (PatchCore, WinCLIP) against this rule."""
        ...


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

    def score_defect(self, score: float) -> bool:
        return score >= self.min_confidence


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
        return self.score_defect(check.anomaly_score)

    def score_defect(self, score: float) -> bool:
        return score > self.calibration.threshold


def _raw(settings: Settings, _calibration: ScoreCalibration | None) -> DecisionRule:
    return RawDecision(settings.vlm_min_confidence)


def _calibrated(settings: Settings, calibration: ScoreCalibration | None) -> DecisionRule:
    del settings
    if calibration is None:
        raise ValidationError(
            "decision 'calibrated' needs a score calibration for this checklist, model, effort, "
            "exemplar, prompt version and reference images; run `evoskill calibrate` first "
            "(calibrations made before these were recorded must be redone)"
        )
    return CalibratedDecision(calibration)


DecisionRuleFactory = Callable[[Settings, ScoreCalibration | None], DecisionRule]
DECISION_RULES: dict[DecisionPolicy, DecisionRuleFactory] = {
    DecisionPolicy.RAW: _raw,
    DecisionPolicy.CALIBRATED: _calibrated,
}


# --- calibrators (Strategy + Registry) -----------------------------------------------------


def good_max(good_scores: Sequence[float]) -> float:
    """Highest anomaly score among good images: any image above it is called a defect."""
    if not good_scores:
        raise ValidationError("good_max needs at least one scored good image")
    return max(good_scores)


CALIBRATORS: dict[CalibrationMethod, Callable[[Sequence[float]], float]] = {
    CalibrationMethod.GOOD_MAX: good_max,
}


def checklist_sha256(checklist: str) -> str:
    """Digest of the checklist text exactly as the VLM receives it (cache and scope key)."""
    return hashlib.sha256(checklist.encode("utf-8")).hexdigest()


def image_digest(path: Path | None) -> str:
    """SHA-256 of an image the VLM is shown, or the ``none`` sentinel when it is shown none."""
    return sha256_file(path) if path is not None else NO_REFERENCE


@dataclass(frozen=True)
class VisualInputs:
    """What the VLM is shown with every query besides the checklist (part of a VLM scope).

    ``reference_id`` identifies the reference images: the fixed reference's digest, or for
    ``nearest`` a digest of the reference pool and the embedding model (``ReferenceSelector``).
    """

    exemplar_sha256: str
    reference_policy: ReferencePolicy
    reference_id: str
    prompt_version: str = VISUAL_CHECK_PROMPT_VERSION


def calibration_scope(
    checklist: str, model: ModelIdentity, inputs: VisualInputs
) -> CalibrationScope:
    """The scope of a VLM calibration (scorer ``vlm``)."""
    return CalibrationScope(
        checklist_sha256=checklist_sha256(checklist),
        model=model,
        reference_policy=inputs.reference_policy,
        exemplar_sha256=inputs.exemplar_sha256,
        prompt_version=inputs.prompt_version,
        reference_id=inputs.reference_id,
    )


class CalibrationStore(Protocol):
    def latest_calibration(
        self, scope: CalibrationScope, category: str | None = None
    ) -> ScoreCalibration | None: ...


def latest_vlm_calibration(
    store: CalibrationStore,
    checklist: str,
    model: ModelIdentity,
    inputs: VisualInputs,
    category: str | None,
) -> ScoreCalibration | None:
    """The VLM calibration in force for this scope (on ``category`` when given).

    The one lookup a batch's calibrated decision and the online re-check share.
    """
    return store.latest_calibration(calibration_scope(checklist, model, inputs), category)


def local_calibration_scope(scorer_id: str) -> CalibrationScope:
    """The scope of a local scorer's calibration, e.g. ``patchcore:wrn50``."""
    return CalibrationScope(scorer=scorer_id)


def make_decision_rule(
    policy: DecisionPolicy, settings: Settings, calibration: ScoreCalibration | None
) -> DecisionRule:
    return DECISION_RULES[policy](settings, calibration)


__all__ = [
    "CALIBRATORS",
    "DECISION_RULES",
    "CalibratedDecision",
    "CalibrationStore",
    "DecisionRule",
    "RawDecision",
    "VisualInputs",
    "calibration_scope",
    "checklist_sha256",
    "good_max",
    "image_digest",
    "latest_vlm_calibration",
    "local_calibration_scope",
    "make_decision_rule",
]
