"""PostgreSQL + pgvector persistence repository (sole SQL boundary in evoskill)."""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from typing import Any
from uuid import UUID

import psycopg
from pgvector import Vector
from pgvector.psycopg import register_vector
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from evoskill.domain import (
    AuditLog,
    BBox,
    Detection,
    Exemplar,
    InspectionSession,
    Metric,
    RagChunk,
    RagHit,
    RiskLevel,
    SensorReading,
    SessionStatus,
    Skill,
)
from evoskill.embedding import IMAGE_DIM, TEXT_DIM
from evoskill.errors import BackendError, NotFoundError, ValidationError
from evoskill.skills import parse_skill_md

logger = logging.getLogger(__name__)

_SQL_INSERT_SESSION = """
INSERT INTO inspection_sessions (
    session_id, asset_code, process_type, image_uri, status, created_at
)
VALUES (%s, %s, %s, %s, %s, %s)
RETURNING session_id, asset_code, process_type, image_uri, status, created_at
"""

_SQL_GET_SESSION = """
SELECT session_id, asset_code, process_type, image_uri, status, created_at
FROM inspection_sessions
WHERE session_id = %s
"""

_SQL_LIST_SESSIONS = """
SELECT session_id, asset_code, process_type, image_uri, status, created_at
FROM inspection_sessions
ORDER BY created_at DESC, session_id ASC
"""

_SQL_FIND_SESSION_BY_IMAGE_URI = """
SELECT session_id, asset_code, process_type, image_uri, status, created_at
FROM inspection_sessions
WHERE image_uri = %s
"""

_SQL_SET_SESSION_STATUS = """
UPDATE inspection_sessions
SET status = %s
WHERE session_id = %s
RETURNING session_id, asset_code, process_type, image_uri, status, created_at
"""

_SQL_INSERT_READING = """
INSERT INTO sensor_telemetry (
    reading_id, session_id, ts, bed_temp_c, flow_rate_pct, z_offset_mm, spindle_amp
)
VALUES (%s, %s, %s, %s, %s, %s, %s)
"""

_SQL_LIST_READINGS = """
SELECT reading_id, session_id, ts, bed_temp_c, flow_rate_pct, z_offset_mm, spindle_amp
FROM sensor_telemetry
WHERE session_id = %s
ORDER BY ts ASC, reading_id ASC
"""

_SQL_REFERENCE_RANGES = """
SELECT
    AVG(t.bed_temp_c) AS bed_temp_c_avg,
    STDDEV_POP(t.bed_temp_c) AS bed_temp_c_std,
    AVG(t.flow_rate_pct) AS flow_rate_pct_avg,
    STDDEV_POP(t.flow_rate_pct) AS flow_rate_pct_std,
    AVG(t.z_offset_mm) AS z_offset_mm_avg,
    STDDEV_POP(t.z_offset_mm) AS z_offset_mm_std,
    AVG(t.spindle_amp) AS spindle_amp_avg,
    STDDEV_POP(t.spindle_amp) AS spindle_amp_std
FROM sensor_telemetry t
JOIN inspection_sessions s ON s.session_id = t.session_id
WHERE s.process_type = %s AND s.status = %s
"""

_SQL_INSERT_EXEMPLAR = """
INSERT INTO fewshot_exemplars (exemplar_id, defect_name, crop_uri, clip_emb, created_at)
VALUES (%s, %s, %s, %s, %s)
RETURNING exemplar_id, defect_name, crop_uri, created_at
"""

_SQL_GET_EXEMPLAR = """
SELECT exemplar_id, defect_name, crop_uri, created_at
FROM fewshot_exemplars
WHERE exemplar_id = %s
"""

_SQL_INSERT_DETECTION = """
INSERT INTO anomaly_detections (
    det_id, session_id, exemplar_id, bbox_jsonb, score, overlay_uri, visual_emb, created_at
)
VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
RETURNING det_id, session_id, exemplar_id, bbox_jsonb, score, overlay_uri, created_at
"""

_SQL_LIST_DETECTIONS = """
SELECT det_id, session_id, exemplar_id, bbox_jsonb, score, overlay_uri, created_at
FROM anomaly_detections
WHERE session_id = %s
ORDER BY created_at DESC, det_id ASC
"""

_SQL_INSERT_CHUNK = """
INSERT INTO rag_chunks (chunk_id, doc_title, page_no, content_text, text_emb)
VALUES (%s, %s, %s, %s, %s)
ON CONFLICT (doc_title, page_no, md5(content_text)) DO NOTHING
"""

_RRF_K = 60.0
_HYBRID_MIN_CANDIDATES = 20

_SQL_SEARCH_CHUNKS = """
SELECT chunk_id, doc_title, page_no, content_text,
       1.0 - (text_emb <=> %s) AS similarity
FROM rag_chunks
ORDER BY text_emb <=> %s ASC, chunk_id ASC
LIMIT %s
"""

_SQL_SEARCH_CHUNKS_HYBRID = """
WITH q AS (
    SELECT plainto_tsquery('simple', %s) AS tsq
),
vec_candidates AS (
    SELECT chunk_id,
           text_emb <=> %s AS dist
    FROM rag_chunks
    ORDER BY text_emb <=> %s ASC, chunk_id ASC
    LIMIT %s
),
vec_top AS (
    SELECT chunk_id,
           ROW_NUMBER() OVER (ORDER BY dist ASC, chunk_id ASC) AS rank
    FROM vec_candidates
),
fts_candidates AS (
    SELECT c.chunk_id,
           ts_rank_cd(to_tsvector('simple', c.content_text), q.tsq) AS fts_rank
    FROM rag_chunks c
    CROSS JOIN q
    WHERE to_tsvector('simple', c.content_text) @@ q.tsq
    ORDER BY fts_rank DESC, c.chunk_id ASC
    LIMIT %s
),
fts_top AS (
    SELECT chunk_id,
           ROW_NUMBER() OVER (ORDER BY fts_rank DESC, chunk_id ASC) AS rank
    FROM fts_candidates
),
fused AS (
    SELECT COALESCE(v.chunk_id, f.chunk_id) AS chunk_id,
           COALESCE(
               1.0::double precision / (%s::double precision + v.rank),
               0.0::double precision
           ) + COALESCE(
               1.0::double precision / (%s::double precision + f.rank),
               0.0::double precision
           ) AS rrf_score
    FROM vec_top v
    FULL OUTER JOIN fts_top f ON v.chunk_id = f.chunk_id
)
SELECT c.chunk_id,
       c.doc_title,
       c.page_no,
       c.content_text,
       1.0 - (c.text_emb <=> %s) AS similarity
FROM fused
JOIN rag_chunks c ON c.chunk_id = fused.chunk_id
ORDER BY fused.rrf_score DESC, (c.text_emb <=> %s) ASC, c.chunk_id ASC
LIMIT %s
"""

_SQL_INSERT_SKILL = """
INSERT INTO skill_registry (
    skill_id, name, version, mcp_uri, description, requires, risk_level,
    exemplar_id, body_md, cp_score, desc_emb, created_at
)
VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
RETURNING skill_id, name, version, mcp_uri, description, requires, risk_level,
          exemplar_id, body_md, cp_score, created_at
"""

_SQL_SEMVER_ORDER_DESC = (
    "split_part(version, '.', 1)::int DESC,\n"
    "    split_part(version, '.', 2)::int DESC,\n"
    "    split_part(version, '.', 3)::int DESC"
)

_SQL_GET_LATEST_SKILL = f"""
SELECT skill_id, name, version, mcp_uri, description, requires, risk_level,
       exemplar_id, body_md, cp_score, created_at
FROM skill_registry
WHERE name = %s
ORDER BY
    {_SQL_SEMVER_ORDER_DESC}
LIMIT 1
"""

_SQL_LIST_LATEST_SKILLS = f"""
WITH latest_skills AS (
    SELECT DISTINCT ON (name)
           skill_id, name, version, mcp_uri, description, requires, risk_level,
           exemplar_id, body_md, cp_score, created_at
    FROM skill_registry
    ORDER BY
        name,
        {_SQL_SEMVER_ORDER_DESC}
)
SELECT skill_id, name, version, mcp_uri, description, requires, risk_level,
       exemplar_id, body_md, cp_score, created_at
FROM latest_skills
ORDER BY name ASC
"""

_SQL_SEARCH_LATEST_SKILLS = f"""
WITH latest_skills AS (
    SELECT DISTINCT ON (name)
           skill_id, name, version, mcp_uri, description, requires, risk_level,
           exemplar_id, body_md, cp_score, desc_emb, created_at
    FROM skill_registry
    ORDER BY
        name,
        {_SQL_SEMVER_ORDER_DESC}
)
SELECT skill_id, name, version, mcp_uri, description, requires, risk_level,
       exemplar_id, body_md, cp_score, created_at,
       1.0 - (desc_emb <=> %s) AS similarity
FROM latest_skills
ORDER BY desc_emb <=> %s ASC
LIMIT %s
"""

_SQL_INSERT_AUDIT_LOG = """
INSERT INTO action_audit_logs (
    audit_id, session_id, skill_id, router_backend, risk_level, approved,
    tool_trace_jsonb, created_at
)
VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
RETURNING audit_id, session_id, skill_id, router_backend, risk_level, approved,
          tool_trace_jsonb, created_at
"""

_SQL_LIST_AUDIT_LOGS_ALL = """
SELECT audit_id, session_id, skill_id, router_backend, risk_level, approved,
       tool_trace_jsonb, created_at
FROM action_audit_logs
ORDER BY created_at DESC, audit_id ASC
LIMIT %s
"""

_SQL_LIST_AUDIT_LOGS_BY_SESSION = """
SELECT audit_id, session_id, skill_id, router_backend, risk_level, approved,
       tool_trace_jsonb, created_at
FROM action_audit_logs
WHERE session_id = %s
ORDER BY created_at DESC, audit_id ASC
LIMIT %s
"""

_SQL_TRUNCATE_ALL = """
TRUNCATE TABLE
    action_audit_logs,
    skill_registry,
    rag_chunks,
    anomaly_detections,
    fewshot_exemplars,
    sensor_telemetry,
    inspection_sessions
RESTART IDENTITY CASCADE
"""


def _as_vector(emb: Sequence[float], expected_dim: int) -> Vector:
    if len(emb) != expected_dim:
        raise ValidationError(
            f"Expected embedding dimension {expected_dim}, got {len(emb)}"
        )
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


class Repository:
    """Data access object for the 7-table EvoSkill PostgreSQL/pgvector schema."""

    def __init__(self, database_url: str) -> None:
        self._database_url = database_url

    @contextmanager
    def _cursor(self) -> Iterator[psycopg.Cursor[dict[str, Any]]]:
        try:
            with psycopg.connect(self._database_url, row_factory=dict_row) as conn:
                register_vector(conn)
                with conn.cursor() as cur:
                    yield cur
        except (
            psycopg.errors.UniqueViolation,
            psycopg.errors.ForeignKeyViolation,
            psycopg.errors.DataError,
        ) as exc:
            raise ValidationError(f"Database constraint violation: {exc}") from exc
        except psycopg.Error as exc:
            logger.error("Database operation failed: %s", exc)
            raise BackendError(f"Database error: {exc}") from exc

    def _fetch_one[T](
        self,
        sql: str,
        params: Sequence[Any],
        mapper: Callable[[dict[str, Any]], T],
        not_found: str,
    ) -> T:
        with self._cursor() as cur:
            cur.execute(sql, params)
            row = cur.fetchone()
        if row is None:
            raise NotFoundError(not_found)
        return mapper(row)

    # --- inspection_sessions ------------------------------------------------

    @staticmethod
    def _insert_session(
        cur: psycopg.Cursor[dict[str, Any]], session: InspectionSession
    ) -> InspectionSession:
        cur.execute(
            _SQL_INSERT_SESSION,
            (
                session.session_id,
                session.asset_code,
                session.process_type,
                session.image_uri,
                session.status.value,
                session.created_at,
            ),
        )
        row = cur.fetchone()
        assert row is not None
        return _row_to_session(row)

    @staticmethod
    def _insert_readings(
        cur: psycopg.Cursor[dict[str, Any]], readings: Sequence[SensorReading]
    ) -> None:
        if not readings:
            return
        cur.executemany(
            _SQL_INSERT_READING,
            [
                (
                    r.reading_id,
                    r.session_id,
                    r.ts,
                    r.bed_temp_c,
                    r.flow_rate_pct,
                    r.z_offset_mm,
                    r.spindle_amp,
                )
                for r in readings
            ],
        )

    def create_session(self, session: InspectionSession) -> InspectionSession:
        with self._cursor() as cur:
            return self._insert_session(cur, session)

    def create_session_with_readings(
        self,
        session: InspectionSession,
        readings: Sequence[SensorReading],
    ) -> InspectionSession:
        """Insert a session and its readings in one transaction (all or nothing)."""
        with self._cursor() as cur:
            created = self._insert_session(cur, session)
            self._insert_readings(cur, readings)
        return created

    def get_session(self, session_id: UUID) -> InspectionSession:
        return self._fetch_one(
            _SQL_GET_SESSION,
            (session_id,),
            _row_to_session,
            f"Session not found: {session_id}",
        )

    def list_sessions(self) -> list[InspectionSession]:
        with self._cursor() as cur:
            cur.execute(_SQL_LIST_SESSIONS)
            rows = cur.fetchall()
        return [_row_to_session(row) for row in rows]

    def find_session_by_image_uri(self, image_uri: str) -> InspectionSession | None:
        with self._cursor() as cur:
            cur.execute(_SQL_FIND_SESSION_BY_IMAGE_URI, (image_uri,))
            row = cur.fetchone()
        return _row_to_session(row) if row is not None else None

    def set_session_status(self, session_id: UUID, status: SessionStatus) -> InspectionSession:
        return self._fetch_one(
            _SQL_SET_SESSION_STATUS,
            (status.value, session_id),
            _row_to_session,
            f"Session not found: {session_id}",
        )

    # --- sensor_telemetry ---------------------------------------------------

    def add_readings(self, readings: Sequence[SensorReading]) -> None:
        if not readings:
            return
        with self._cursor() as cur:
            self._insert_readings(cur, readings)

    def list_readings(self, session_id: UUID) -> list[SensorReading]:
        with self._cursor() as cur:
            cur.execute(_SQL_LIST_READINGS, (session_id,))
            rows = cur.fetchall()
        return [_row_to_reading(row) for row in rows]

    def reference_ranges(self, process_type: str) -> dict[Metric, tuple[float, float]]:
        with self._cursor() as cur:
            cur.execute(_SQL_REFERENCE_RANGES, (process_type, SessionStatus.GOOD.value))
            row = cur.fetchone()
        if row is None:
            return {}
        ranges: dict[Metric, tuple[float, float]] = {}
        for metric in Metric:
            avg_val = row[f"{metric.value}_avg"]
            if avg_val is None:
                continue
            mean = float(avg_val)
            std = float(row[f"{metric.value}_std"] or 0.0)
            ranges[metric] = (mean - 3.0 * std, mean + 3.0 * std)
        return ranges

    # --- fewshot_exemplars --------------------------------------------------

    def create_exemplar(self, exemplar: Exemplar, clip_emb: Sequence[float]) -> Exemplar:
        vec = _as_vector(clip_emb, IMAGE_DIM)
        with self._cursor() as cur:
            cur.execute(
                _SQL_INSERT_EXEMPLAR,
                (
                    exemplar.exemplar_id,
                    exemplar.defect_name,
                    exemplar.crop_uri,
                    vec,
                    exemplar.created_at,
                ),
            )
            row = cur.fetchone()
        assert row is not None
        return _row_to_exemplar(row)

    def get_exemplar(self, exemplar_id: UUID) -> Exemplar:
        return self._fetch_one(
            _SQL_GET_EXEMPLAR,
            (exemplar_id,),
            _row_to_exemplar,
            f"Exemplar not found: {exemplar_id}",
        )

    # --- anomaly_detections -------------------------------------------------

    def add_detection(self, detection: Detection, visual_emb: Sequence[float]) -> Detection:
        vec = _as_vector(visual_emb, IMAGE_DIM)
        with self._cursor() as cur:
            cur.execute(
                _SQL_INSERT_DETECTION,
                (
                    detection.det_id,
                    detection.session_id,
                    detection.exemplar_id,
                    Jsonb(detection.bbox.model_dump(mode="json")),
                    detection.score,
                    detection.overlay_uri,
                    vec,
                    detection.created_at,
                ),
            )
            row = cur.fetchone()
        assert row is not None
        return _row_to_detection(row)

    def list_detections(self, session_id: UUID) -> list[Detection]:
        with self._cursor() as cur:
            cur.execute(_SQL_LIST_DETECTIONS, (session_id,))
            rows = cur.fetchall()
        return [_row_to_detection(row) for row in rows]

    # --- rag_chunks ---------------------------------------------------------

    def add_chunks(self, chunks: Sequence[tuple[RagChunk, Sequence[float]]]) -> None:
        if not chunks:
            return
        params = [
            (
                chunk.chunk_id,
                chunk.doc_title,
                chunk.page_no,
                chunk.content_text,
                _as_vector(emb, TEXT_DIM),
            )
            for chunk, emb in chunks
        ]
        with self._cursor() as cur:
            cur.executemany(_SQL_INSERT_CHUNK, params)

    def search_chunks(
        self,
        emb: Sequence[float],
        top_k: int = 3,
        query_text: str | None = None,
    ) -> list[RagHit]:
        if top_k < 0:
            raise ValidationError("top_k must be non-negative")
        vec = _as_vector(emb, TEXT_DIM)
        if top_k == 0:
            return []
        clean_query = query_text.strip() if query_text is not None else ""
        with self._cursor() as cur:
            if clean_query:
                candidate_k = max(top_k * 5, _HYBRID_MIN_CANDIDATES)
                cur.execute(
                    _SQL_SEARCH_CHUNKS_HYBRID,
                    (
                        clean_query,
                        vec,
                        vec,
                        candidate_k,
                        candidate_k,
                        _RRF_K,
                        _RRF_K,
                        vec,
                        vec,
                        top_k,
                    ),
                )
            else:
                cur.execute(_SQL_SEARCH_CHUNKS, (vec, vec, top_k))
            rows = cur.fetchall()
        return [
            RagHit(
                chunk=RagChunk(
                    chunk_id=row["chunk_id"],
                    doc_title=row["doc_title"],
                    page_no=row["page_no"],
                    content_text=row["content_text"],
                ),
                similarity=float(row["similarity"]),
            )
            for row in rows
        ]

    # --- skill_registry -----------------------------------------------------

    def publish_skill(self, skill: Skill, desc_emb: Sequence[float]) -> Skill:
        parsed_spec, _ = parse_skill_md(skill.body_md)
        if parsed_spec != skill.spec:
            raise ValidationError(
                "Skill.body_md frontmatter spec does not match Skill.spec"
            )
        vec = _as_vector(desc_emb, TEXT_DIM)
        with self._cursor() as cur:
            cur.execute(
                _SQL_INSERT_SKILL,
                (
                    skill.skill_id,
                    skill.spec.name,
                    skill.spec.version,
                    skill.mcp_uri,
                    skill.spec.description,
                    list(skill.spec.requires),
                    skill.spec.risk_level.value,
                    skill.spec.exemplar_id,
                    skill.body_md,
                    skill.cp_score,
                    vec,
                    skill.created_at,
                ),
            )
            row = cur.fetchone()
        assert row is not None
        return _row_to_skill(row)

    def get_skill(self, name: str) -> Skill:
        return self._fetch_one(
            _SQL_GET_LATEST_SKILL,
            (name,),
            _row_to_skill,
            f"Skill not found: {name}",
        )

    def list_skills(self) -> list[Skill]:
        with self._cursor() as cur:
            cur.execute(_SQL_LIST_LATEST_SKILLS)
            rows = cur.fetchall()
        return [_row_to_skill(row) for row in rows]

    def search_skills(self, emb: Sequence[float], top_k: int = 5) -> list[tuple[Skill, float]]:
        if top_k < 0:
            raise ValidationError("top_k must be non-negative")
        vec = _as_vector(emb, TEXT_DIM)
        if top_k == 0:
            return []
        with self._cursor() as cur:
            cur.execute(_SQL_SEARCH_LATEST_SKILLS, (vec, vec, top_k))
            rows = cur.fetchall()
        return [(_row_to_skill(row), float(row["similarity"])) for row in rows]

    # --- action_audit_logs --------------------------------------------------

    def add_audit_log(self, log: AuditLog) -> AuditLog:
        with self._cursor() as cur:
            cur.execute(
                _SQL_INSERT_AUDIT_LOG,
                (
                    log.audit_id,
                    log.session_id,
                    log.skill_id,
                    log.router_backend,
                    log.risk_level.value,
                    log.approved,
                    Jsonb(log.tool_trace),
                    log.created_at,
                ),
            )
            row = cur.fetchone()
        assert row is not None
        return _row_to_audit_log(row)

    def list_audit_logs(
        self,
        session_id: UUID | None = None,
        limit: int = 100,
    ) -> list[AuditLog]:
        if limit < 0:
            raise ValidationError("limit must be non-negative")
        if limit == 0:
            return []
        with self._cursor() as cur:
            if session_id is not None:
                cur.execute(_SQL_LIST_AUDIT_LOGS_BY_SESSION, (session_id, limit))
            else:
                cur.execute(_SQL_LIST_AUDIT_LOGS_ALL, (limit,))
            rows = cur.fetchall()
        return [_row_to_audit_log(row) for row in rows]

    # --- maintenance --------------------------------------------------------

    def reset(self) -> None:
        """Truncate all 7 EvoSkill tables cleanly."""
        with self._cursor() as cur:
            cur.execute(_SQL_TRUNCATE_ALL)
