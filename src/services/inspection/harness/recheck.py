"""VLM re-check of one visual node: request building, decision rule, and evidence folding."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from src.core.config import Settings, storage_path
from src.core.errors import ValidationError
from src.db.models import AuditLog, InspectionSession
from src.db.repos import Repositories
from src.schemas.common import DecisionPolicy, ReferencePolicy, RiskLevel, SessionStatus
from src.schemas.inspection import (
    LocateResult,
    ReferenceMatch,
    VisualCheckDecision,
    VisualCheckRequest,
    VisualCheckResult,
)
from src.schemas.skill import SkillSpec
from src.services.inspection._mcp_client import decide_visual_hit, needs_visual_recheck
from src.services.llm.decision import (
    DecisionRule,
    VisualInputs,
    image_digest,
    latest_vlm_calibration,
    make_decision_rule,
)
from src.services.llm.observations import ObservationCache
from src.services.llm.reasoner import Reasoner, reasoner_identity

logger = logging.getLogger(__name__)

RECHECK_AUDIT_TOOL = "vlm_recheck"


@dataclass(frozen=True)
class ShownReference:
    """The good image a re-check shows the VLM and how a calibration scope names it.

    ``nearest`` comes from the locate tool (a dataset reference-pool image, named by the
    pool digest and filtered by its category, as in a batch); without one the re-check
    falls back to ``fixed``: the process's first GOOD session image, named by its digest.
    """

    path: Path | None
    policy: ReferencePolicy
    reference_id: str
    category: str | None = None
    sample_id: str | None = None

    @classmethod
    def fixed(cls, path: Path | None) -> ShownReference:
        return cls(path, ReferencePolicy.FIXED, image_digest(path))

    @classmethod
    def nearest(cls, match: ReferenceMatch, settings: Settings) -> ShownReference:
        return cls(
            storage_path(match.image_uri, settings),
            match.policy,
            match.reference_id,
            match.category,
            match.sample_id,
        )


class VisualRecheck:
    """Runs the configured VLM re-check of a skill node against the session image."""

    def __init__(
        self,
        settings: Settings,
        repo: Repositories,
        router_backend: Callable[[Reasoner], str] = lambda reasoner: reasoner.backend,
    ) -> None:
        self._settings = settings
        self._repo = repo
        self._router_backend = router_backend

    def _fixed_reference_path(self, session: InspectionSession) -> Path | None:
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

    def shown_reference(
        self, session: InspectionSession, detection: LocateResult
    ) -> ShownReference:
        if detection.reference is not None:
            return ShownReference.nearest(detection.reference, self._settings)
        return ShownReference.fixed(self._fixed_reference_path(session))

    def _build_request(
        self,
        session: InspectionSession,
        spec: SkillSpec,
        reference: ShownReference,
    ) -> VisualCheckRequest:
        if spec.exemplar_id is None:
            raise ValidationError(f"Skill {spec.name!r} has no exemplar to re-check")
        exemplar = self._repo.get_exemplar(spec.exemplar_id)
        return VisualCheckRequest(
            query_path=storage_path(session.image_uri, self._settings),
            exemplar_path=storage_path(exemplar.crop_uri, self._settings),
            reference_path=reference.path,
            skill_name=spec.name,
            checklist=spec.description,
        )

    def decision_rule(
        self,
        reasoner: Reasoner,
        request: VisualCheckRequest,
        reference: ShownReference | None = None,
    ) -> DecisionRule:
        """Calibrated when a calibration matches this checklist, model and the images the VLM
        is shown (exemplar, reference: ``fixed`` from ``request`` unless given), else raw."""
        shown = reference if reference is not None else ShownReference.fixed(request.reference_path)
        identity = reasoner_identity(reasoner)
        calibration = (
            latest_vlm_calibration(
                self._repo,
                request.checklist,
                identity,
                VisualInputs(
                    exemplar_sha256=image_digest(request.exemplar_path),
                    reference_policy=shown.policy,
                    reference_id=shown.reference_id,
                ),
                shown.category,
            )
            if identity is not None
            else None
        )
        policy = DecisionPolicy.CALIBRATED if calibration is not None else DecisionPolicy.RAW
        return make_decision_rule(policy, self._settings, calibration)

    def _audit(
        self,
        reasoner: Reasoner,
        session: InspectionSession,
        spec: SkillSpec,
        check: VisualCheckResult,
        decision: VisualCheckDecision,
        vlm_hit: bool,
    ) -> None:
        """One audit row per answered re-check: the reference, rule, threshold, calibration."""
        self._repo.add_audit_log(
            AuditLog(
                audit_id=uuid4(),
                session_id=session.session_id,
                skill_id=None,
                router_backend=self._router_backend(reasoner),
                risk_level=RiskLevel.L0,
                approved=None,
                tool_trace={
                    "tool": RECHECK_AUDIT_TOOL,
                    "arguments": {"skill": spec.name, "version": spec.version},
                    "result": {
                        "decision": decision.model_dump(mode="json"),
                        "visual_check": check.model_dump(mode="json"),
                        "vlm_hit": vlm_hit,
                    },
                },
                created_at=datetime.now(UTC),
            )
        )

    async def apply(
        self,
        reasoner: Reasoner,
        session: InspectionSession,
        spec: SkillSpec,
        detection: LocateResult,
    ) -> LocateResult:
        """Run the configured VLM re-check and fold its verdict into the node evidence.

        The VLM is shown the locate tool's nearest reference when it sent one, else the fixed
        one; the answer goes through the shared ObservationCache. Visual hit = locate matched
        or the decision rule: calibrated (anomaly score above the newest calibration of this
        checklist, model, exemplar and reference, on the reference's category) when one
        exists, else raw (VLM defect and confidence >= vlm_min_confidence). Any failure means
        "no opinion": the locate evidence is returned unchanged.
        """
        if not needs_visual_recheck(self._settings.vlm_recheck, detection.matched):
            return detection
        try:
            reference = self.shown_reference(session, detection)
            request = self._build_request(session, spec, reference)
            check = await ObservationCache(reasoner, self._repo).visual_check(request)
            rule = self.decision_rule(reasoner, request, reference)
        except Exception as exc:
            logger.warning("VLM re-check skipped for skill %s: %s", spec.name, exc)
            return detection
        if check is None:
            return detection
        vlm_hit = decide_visual_hit(detection.matched, check, rule=rule).vlm_hit
        decision = VisualCheckDecision(
            policy=rule.policy,
            threshold=rule.threshold,
            calibration_id=rule.calibration_id,
            reference_policy=reference.policy,
            reference_sample_id=reference.sample_id,
        )
        logger.info(
            "VLM re-check skill=%s locate_matched=%s defect=%s confidence=%.2f "
            "reference=%s:%s decision=%s threshold=%.3f calibration=%s vlm_hit=%s",
            spec.name,
            detection.matched,
            check.defect,
            check.confidence,
            reference.policy.value,
            reference.sample_id,
            rule.policy.value,
            rule.threshold,
            rule.calibration_id,
            vlm_hit,
        )
        try:
            self._audit(reasoner, session, spec, check, decision, vlm_hit)
        except Exception as exc:  # an L0 audit row must not cost the inspection its verdict
            logger.error("VLM re-check audit write failed for skill %s: %s", spec.name, exc)
        return detection.model_copy(
            update={"visual_check": check, "visual_check_hit": vlm_hit, "visual_decision": decision}
        )
