"""Unit tests for domain models, configuration, URI validation, and error hierarchy."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pydantic
import pytest

from src.core.config import Settings, get_settings, storage_path, storage_uri, write_atomic
from src.core.errors import BackendError, EvoSkillError, NotFoundError, SafetyError, ValidationError
from src.db.models import (
    AuditLog,
    Detection,
    Exemplar,
    InspectionAnswer,
    InspectionSession,
    PublishResult,
    RagChunk,
    RagHit,
    SensorRagResult,
    SensorReading,
    Skill,
)
from src.schemas.common import (
    ApprovalKind,
    BBox,
    Comparator,
    Metric,
    RiskLevel,
    RunEventType,
    SessionStatus,
    Verdict,
)
from src.schemas.inspection import (
    ApprovalRequest,
    LocateResult,
    MetricSummary,
    RunEvent,
    SensorSummary,
)
from src.schemas.skill import (
    AuditFinding,
    SensorCondition,
    SkillAuditReport,
    SkillSpec,
    TicketResult,
)


def test_enum_values_match_spec() -> None:
    assert [e.value for e in RiskLevel] == ["L0", "L1", "L2", "L3"]
    assert [e.value for e in SessionStatus] == ["pending", "good", "defect"]
    assert [e.value for e in Verdict] == [
        "inconclusive",
        "not_detected",
        "suspected",
        "defect_confirmed",
    ]
    assert [e.value for e in Metric] == [
        "bed_temp_c",
        "flow_rate_pct",
        "z_offset_mm",
        "spindle_amp",
    ]
    assert [e.value for e in Comparator] == ["gt", "lt"]
    assert [e.value for e in RunEventType] == [
        "run_started",
        "skills_selected",
        "node_started",
        "tool_call",
        "tool_result",
        "node_finished",
        "approval_required",
        "approval_resolved",
        "skill_published",
        "answer",
        "run_finished",
        "error",
    ]
    assert [e.value for e in ApprovalKind] == ["publish_skill", "maintenance_ticket"]


def test_bbox_validation_and_frozen() -> None:
    bbox = BBox(x1=0, y1=10, x2=50, y2=60)
    with pytest.raises(pydantic.ValidationError):
        bbox.x1 = 5  # type: ignore[misc]

    for kwargs in (
        {"x1": 10, "y1": 10, "x2": 10, "y2": 20},
        {"x1": 20, "y1": 10, "x2": 10, "y2": 20},
        {"x1": 10, "y1": 20, "x2": 30, "y2": 20},
        {"x1": -1, "y1": 0, "x2": 10, "y2": 10},
    ):
        with pytest.raises(pydantic.ValidationError):
            BBox(**kwargs)


def test_skill_spec_validation() -> None:
    spec = SkillSpec(
        name="over-extrusion-1",
        description="Detect AM over-extrusion",
        version="1.2.3",
        requires=["general-inspection"],
        risk_level=RiskLevel.L0,
        process_type="am",
        exemplar_id=uuid4(),
        threshold=0.6,
        sensor_conditions=[
            SensorCondition(metric=Metric.FLOW_RATE_PCT, op=Comparator.GT, value=140.0)
        ],
        rag_query="over-extrusion",
    )
    assert spec.name == "over-extrusion-1"
    assert spec.process_type == "am"

    default_spec = SkillSpec(
        name="general-skill",
        description="Universal skill",
        version="1.0.0",
        risk_level=RiskLevel.L0,
    )
    assert default_spec.process_type is None

    for bad_name in ("OverExtrusion", "over_extrusion", "-bad", "bad-", "a--b", ""):
        with pytest.raises(pydantic.ValidationError):
            SkillSpec(
                name=bad_name,
                description="desc",
                version="1.0.0",
                risk_level=RiskLevel.L0,
            )

    for good_version in ("0.0.0", "1.10.0", "999999.999999.999999"):
        valid = SkillSpec(
            name="valid-name",
            description="desc",
            version=good_version,
            risk_level=RiskLevel.L0,
        )
        assert valid.version == good_version

    for bad_version in (
        "1.0",
        "v1.0.0",
        "01.0.0",
        "1.01.0",
        "1.0.00",
        "1.0.0.0",
        "1.0.0-01",
        "1.0.0-alpha",
        "1.0.0+build.1",
        "1000000.0.0",
        "2147483648.0.0",
        "latest",
    ):
        with pytest.raises(pydantic.ValidationError):
            SkillSpec(
                name="valid-name",
                description="desc",
                version=bad_version,
                risk_level=RiskLevel.L0,
            )

    with pytest.raises(pydantic.ValidationError):
        SkillSpec(
            name="valid-name",
            description="desc",
            version="1.0.0",
            requires=["Bad_Name"],
            risk_level=RiskLevel.L0,
        )


def test_all_domain_models_json_roundtrip() -> None:
    now = datetime.now(UTC)
    sid = uuid4()
    eid = uuid4()
    skid = uuid4()
    bbox = BBox(x1=12, y1=14, x2=80, y2=90)
    chunk = RagChunk(
        chunk_id=uuid4(),
        doc_title="NIST.AMS.300-1",
        page_no=5,
        content_text="Flow rate deviations indicate extrusion anomalies.",
    )
    hit = RagHit(chunk=chunk, similarity=0.87)
    metric_summary = MetricSummary(
        metric=Metric.FLOW_RATE_PCT,
        mean=180.0,
        min=175.0,
        max=185.0,
        normal_low=90.0,
        normal_high=110.0,
        anomalous=True,
    )
    sensor_summary = SensorSummary(session_id=sid, n_readings=20, metrics=[metric_summary])
    spec = SkillSpec(
        name="over-extrusion",
        description="Over-extrusion inspection",
        version="1.0.0",
        requires=["general-inspection"],
        risk_level=RiskLevel.L0,
        exemplar_id=eid,
        threshold=0.6,
        sensor_conditions=[
            SensorCondition(metric=Metric.FLOW_RATE_PCT, op=Comparator.GT, value=145.0)
        ],
        rag_query="over-extrusion flow rate",
    )
    skill = Skill(
        skill_id=skid,
        spec=spec,
        mcp_uri="skill://machining/over-extrusion/SKILL.md",
        body_md="---\nname: over-extrusion\n---\nbody",
        cp_score=25.5,
        created_at=now,
    )
    report = SkillAuditReport(
        risk_level=RiskLevel.L2,
        findings=[AuditFinding(rule="sample", excerpt="demo")],
        tokens_before=120,
        tokens_after=100,
        cp_score=25.5,
    )
    locate = LocateResult(
        bbox=bbox,
        score=0.92,
        overlay_uri="storage://overlays/det.png",
        matched=True,
    )

    instances = [
        bbox,
        InspectionSession(
            session_id=sid,
            asset_code="AM-01",
            process_type="am",
            image_uri="storage://images/s1.png",
            status=SessionStatus.PENDING,
            created_at=now,
        ),
        SensorReading(
            reading_id=uuid4(),
            session_id=sid,
            ts=now,
            bed_temp_c=60.0,
            flow_rate_pct=180.0,
            z_offset_mm=0.05,
            spindle_amp=None,
        ),
        Exemplar(
            exemplar_id=eid,
            defect_name="over-extrusion",
            crop_uri="storage://exemplars/e1.png",
            created_at=now,
        ),
        Detection(
            det_id=uuid4(),
            session_id=sid,
            exemplar_id=eid,
            bbox=bbox,
            score=0.91,
            overlay_uri="storage://overlays/d1.png",
            created_at=now,
        ),
        chunk,
        hit,
        SensorCondition(metric=Metric.BED_TEMP_C, op=Comparator.LT, value=50.0),
        metric_summary,
        sensor_summary,
        spec,
        skill,
        AuditFinding(rule="test", excerpt="text"),
        report,
        locate,
        SensorRagResult(sensor=sensor_summary, hits=[hit]),
        PublishResult(published=True, skill=skill, report=report, reason=None),
        ApprovalRequest(
            approval_id=uuid4(),
            kind=ApprovalKind.PUBLISH_SKILL,
            tool="distill_and_publish_skill",
            risk_level=RiskLevel.L2,
            summary="Publish skill over-extrusion v1.0.1",
            report=report,
            rule_md=skill.body_md,
            previous_md="---\nname: over-extrusion\n---\nold body",
        ),
        ApprovalRequest(
            approval_id=uuid4(),
            kind=ApprovalKind.MAINTENANCE_TICKET,
            tool="open_maintenance_ticket",
            risk_level=RiskLevel.L2,
            summary="Inspect nozzle extrusion assembly on AM-01",
        ),
        TicketResult(opened=True, ticket_id=uuid4(), reason=None),
        TicketResult(opened=False, ticket_id=None, reason="Approval declined by client"),
        AuditLog(
            audit_id=uuid4(),
            session_id=sid,
            skill_id=skid,
            router_backend="rule",
            risk_level=RiskLevel.L2,
            approved=True,
            tool_trace={"tool": "distill_and_publish_skill", "arguments": {}, "result": {}},
            created_at=now,
        ),
        RunEvent(
            run_id=uuid4(),
            seq=1,
            type=RunEventType.TOOL_CALL,
            payload={"tool": "oneshot_visual_locate"},
            ts=now,
        ),
        InspectionAnswer(
            session_id=sid,
            verdict=Verdict.DEFECT_CONFIRMED,
            skill_names=["general-inspection", "over-extrusion"],
            detection=locate,
            sensor=sensor_summary,
            citations=[hit],
            text="Over-extrusion confirmed.",
        ),
    ]

    for item in instances:
        dumped = item.model_dump(mode="json")
        restored = type(item).model_validate(dumped)
        assert restored == item


def test_error_hierarchy() -> None:
    for err_cls in (ValidationError, NotFoundError, SafetyError, BackendError):
        assert issubclass(err_cls, EvoSkillError)


def test_settings_and_storage_uri_helpers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("EVOSKILL_STORAGE_DIR", str(tmp_path))
    monkeypatch.setenv("EVOSKILL_EMBEDDING_API_KEY", "")
    monkeypatch.setenv("EVOSKILL_VISION_BACKEND_BY_PROCESS", '{"assembly":"patchcore"}')
    get_settings.cache_clear()
    try:
        settings = get_settings()
        assert settings.storage_dir == tmp_path
        assert settings.embedding_api_key is None
        assert settings.mcp_url == "http://127.0.0.1:8790/mcp"
        assert settings.embedder == "hash"
        assert settings.reasoner == "rule"
        assert settings.vision_backend == "template"
        assert settings.vision_backend_by_process == {"assembly": "patchcore"}

        uri = storage_uri("images/sample.png")
        assert uri == "storage://images/sample.png"
        resolved = storage_path(uri, settings)
        assert resolved == (tmp_path / "images/sample.png").resolve()
    finally:
        get_settings.cache_clear()

    monkeypatch.delenv("EVOSKILL_VISION_BACKEND_BY_PROCESS", raising=False)
    cfg = Settings(storage_dir=tmp_path)
    assert cfg.vision_backend_by_process == {}
    with pytest.raises(pydantic.ValidationError):
        Settings(storage_dir=tmp_path, vision_backend_by_process={"assembly": "  "})
    for bad_rel in ("", "/etc/passwd", "../secret.txt", "images/../../secret.txt", "a\\b"):
        with pytest.raises(ValidationError):
            storage_uri(bad_rel)

    for bad_uri in (
        "http://example.com/a.png",
        "storage://",
        "storage:///etc/passwd",
        "storage://../outside.png",
        "storage://images/../../outside.png",
    ):
        with pytest.raises(ValidationError):
            storage_path(bad_uri, cfg)


def test_write_atomic_success_and_cleanup_on_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "nested" / "file.bin"
    write_atomic(target, b"hello")
    assert target.read_bytes() == b"hello"
    write_atomic(target, b"updated")
    assert target.read_bytes() == b"updated"
    assert list(target.parent.glob("*.tmp")) == []

    def _boom(_src: object, _dst: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr("src.core.config.os.replace", _boom)
    with pytest.raises(BackendError):
        write_atomic(target, b"broken")
    assert target.read_bytes() == b"updated"
    assert list(target.parent.glob("*.tmp")) == []
