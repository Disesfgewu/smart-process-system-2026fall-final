"""Integration tests for Repositories against real PostgreSQL + pgvector."""

from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import psycopg
import pytest

from src.core.errors import NotFoundError, ValidationError
from src.db.models import (
    AuditLog,
    Detection,
    Exemplar,
    InspectionSession,
    RagChunk,
    SensorReading,
    Skill,
)
from src.db.repos import Repositories
from src.schemas.common import (
    IMAGE_DIM,
    TEXT_DIM,
    BBox,
    Comparator,
    Metric,
    RiskLevel,
    SessionStatus,
)
from src.schemas.skill import SensorCondition, SkillSpec
from src.services.embedding import HashEmbedder
from src.services.skills import cp_score, render_skill_md, skill_uri


def _unit_vec(dim: int, index: int) -> list[float]:
    vec = [0.0] * dim
    vec[index] = 1.0
    return vec


def _make_session(
    *,
    asset_code: str = "AM-01",
    process_type: str = "am",
    image_uri: str | None = None,
    status: SessionStatus = SessionStatus.PENDING,
    created_at: datetime | None = None,
) -> InspectionSession:
    return InspectionSession(
        session_id=uuid4(),
        asset_code=asset_code,
        process_type=process_type,
        image_uri=image_uri or f"storage://images/{uuid4()}.png",
        status=status,
        created_at=created_at or datetime.now(UTC),
    )


def test_session_crud_and_constraints(repo: Repositories) -> None:
    t0 = datetime(2026, 11, 1, 10, 0, tzinfo=UTC)
    s1 = _make_session(image_uri="storage://images/s1.png", created_at=t0)
    s2 = _make_session(
        asset_code="AM-02",
        image_uri="storage://images/s2.png",
        created_at=t0 + timedelta(minutes=5),
    )

    assert repo.create_session(s1) == s1
    assert repo.create_session(s2) == s2
    assert repo.get_session(s1.session_id) == s1

    sessions = repo.list_sessions()
    assert [s.session_id for s in sessions] == [s2.session_id, s1.session_id]

    assert repo.find_session_by_image_uri("storage://images/s1.png") == s1
    assert repo.find_session_by_image_uri("storage://images/missing.png") is None

    updated = repo.set_session_status(s1.session_id, SessionStatus.DEFECT)
    assert updated.status == SessionStatus.DEFECT
    assert repo.get_session(s1.session_id).status == SessionStatus.DEFECT

    # Duplicate image_uri raises ValidationError
    dup = _make_session(image_uri="storage://images/s1.png")
    with pytest.raises(ValidationError):
        repo.create_session(dup)

    # Missing session raises NotFoundError
    with pytest.raises(NotFoundError):
        repo.get_session(uuid4())
    with pytest.raises(NotFoundError):
        repo.set_session_status(uuid4(), SessionStatus.GOOD)


def test_readings_and_reference_ranges_only_good_sessions(repo: Repositories) -> None:
    t0 = datetime(2026, 11, 1, 12, 0, tzinfo=UTC)
    good_s = repo.create_session(_make_session(process_type="am", status=SessionStatus.GOOD))
    defect_s = repo.create_session(_make_session(process_type="am", status=SessionStatus.DEFECT))
    pending_s = repo.create_session(_make_session(process_type="am", status=SessionStatus.PENDING))
    other_proc_s = repo.create_session(
        _make_session(process_type="cnc", status=SessionStatus.GOOD)
    )

    good_readings = [
        SensorReading(
            reading_id=uuid4(),
            session_id=good_s.session_id,
            ts=t0 + timedelta(seconds=10),
            bed_temp_c=60.0,
            flow_rate_pct=102.0,
            z_offset_mm=0.05,
            spindle_amp=None,
        ),
        SensorReading(
            reading_id=uuid4(),
            session_id=good_s.session_id,
            ts=t0,
            bed_temp_c=60.0,
            flow_rate_pct=98.0,
            z_offset_mm=0.05,
            spindle_amp=None,
        ),
    ]
    repo.add_readings(good_readings)

    # Outlier readings on defect / pending / other process must NOT pollute reference_ranges("am")
    repo.add_readings(
        [
            SensorReading(
                reading_id=uuid4(),
                session_id=defect_s.session_id,
                ts=t0,
                bed_temp_c=120.0,
                flow_rate_pct=200.0,
                z_offset_mm=1.0,
                spindle_amp=99.0,
            ),
            SensorReading(
                reading_id=uuid4(),
                session_id=pending_s.session_id,
                ts=t0,
                bed_temp_c=150.0,
                flow_rate_pct=250.0,
                z_offset_mm=2.0,
                spindle_amp=88.0,
            ),
            SensorReading(
                reading_id=uuid4(),
                session_id=other_proc_s.session_id,
                ts=t0,
                bed_temp_c=10.0,
                flow_rate_pct=10.0,
                z_offset_mm=5.0,
                spindle_amp=12.0,
            ),
        ]
    )

    listed = repo.list_readings(good_s.session_id)
    assert len(listed) == 2
    assert listed[0].ts < listed[1].ts
    assert listed[0].flow_rate_pct == 98.0
    assert listed[1].flow_rate_pct == 102.0

    ranges = repo.reference_ranges("am")
    assert set(ranges.keys()) == {Metric.BED_TEMP_C, Metric.FLOW_RATE_PCT, Metric.Z_OFFSET_MM}
    # flow_rate_pct values [98, 102] -> mean=100, pop std=2 -> mean +/- 3*std = (94, 106)
    low, high = ranges[Metric.FLOW_RATE_PCT]
    assert math.isclose(low, 94.0, rel_tol=1e-5)
    assert math.isclose(high, 106.0, rel_tol=1e-5)
    assert ranges[Metric.BED_TEMP_C] == (60.0, 60.0)


def test_exemplars_and_detections(repo: Repositories) -> None:
    session = repo.create_session(_make_session())
    exemplar = Exemplar(
        exemplar_id=uuid4(),
        defect_name="over-extrusion",
        crop_uri="storage://exemplars/ex1.png",
        created_at=datetime.now(UTC),
    )
    created_ex = repo.create_exemplar(exemplar, _unit_vec(IMAGE_DIM, 0))
    assert created_ex == exemplar
    assert repo.get_exemplar(exemplar.exemplar_id) == exemplar

    with pytest.raises(NotFoundError):
        repo.get_exemplar(uuid4())

    det = Detection(
        det_id=uuid4(),
        session_id=session.session_id,
        exemplar_id=exemplar.exemplar_id,
        bbox=BBox(x1=10, y1=20, x2=90, y2=110),
        score=0.88,
        overlay_uri="storage://overlays/det1.png",
        created_at=datetime.now(UTC),
    )
    created_det = repo.add_detection(det, _unit_vec(IMAGE_DIM, 1))
    assert created_det.det_id == det.det_id
    assert created_det.bbox == det.bbox
    assert math.isclose(created_det.score, 0.88, rel_tol=1e-5)

    dets = repo.list_detections(session.session_id)
    assert len(dets) == 1
    assert dets[0].det_id == det.det_id
    assert dets[0].bbox == BBox(x1=10, y1=20, x2=90, y2=110)


def test_rag_chunks_cosine_similarity_ranking(repo: Repositories) -> None:
    query = _unit_vec(TEXT_DIM, 0)
    # exact match (cos=1.0), partial match (cos=0.6), orthogonal (cos=0.0)
    partial = [0.0] * TEXT_DIM
    partial[0] = 0.6
    partial[1] = 0.8
    ortho = _unit_vec(TEXT_DIM, 2)

    c_ortho = RagChunk(
        chunk_id=uuid4(),
        doc_title="NIST.AMS.200-2",
        page_no=1,
        content_text="Unrelated CNC coolant specification.",
    )
    c_exact = RagChunk(
        chunk_id=uuid4(),
        doc_title="NIST.AMS.300-1",
        page_no=4,
        content_text="Over-extrusion caused by elevated volumetric flow rate.",
    )
    c_partial = RagChunk(
        chunk_id=uuid4(),
        doc_title="NIST.AMS.300-1",
        page_no=7,
        content_text="Extrusion bead geometry monitoring guidelines.",
    )

    repo.add_chunks([(c_ortho, ortho), (c_exact, query), (c_partial, partial)])
    # Re-adding identical doc_title/page_no/content_text with a new UUID is deduplicated
    c_exact_dup = RagChunk(
        chunk_id=uuid4(),
        doc_title=c_exact.doc_title,
        page_no=c_exact.page_no,
        content_text=c_exact.content_text,
    )
    assert c_exact_dup.chunk_id != c_exact.chunk_id
    repo.add_chunks([(c_exact_dup, query)])

    all_hits = repo.search_chunks(query, top_k=10)
    assert len(all_hits) == 3

    hits = repo.search_chunks(query, top_k=3)
    assert [h.chunk.chunk_id for h in hits] == [
        c_exact.chunk_id,
        c_partial.chunk_id,
        c_ortho.chunk_id,
    ]
    assert hits[0].similarity > hits[1].similarity > hits[2].similarity
    assert math.isclose(hits[0].similarity, 1.0, abs_tol=1e-5)
    assert math.isclose(hits[1].similarity, 0.6, abs_tol=1e-5)
    assert math.isclose(hits[2].similarity, 0.0, abs_tol=1e-5)

    top2 = repo.search_chunks(query, top_k=2)
    assert len(top2) == 2


def _cos_vec(cos_sim: float) -> list[float]:
    vec = [0.0] * TEXT_DIM
    vec[0] = cos_sim
    vec[1] = math.sqrt(max(0.0, 1.0 - cos_sim * cos_sim))
    return vec


def test_rag_chunks_hybrid_rrf_ranking_and_edge_cases(
    repo: Repositories,
    test_database_url: str,
) -> None:
    with psycopg.connect(test_database_url) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT indexname FROM pg_indexes "
                "WHERE tablename = 'rag_chunks' AND indexname = 'idx_rag_chunks_content_fts'"
            )
            assert cur.fetchone() is not None

    query = _unit_vec(TEXT_DIM, 0)
    entries = [
        ("NIST.AMS.300-1", 1, "Nozzle thermal profile calibration step one.", 0.96),
        ("NIST.AMS.300-1", 2, "Nozzle thermal profile calibration step two.", 0.92),
        ("NIST.AMS.300-1", 3, "Nozzle thermal profile calibration step three.", 0.88),
        ("NIST.AMS.300-1", 4, "Extrusion feed rate monitoring baseline.", 0.82),
        ("NIST.AMS.300-1", 5, "Bed leveling check procedure for polymer printing.", 0.76),
        (
            "NIST.AMS.200-2",
            9,
            "Rare diagnostic signature zxqthermalspike observed in hotend cartridge.",
            0.12,
        ),
    ]
    chunks_with_embs: list[tuple[RagChunk, list[float]]] = []
    expected_cos: dict[object, float] = {}
    for title, page_no, text, cos_sim in entries:
        chunk = RagChunk(
            chunk_id=uuid4(),
            doc_title=title,
            page_no=page_no,
            content_text=text,
        )
        chunks_with_embs.append((chunk, _cos_vec(cos_sim)))
        expected_cos[chunk.chunk_id] = cos_sim

    repo.add_chunks(chunks_with_embs)
    rare_chunk = chunks_with_embs[-1][0]

    # 1. Pure vector search (no query_text): low-vector rare chunk is NOT in top_k=3
    pure_hits = repo.search_chunks(query, top_k=3)
    assert len(pure_hits) == 3
    assert rare_chunk.chunk_id not in [hit.chunk.chunk_id for hit in pure_hits]

    # 2. Hybrid search with rare keyword promotes rare_chunk into top_k=3
    hybrid_hits = repo.search_chunks(query, top_k=3, query_text="zxqthermalspike")
    assert len(hybrid_hits) == 3
    assert rare_chunk.chunk_id in [hit.chunk.chunk_id for hit in hybrid_hits]

    # 3. RagHit.similarity remains exact cosine similarity (not RRF score)
    for hit in hybrid_hits:
        assert math.isclose(hit.similarity, expected_cos[hit.chunk.chunk_id], abs_tol=1e-5)

    # 4. Hybrid search with zero full-text matches returns identical results to pure vector
    no_fts_hits = repo.search_chunks(
        query, top_k=3, query_text="unmatchedraretoken999999"
    )
    assert [hit.chunk.chunk_id for hit in no_fts_hits] == [
        hit.chunk.chunk_id for hit in pure_hits
    ]
    for h_no_fts, h_pure in zip(no_fts_hits, pure_hits, strict=True):
        assert math.isclose(h_no_fts.similarity, h_pure.similarity, abs_tol=1e-6)

    # 5. Special characters (quotes, &, |, !, :) do not cause SQL/tsquery errors
    for tricky_query in (
        "'\" & | ! : () * <> ; -- DROP TABLE rag_chunks;",
        "& | ! : '\"'",
        "   ",
    ):
        tricky_hits = repo.search_chunks(query, top_k=3, query_text=tricky_query)
        assert len(tricky_hits) == 3

    tricky_match_hits = repo.search_chunks(
        query, top_k=3, query_text="zxqthermalspike 'quoted' & | ! :"
    )
    assert len(tricky_match_hits) == 3
    assert any(
        math.isclose(hit.similarity, expected_cos[hit.chunk.chunk_id], abs_tol=1e-5)
        for hit in tricky_match_hits
    )


def test_skill_registry_latest_semver_only(repo: Repositories) -> None:
    embedder = HashEmbedder()
    exemplar = repo.create_exemplar(
        Exemplar(
            exemplar_id=uuid4(),
            defect_name="over-extrusion",
            crop_uri="storage://exemplars/over.png",
            created_at=datetime.now(UTC),
        ),
        _unit_vec(IMAGE_DIM, 0),
    )

    # Publish v1.2.0, v1.10.0, and v1.9.3 (numeric semver: 1.10.0 > 1.9.3 > 1.2.0)
    spec_v12 = SkillSpec(
        name="over-extrusion",
        description="Initial over-extrusion rule",
        version="1.2.0",
        requires=["general-inspection"],
        risk_level=RiskLevel.L0,
        exemplar_id=exemplar.exemplar_id,
        threshold=0.55,
        sensor_conditions=[
            SensorCondition(metric=Metric.FLOW_RATE_PCT, op=Comparator.GT, value=140.0)
        ],
        rag_query="over-extrusion v1.2",
    )
    body_v12 = render_skill_md(spec_v12, "# Over-Extrusion v1.2\nCheck blob.")
    skill_v12 = Skill(
        skill_id=uuid4(),
        spec=spec_v12,
        mcp_uri=skill_uri(spec_v12.name),
        body_md=body_v12,
        cp_score=cp_score(spec_v12, body_v12),
        created_at=datetime.now(UTC),
    )

    spec_v110 = SkillSpec(
        name="over-extrusion",
        description="Refined over-extrusion rule with tighter flow threshold",
        version="1.10.0",
        requires=["general-inspection"],
        risk_level=RiskLevel.L0,
        exemplar_id=exemplar.exemplar_id,
        threshold=0.65,
        sensor_conditions=[
            SensorCondition(metric=Metric.FLOW_RATE_PCT, op=Comparator.GT, value=145.0)
        ],
        rag_query="over-extrusion v1.10",
    )
    body_v110 = render_skill_md(spec_v110, "# Over-Extrusion v1.10\nCheck blob and flow.")
    skill_v110 = Skill(
        skill_id=uuid4(),
        spec=spec_v110,
        mcp_uri=skill_uri(spec_v110.name),
        body_md=body_v110,
        cp_score=cp_score(spec_v110, body_v110),
        created_at=datetime.now(UTC) + timedelta(seconds=10),
    )

    spec_v193 = SkillSpec(
        name="over-extrusion",
        description="Intermediate over-extrusion rule v1.9.3",
        version="1.9.3",
        requires=["general-inspection"],
        risk_level=RiskLevel.L0,
        exemplar_id=exemplar.exemplar_id,
        threshold=0.60,
        sensor_conditions=[
            SensorCondition(metric=Metric.FLOW_RATE_PCT, op=Comparator.GT, value=142.0)
        ],
        rag_query="over-extrusion v1.9.3",
    )
    body_v193 = render_skill_md(spec_v193, "# Over-Extrusion v1.9.3\nCheck blob and flow.")
    skill_v193 = Skill(
        skill_id=uuid4(),
        spec=spec_v193,
        mcp_uri=skill_uri(spec_v193.name),
        body_md=body_v193,
        cp_score=cp_score(spec_v193, body_v193),
        created_at=datetime.now(UTC) + timedelta(seconds=20),
    )

    spec_general = SkillSpec(
        name="general-inspection",
        description="General machining inspection workflow",
        version="1.0.0",
        risk_level=RiskLevel.L0,
        rag_query="general machining inspection",
    )
    body_general = render_skill_md(spec_general, "# General Inspection\nReview telemetry.")
    skill_general = Skill(
        skill_id=uuid4(),
        spec=spec_general,
        mcp_uri=skill_uri(spec_general.name),
        body_md=body_general,
        cp_score=cp_score(spec_general, body_general),
        created_at=datetime.now(UTC),
    )

    # Give older v1.2.0 and v1.9.3 exact matches to query_emb, and v1.10.0 a slightly lower
    # similarity, to prove search_skills filters to latest semver BEFORE ranking!
    query_emb = _unit_vec(TEXT_DIM, 0)
    v110_emb = [0.0] * TEXT_DIM
    v110_emb[0] = 0.8
    v110_emb[1] = 0.6
    general_emb = _unit_vec(TEXT_DIM, 1)

    repo.publish_skill(skill_v12, query_emb)
    repo.publish_skill(skill_v110, v110_emb)
    repo.publish_skill(skill_v193, query_emb)
    repo.publish_skill(skill_general, general_emb)

    # Duplicate (name, version) raises ValidationError
    dup_v110 = Skill(
        skill_id=uuid4(),
        spec=spec_v110,
        mcp_uri=skill_uri(spec_v110.name),
        body_md=body_v110,
        cp_score=skill_v110.cp_score,
        created_at=datetime.now(UTC),
    )
    with pytest.raises(ValidationError):
        repo.publish_skill(dup_v110, embedder.embed_text(spec_v110.description))

    # get_skill returns latest semver (1.10.0) with frontmatter-parsed fields
    fetched = repo.get_skill("over-extrusion")
    assert fetched.spec.version == "1.10.0"
    assert fetched.spec.threshold == 0.65
    assert fetched.spec.sensor_conditions == spec_v110.sensor_conditions
    assert fetched.spec.rag_query == "over-extrusion v1.10"

    with pytest.raises(NotFoundError):
        repo.get_skill("does-not-exist")

    # list_skills returns only current version per name
    listed = repo.list_skills()
    assert [(s.spec.name, s.spec.version) for s in listed] == [
        ("general-inspection", "1.0.0"),
        ("over-extrusion", "1.10.0"),
    ]

    # search_skills returns only current versions, ordered by cosine similarity
    results = repo.search_skills(query_emb, top_k=5)
    assert [(s.spec.name, s.spec.version) for s, _sim in results] == [
        ("over-extrusion", "1.10.0"),
        ("general-inspection", "1.0.0"),
    ]
    assert math.isclose(results[0][1], 0.8, abs_tol=1e-5)
    assert math.isclose(results[1][1], 0.0, abs_tol=1e-5)


def test_publish_skill_rejects_spec_body_mismatch(repo: Repositories) -> None:
    body_spec = SkillSpec(
        name="over-extrusion",
        description="Frontmatter description",
        version="1.0.0",
        requires=[],
        risk_level=RiskLevel.L0,
        threshold=0.6,
        sensor_conditions=[
            SensorCondition(metric=Metric.FLOW_RATE_PCT, op=Comparator.GT, value=145.0)
        ],
        rag_query="frontmatter query",
    )
    body_md = render_skill_md(body_spec, "# Over-Extrusion\nCheck surface.")

    mismatched_specs = [
        body_spec.model_copy(update={"description": "Different description"}),
        body_spec.model_copy(update={"threshold": 0.9}),
        body_spec.model_copy(update={"risk_level": RiskLevel.L2}),
        body_spec.model_copy(update={"rag_query": "different query"}),
        body_spec.model_copy(update={"requires": ["general-inspection"]}),
        body_spec.model_copy(update={"sensor_conditions": []}),
    ]

    for bad_spec in mismatched_specs:
        bad_skill = Skill(
            skill_id=uuid4(),
            spec=bad_spec,
            mcp_uri=skill_uri(bad_spec.name),
            body_md=body_md,
            cp_score=cp_score(bad_spec, body_md),
            created_at=datetime.now(UTC),
        )
        with pytest.raises(ValidationError):
            repo.publish_skill(bad_skill, _unit_vec(TEXT_DIM, 0))

    assert repo.list_skills() == []
    with pytest.raises(NotFoundError):
        repo.get_skill("over-extrusion")


def test_audit_logs_create_and_filter(repo: Repositories) -> None:
    s1 = repo.create_session(_make_session())
    s2 = repo.create_session(_make_session())
    t0 = datetime(2026, 11, 1, 15, 0, tzinfo=UTC)

    l1 = AuditLog(
        audit_id=uuid4(),
        session_id=s1.session_id,
        skill_id=None,
        router_backend="rule",
        risk_level=RiskLevel.L0,
        approved=None,
        tool_trace={"tool": "query_sensor_and_rag", "arguments": {}, "result": {"ok": True}},
        created_at=t0,
    )
    l2 = AuditLog(
        audit_id=uuid4(),
        session_id=s1.session_id,
        skill_id=None,
        router_backend="cli",
        risk_level=RiskLevel.L2,
        approved=True,
        tool_trace={"tool": "distill_and_publish_skill", "arguments": {}, "result": {}},
        created_at=t0 + timedelta(seconds=5),
    )
    l3 = AuditLog(
        audit_id=uuid4(),
        session_id=s2.session_id,
        skill_id=None,
        router_backend="rule",
        risk_level=RiskLevel.L3,
        approved=False,
        tool_trace={"tool": "unknown_tool", "arguments": {}, "error": "blocked"},
        created_at=t0 + timedelta(seconds=10),
    )

    assert repo.add_audit_log(l1) == l1
    assert repo.add_audit_log(l2) == l2
    assert repo.add_audit_log(l3) == l3

    all_logs = repo.list_audit_logs()
    assert [log.audit_id for log in all_logs] == [l3.audit_id, l2.audit_id, l1.audit_id]

    limited = repo.list_audit_logs(limit=2)
    assert [log.audit_id for log in limited] == [l3.audit_id, l2.audit_id]

    s1_logs = repo.list_audit_logs(session_id=s1.session_id)
    assert [log.audit_id for log in s1_logs] == [l2.audit_id, l1.audit_id]


def test_reset_clears_all_tables(repo: Repositories) -> None:
    now = datetime.now(UTC)
    session = repo.create_session(_make_session(status=SessionStatus.GOOD))
    repo.add_readings(
        [
            SensorReading(
                reading_id=uuid4(),
                session_id=session.session_id,
                ts=now,
                flow_rate_pct=100.0,
            )
        ]
    )
    exemplar = repo.create_exemplar(
        Exemplar(
            exemplar_id=uuid4(),
            defect_name="over-extrusion",
            crop_uri="storage://exemplars/reset.png",
            created_at=now,
        ),
        _unit_vec(IMAGE_DIM, 0),
    )
    repo.add_detection(
        Detection(
            det_id=uuid4(),
            session_id=session.session_id,
            exemplar_id=exemplar.exemplar_id,
            bbox=BBox(x1=0, y1=0, x2=10, y2=10),
            score=0.9,
            overlay_uri="storage://overlays/reset.png",
            created_at=now,
        ),
        _unit_vec(IMAGE_DIM, 1),
    )
    repo.add_chunks(
        [
            (
                RagChunk(
                    chunk_id=uuid4(),
                    doc_title="doc",
                    page_no=1,
                    content_text="sample chunk",
                ),
                _unit_vec(TEXT_DIM, 0),
            )
        ]
    )
    spec = SkillSpec(
        name="general-inspection",
        description="Base inspection skill",
        version="1.0.0",
        risk_level=RiskLevel.L0,
        rag_query="general",
    )
    body_md = render_skill_md(spec, "# General Inspection")
    skill = repo.publish_skill(
        Skill(
            skill_id=uuid4(),
            spec=spec,
            mcp_uri=skill_uri(spec.name),
            body_md=body_md,
            cp_score=cp_score(spec, body_md),
            created_at=now,
        ),
        _unit_vec(TEXT_DIM, 0),
    )
    repo.add_audit_log(
        AuditLog(
            audit_id=uuid4(),
            session_id=session.session_id,
            skill_id=skill.skill_id,
            router_backend="rule",
            risk_level=RiskLevel.L0,
            approved=None,
            tool_trace={"tool": "query_sensor_and_rag", "arguments": {}, "result": {}},
            created_at=now,
        )
    )

    repo.reset()

    assert repo.list_sessions() == []
    assert repo.list_readings(session.session_id) == []
    assert repo.list_detections(session.session_id) == []
    assert repo.search_chunks(_unit_vec(TEXT_DIM, 0), top_k=5) == []
    assert repo.list_skills() == []
    assert repo.list_audit_logs() == []
    with pytest.raises(NotFoundError):
        repo.get_exemplar(exemplar.exemplar_id)


def test_create_session_with_readings_persists_session_and_readings(repo: Repositories) -> None:
    t0 = datetime(2026, 11, 1, 16, 0, tzinfo=UTC)
    session = _make_session(asset_code="AM-ATOMIC-01", created_at=t0)
    readings = [
        SensorReading(
            reading_id=uuid4(),
            session_id=session.session_id,
            ts=t0,
            bed_temp_c=60.0,
            flow_rate_pct=101.5,
            z_offset_mm=0.05,
            spindle_amp=None,
        ),
        SensorReading(
            reading_id=uuid4(),
            session_id=session.session_id,
            ts=t0 + timedelta(seconds=5),
            bed_temp_c=60.5,
            flow_rate_pct=102.0,
            z_offset_mm=0.06,
            spindle_amp=None,
        ),
    ]

    created = repo.create_session_with_readings(session, readings)
    assert created == session
    assert repo.get_session(session.session_id) == session

    stored = repo.list_readings(session.session_id)
    assert len(stored) == 2
    assert [r.reading_id for r in stored] == [readings[0].reading_id, readings[1].reading_id]
    assert stored[0].flow_rate_pct == pytest.approx(101.5)
    assert stored[1].flow_rate_pct == pytest.approx(102.0)


def test_create_session_with_readings_rolls_back_session_on_reading_error(
    repo: Repositories,
) -> None:
    t0 = datetime(2026, 11, 1, 16, 5, tzinfo=UTC)
    session = _make_session(asset_code="AM-ROLLBACK-01", created_at=t0)
    dup_reading_id = uuid4()
    readings = [
        SensorReading(
            reading_id=dup_reading_id,
            session_id=session.session_id,
            ts=t0,
            flow_rate_pct=100.0,
        ),
        SensorReading(
            reading_id=dup_reading_id,
            session_id=session.session_id,
            ts=t0 + timedelta(seconds=5),
            flow_rate_pct=105.0,
        ),
    ]

    with pytest.raises(ValidationError):
        repo.create_session_with_readings(session, readings)

    with pytest.raises(NotFoundError):
        repo.get_session(session.session_id)
    assert repo.list_sessions() == []
    assert repo.list_readings(session.session_id) == []


def test_find_session_by_asset_code_returns_oldest_or_none(repo: Repositories) -> None:
    base = datetime.now(UTC)
    newer = repo.create_session(_make_session(asset_code="dataset:x:1", created_at=base))
    older = repo.create_session(
        _make_session(asset_code="dataset:x:1", created_at=base - timedelta(minutes=5))
    )
    repo.create_session(_make_session(asset_code="dataset:x:2"))

    found = repo.find_session_by_asset_code("dataset:x:1")
    assert found is not None
    assert found.session_id == older.session_id != newer.session_id
    assert repo.find_session_by_asset_code("dataset:x:missing") is None
