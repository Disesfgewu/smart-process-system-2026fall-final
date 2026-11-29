"""VLM re-check of one visual node: request building, decision rule, and evidence folding."""

from __future__ import annotations

import logging
from pathlib import Path

from src.core.config import Settings, storage_path
from src.core.errors import ValidationError
from src.db.models import InspectionSession
from src.db.repos import Repositories
from src.schemas.common import DecisionPolicy, ReferencePolicy, SessionStatus
from src.schemas.inspection import LocateResult, VisualCheckRequest
from src.schemas.skill import SkillSpec
from src.services.inspection._mcp_client import decide_visual_hit, needs_visual_recheck
from src.services.llm.decision import (
    DecisionRule,
    VisualInputs,
    calibration_scope,
    image_digest,
    make_decision_rule,
)
from src.services.llm.observations import ObservationCache
from src.services.llm.reasoner import Reasoner, reasoner_identity

logger = logging.getLogger(__name__)


class VisualRecheck:
    """Runs the configured VLM re-check of a skill node against the session image."""

    def __init__(self, settings: Settings, repo: Repositories) -> None:
        self._settings = settings
        self._repo = repo

    def _reference_image_path(self, session: InspectionSession) -> Path | None:
        """First GOOD session image of the same process (deterministic order), if any."""
        good = sorted(
            (
                sess
                for sess in self._repo.list_sessions()
                if sess.process_type == session.process_type
                and sess.status == SessionStatus.GOOD
                and sess.session_id != session.session_id
            ),
            key=lambda sess: (sess.created_at, str(sess.session_id)),
        )
        for sess in good:
            path = storage_path(sess.image_uri, self._settings)
            if path.is_file():
                return path
        return None

    def _build_request(
        self,
        session: InspectionSession,
        spec: SkillSpec,
    ) -> VisualCheckRequest:
        if spec.exemplar_id is None:
            raise ValidationError(f"Skill {spec.name!r} has no exemplar to re-check")
        exemplar = self._repo.get_exemplar(spec.exemplar_id)
        return VisualCheckRequest(
            query_path=storage_path(session.image_uri, self._settings),
            exemplar_path=storage_path(exemplar.crop_uri, self._settings),
            reference_path=self._reference_image_path(session),
            skill_name=spec.name,
            checklist=spec.description,
        )

    def decision_rule(self, reasoner: Reasoner, request: VisualCheckRequest) -> DecisionRule:
        """Calibrated when a calibration matches this checklist, model and the images the VLM
        is shown (exemplar, the one fixed reference), else raw."""
        identity = reasoner_identity(reasoner)
        calibration = (
            self._repo.latest_calibration(
                calibration_scope(
                    request.checklist,
                    identity,
                    VisualInputs(
                        exemplar_sha256=image_digest(request.exemplar_path),
                        reference_policy=ReferencePolicy.FIXED,
                        reference_id=image_digest(request.reference_path),
                    ),
                )
            )
            if identity is not None
            else None
        )
        policy = DecisionPolicy.CALIBRATED if calibration is not None else DecisionPolicy.RAW
        return make_decision_rule(policy, self._settings, calibration)

    async def apply(
        self,
        reasoner: Reasoner,
        session: InspectionSession,
        spec: SkillSpec,
        detection: LocateResult,
    ) -> LocateResult:
        """Run the configured VLM re-check and fold its verdict into the node evidence.

        The answer goes through the shared ObservationCache. Visual hit = locate matched or
        the decision rule: calibrated (anomaly score above the newest calibration of this
        checklist, model, exemplar and fixed reference image) when one exists, else raw (VLM defect
        and confidence >= vlm_min_confidence). Any failure means "no opinion": the locate
        evidence is returned unchanged.
        """
        if not needs_visual_recheck(self._settings.vlm_recheck, detection.matched):
            return detection
        try:
            request = self._build_request(session, spec)
            check = await ObservationCache(reasoner, self._repo).visual_check(request)
            rule = self.decision_rule(reasoner, request)
        except Exception as exc:
            logger.warning("VLM re-check skipped for skill %s: %s", spec.name, exc)
            return detection
        if check is None:
            return detection
        vlm_hit = decide_visual_hit(detection.matched, check, rule=rule).vlm_hit
        logger.info(
            "VLM re-check skill=%s locate_matched=%s defect=%s confidence=%.2f "
            "decision=%s threshold=%.3f vlm_hit=%s",
            spec.name,
            detection.matched,
            check.defect,
            check.confidence,
            rule.policy.value,
            rule.threshold,
            vlm_hit,
        )
        return detection.model_copy(update={"visual_check": check, "visual_check_hit": vlm_hit})
