"""Row-to-entity mappers and vector coercion shared by the PostgreSQL repositories."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from pgvector import Vector

from src.core.errors import ValidationError
from src.db.models import (
    AuditLog,
    CalibrationScope,
    Detection,
    Exemplar,
    InspectionSession,
    ObservationKey,
    RagChunk,
    RagHit,
    ScoreCalibration,
    SensorReading,
    Skill,
    VlmObservation,
)
from src.schemas.common import (
    BBox,
    CalibrationMethod,
    ReferencePolicy,
    RiskLevel,
    SessionStatus,
)
from src.schemas.inspection import VisualCheckResult
from src.schemas.llm import ModelIdentity
from src.schemas.skill import parse_skill_md


def _as_vector(emb: Sequence[float], expected_dim: int) -> Vector:
    if len(emb) != expected_dim:
        raise ValidationError(f"Expected embedding dimension {expected_dim}, got {len(emb)}")
    return Vector(emb)


def _row_to_session(row: dict[str, Any]) -> InspectionSession:
    return InspectionSession(
        session_id=row["session_id"],
        asset_code=row["asset_code"],
        process_type=row["process_type"],
        image_uri=row["image_uri"],
        status=SessionStatus(row["status"]),
        created_at=row["created_at"],
    )


def _row_to_reading(row: dict[str, Any]) -> SensorReading:
    return SensorReading(
        reading_id=row["reading_id"],
        session_id=row["session_id"],
        ts=row["ts"],
        bed_temp_c=row["bed_temp_c"],
        flow_rate_pct=row["flow_rate_pct"],
        z_offset_mm=row["z_offset_mm"],
        spindle_amp=row["spindle_amp"],
    )


def _row_to_exemplar(row: dict[str, Any]) -> Exemplar:
    return Exemplar(
        exemplar_id=row["exemplar_id"],
        defect_name=row["defect_name"],
        crop_uri=row["crop_uri"],
        created_at=row["created_at"],
    )


def _row_to_detection(row: dict[str, Any]) -> Detection:
    return Detection(
        det_id=row["det_id"],
        session_id=row["session_id"],
        exemplar_id=row["exemplar_id"],
        bbox=BBox.model_validate(row["bbox_jsonb"]),
        score=float(row["score"]),
        overlay_uri=row["overlay_uri"],
        created_at=row["created_at"],
    )


def _row_to_rag_hit(row: dict[str, Any]) -> RagHit:
    return RagHit(
        chunk=RagChunk(
            chunk_id=row["chunk_id"],
            doc_title=row["doc_title"],
            page_no=row["page_no"],
            content_text=row["content_text"],
        ),
        similarity=float(row["similarity"]),
    )


def _row_to_skill(row: dict[str, Any]) -> Skill:
    spec, _ = parse_skill_md(row["body_md"])
    return Skill(
        skill_id=row["skill_id"],
        spec=spec,
        mcp_uri=row["mcp_uri"],
        body_md=row["body_md"],
        cp_score=float(row["cp_score"]),
        created_at=row["created_at"],
    )


def _row_to_skill_hit(row: dict[str, Any]) -> tuple[Skill, float]:
    return _row_to_skill(row), float(row["similarity"])


def _row_to_audit_log(row: dict[str, Any]) -> AuditLog:
    return AuditLog(
        audit_id=row["audit_id"],
        session_id=row["session_id"],
        skill_id=row["skill_id"],
        router_backend=row["router_backend"],
        risk_level=RiskLevel(row["risk_level"]),
        approved=row["approved"],
        tool_trace=dict(row["tool_trace_jsonb"]),
        created_at=row["created_at"],
    )


def _model_identity(row: dict[str, Any]) -> ModelIdentity:
    return ModelIdentity(
        provider=row["provider"], model_name=row["model_name"], effort=row["effort"]
    )


def _row_to_observation(row: dict[str, Any]) -> VlmObservation:
    return VlmObservation(
        observation_id=row["observation_id"],
        key=ObservationKey(
            query_sha256=row["query_sha256"],
            reference_sha256=row["reference_sha256"],
            exemplar_sha256=row["exemplar_sha256"],
            checklist_sha256=row["checklist_sha256"],
            prompt_version=row["prompt_version"],
            model=_model_identity(row),
        ),
        result=VisualCheckResult(
            defect=bool(row["defect"]),
            confidence=float(row["confidence"]),
            reason=row["reason"],
            backend=row["backend"],
        ),
        created_at=row["created_at"],
    )


def _row_to_calibration(row: dict[str, Any]) -> ScoreCalibration:
    return ScoreCalibration(
        calibration_id=row["calibration_id"],
        scope=CalibrationScope(
            scorer=row["scorer"],
            checklist_sha256=row["checklist_sha256"],
            model=_model_identity(row) if row["provider"] is not None else None,
            reference_policy=(
                ReferencePolicy(row["reference_policy"])
                if row["reference_policy"] is not None
                else None
            ),
            exemplar_sha256=row["exemplar_sha256"],
            prompt_version=row["prompt_version"],
            reference_id=row["reference_id"],
        ),
        method=CalibrationMethod(row["method"]),
        threshold=float(row["threshold"]),
        dataset=row["dataset"],
        category=row["category"],
        sample_ids=list(row["sample_ids"]),
        created_at=row["created_at"],
    )
