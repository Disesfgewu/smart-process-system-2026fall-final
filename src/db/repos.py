"""PostgreSQL + pgvector repositories (with machine_repos.py, the SQL boundary of 12 tables)."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import UUID

import psycopg
from psycopg.types.json import Jsonb

from src.core.errors import NotFoundError, ValidationError
from src.db.base import BaseRepository
from src.db.machine_repos import MachineReadingRepository, MaintenanceTicketRepository
from src.db.mappers import (
    _as_vector,
    _row_to_audit_log,
    _row_to_calibration,
    _row_to_detection,
    _row_to_exemplar,
    _row_to_observation,
    _row_to_rag_hit,
    _row_to_reading,
    _row_to_session,
    _row_to_skill,
    _row_to_skill_hit,
)
from src.db.models import (
    AuditLog,
    CalibrationScope,
    Detection,
    Exemplar,
    ImageEmbedding,
    InspectionSession,
    MachineReading,
    MachineWindowStats,
    MaintenanceTicket,
    ObservationKey,
    RagChunk,
    RagHit,
    ScoreCalibration,
    SensorReading,
    Skill,
    VlmObservation,
)
from src.schemas.common import IMAGE_DIM, TEXT_DIM, Metric, SessionStatus
from src.schemas.machine import FailureEvent, MachineFailureCount
from src.schemas.skill import parse_skill_md

_RRF_K = 60.0
_HYBRID_MIN_CANDIDATES = 20
SCHEMA_PATH = Path(__file__).resolve().parent / "schema.sql"

_SQL_INSERT_SESSION = """
INSERT INTO inspection_sessions (
    session_id, asset_code, process_type, image_uri, status, created_at
)
VALUES (%s, %s, %s, %s, %s, %s)
RETURNING session_id, asset_code, process_type, image_uri, status, created_at
"""
_SQL_GET_SESSION = """
SELECT session_id, asset_code, process_type, image_uri, status, created_at
FROM inspection_sessions WHERE session_id = %s
"""
_SQL_LIST_SESSIONS = """
SELECT session_id, asset_code, process_type, image_uri, status, created_at
FROM inspection_sessions ORDER BY created_at DESC, session_id ASC
"""
_SQL_FIND_SESSION_BY_IMAGE_URI = """
SELECT session_id, asset_code, process_type, image_uri, status, created_at
FROM inspection_sessions WHERE image_uri = %s
"""
_SQL_FIND_SESSION_BY_ASSET_CODE = """
SELECT session_id, asset_code, process_type, image_uri, status, created_at
FROM inspection_sessions WHERE asset_code = %s
ORDER BY created_at ASC, session_id ASC LIMIT 1
"""
_SQL_SET_SESSION_STATUS = """
UPDATE inspection_sessions SET status = %s WHERE session_id = %s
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
FROM sensor_telemetry WHERE session_id = %s ORDER BY ts ASC, reading_id ASC
"""
_SQL_REFERENCE_RANGES = """
SELECT
    AVG(t.bed_temp_c) AS bed_temp_c_avg, STDDEV_POP(t.bed_temp_c) AS bed_temp_c_std,
    AVG(t.flow_rate_pct) AS flow_rate_pct_avg, STDDEV_POP(t.flow_rate_pct) AS flow_rate_pct_std,
    AVG(t.z_offset_mm) AS z_offset_mm_avg, STDDEV_POP(t.z_offset_mm) AS z_offset_mm_std,
    AVG(t.spindle_amp) AS spindle_amp_avg, STDDEV_POP(t.spindle_amp) AS spindle_amp_std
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
FROM fewshot_exemplars WHERE exemplar_id = %s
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
FROM anomaly_detections WHERE session_id = %s ORDER BY created_at DESC, det_id ASC
"""

_SQL_INSERT_CHUNK = """
INSERT INTO rag_chunks (chunk_id, doc_title, page_no, content_text, text_emb)
VALUES (%s, %s, %s, %s, %s)
ON CONFLICT (doc_title, page_no, md5(content_text)) DO NOTHING
"""
# Chunk searches are templates: {where} / {and_where} is empty, or limits doc_title to a prefix
# (``_TITLE_PREFIX_FILTER``, one extra parameter placed right after the query vector / text).
_TITLE_PREFIX_FILTER = "starts_with(doc_title, %s)"
_SQL_SEARCH_CHUNKS_TEMPLATE = """
SELECT chunk_id, doc_title, page_no, content_text, 1.0 - (text_emb <=> %s) AS similarity
FROM rag_chunks {where} ORDER BY text_emb <=> %s ASC, chunk_id ASC LIMIT %s
"""
_SQL_SEARCH_CHUNKS_HYBRID_TEMPLATE = """
WITH q AS (
    SELECT plainto_tsquery('simple', %s) AS tsq
),
vec_candidates AS (
    SELECT chunk_id, text_emb <=> %s AS dist
    FROM rag_chunks {where} ORDER BY text_emb <=> %s ASC, chunk_id ASC LIMIT %s
),
vec_top AS (
    SELECT chunk_id, ROW_NUMBER() OVER (ORDER BY dist ASC, chunk_id ASC) AS rank
    FROM vec_candidates
),
fts_candidates AS (
    SELECT c.chunk_id, ts_rank_cd(to_tsvector('simple', c.content_text), q.tsq) AS fts_rank
    FROM rag_chunks c CROSS JOIN q
    WHERE to_tsvector('simple', c.content_text) @@ q.tsq {and_where}
    ORDER BY fts_rank DESC, c.chunk_id ASC LIMIT %s
),
fts_top AS (
    SELECT chunk_id, ROW_NUMBER() OVER (ORDER BY fts_rank DESC, chunk_id ASC) AS rank
    FROM fts_candidates
),
fused AS (
    SELECT COALESCE(v.chunk_id, f.chunk_id) AS chunk_id,
           COALESCE(1.0::double precision / (%s::double precision + v.rank), 0.0::double precision)
           + COALESCE(
               1.0::double precision / (%s::double precision + f.rank),
               0.0::double precision
           ) AS rrf_score
    FROM vec_top v FULL OUTER JOIN fts_top f ON v.chunk_id = f.chunk_id
)
SELECT c.chunk_id, c.doc_title, c.page_no, c.content_text,
       1.0 - (c.text_emb <=> %s) AS similarity
FROM fused JOIN rag_chunks c ON c.chunk_id = fused.chunk_id
ORDER BY fused.rrf_score DESC, (c.text_emb <=> %s) ASC, c.chunk_id ASC LIMIT %s
"""
_SQL_SEARCH_CHUNKS = _SQL_SEARCH_CHUNKS_TEMPLATE.format(where="")
_SQL_SEARCH_CHUNKS_PREFIX = _SQL_SEARCH_CHUNKS_TEMPLATE.format(
    where=f"WHERE {_TITLE_PREFIX_FILTER}"
)
_SQL_SEARCH_CHUNKS_HYBRID = _SQL_SEARCH_CHUNKS_HYBRID_TEMPLATE.format(where="", and_where="")
_SQL_SEARCH_CHUNKS_HYBRID_PREFIX = _SQL_SEARCH_CHUNKS_HYBRID_TEMPLATE.format(
    where=f"WHERE {_TITLE_PREFIX_FILTER}", and_where=f"AND c.{_TITLE_PREFIX_FILTER}"
)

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
FROM skill_registry WHERE name = %s
ORDER BY {_SQL_SEMVER_ORDER_DESC} LIMIT 1
"""
_SQL_LIST_LATEST_SKILLS = f"""
WITH latest_skills AS (
    SELECT DISTINCT ON (name)
           skill_id, name, version, mcp_uri, description, requires, risk_level,
           exemplar_id, body_md, cp_score, created_at
    FROM skill_registry ORDER BY name, {_SQL_SEMVER_ORDER_DESC}
)
SELECT skill_id, name, version, mcp_uri, description, requires, risk_level,
       exemplar_id, body_md, cp_score, created_at
FROM latest_skills ORDER BY name ASC
"""
_SQL_SEARCH_LATEST_SKILLS = f"""
WITH latest_skills AS (
    SELECT DISTINCT ON (name)
           skill_id, name, version, mcp_uri, description, requires, risk_level,
           exemplar_id, body_md, cp_score, desc_emb, created_at
    FROM skill_registry ORDER BY name, {_SQL_SEMVER_ORDER_DESC}
)
SELECT skill_id, name, version, mcp_uri, description, requires, risk_level,
       exemplar_id, body_md, cp_score, created_at,
       1.0 - (desc_emb <=> %s) AS similarity
FROM latest_skills ORDER BY desc_emb <=> %s ASC LIMIT %s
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
FROM action_audit_logs ORDER BY created_at DESC, audit_id ASC LIMIT %s
"""
_SQL_LIST_AUDIT_LOGS_BY_SESSION = """
SELECT audit_id, session_id, skill_id, router_backend, risk_level, approved,
       tool_trace_jsonb, created_at
FROM action_audit_logs WHERE session_id = %s ORDER BY created_at DESC, audit_id ASC LIMIT %s
"""
_SQL_UPSERT_IMAGE_EMBEDDING = """
INSERT INTO image_embeddings (dataset, sample_id, model_id, sha256, embedding, created_at)
VALUES (%s, %s, %s, %s, %s, %s)
ON CONFLICT (dataset, sample_id, model_id)
DO UPDATE SET sha256 = EXCLUDED.sha256, embedding = EXCLUDED.embedding,
              created_at = EXCLUDED.created_at
"""
_SQL_LIST_IMAGE_EMBEDDINGS = """
SELECT dataset, sample_id, model_id, sha256, created_at
FROM image_embeddings WHERE dataset = %s AND model_id = %s ORDER BY sample_id ASC
"""
_SQL_GET_IMAGE_VECTOR = """
SELECT embedding FROM image_embeddings
WHERE dataset = %s AND sample_id = %s AND model_id = %s
"""
# Iterative HNSW scans keep returning neighbours until the pool filter is satisfied.
_SQL_HNSW_ITERATIVE = "SET LOCAL hnsw.iterative_scan = strict_order"
_SQL_NEAREST_IMAGES = """
SELECT sample_id, 1.0 - (embedding <=> %s) AS similarity
FROM image_embeddings
WHERE dataset = %s AND model_id = %s AND sample_id = ANY(%s)
ORDER BY embedding <=> %s ASC, sample_id ASC LIMIT %s
"""

_OBSERVATION_KEY_COLUMNS = (
    "query_sha256, reference_sha256, exemplar_sha256, checklist_sha256, "
    "prompt_version, provider, model_name, effort"
)
_OBSERVATION_COLUMNS = (
    f"observation_id, {_OBSERVATION_KEY_COLUMNS}, defect, confidence, anomaly_score, "
    "reason, backend, created_at"
)
_SQL_GET_OBSERVATION = f"""
SELECT {_OBSERVATION_COLUMNS} FROM vlm_observations
WHERE query_sha256 = %s AND reference_sha256 = %s AND exemplar_sha256 = %s
  AND checklist_sha256 = %s AND prompt_version = %s AND provider = %s
  AND model_name = %s AND effort = %s
"""
_SQL_INSERT_OBSERVATION = f"""
INSERT INTO vlm_observations ({_OBSERVATION_COLUMNS})
VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
ON CONFLICT ({_OBSERVATION_KEY_COLUMNS}) DO NOTHING
"""

_CALIBRATION_COLUMNS = (
    "calibration_id, scorer, checklist_sha256, provider, model_name, effort, reference_policy, "
    "exemplar_sha256, prompt_version, reference_id, "
    "method, threshold, dataset, category, sample_ids, created_at"
)
_SQL_INSERT_CALIBRATION = f"""
INSERT INTO score_calibrations ({_CALIBRATION_COLUMNS})
VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
RETURNING {_CALIBRATION_COLUMNS}
"""
_SQL_LATEST_CALIBRATION = f"""
SELECT {_CALIBRATION_COLUMNS} FROM score_calibrations
WHERE scorer = %s AND checklist_sha256 IS NOT DISTINCT FROM %s
  AND provider IS NOT DISTINCT FROM %s AND model_name IS NOT DISTINCT FROM %s
  AND effort IS NOT DISTINCT FROM %s AND reference_policy IS NOT DISTINCT FROM %s
  AND exemplar_sha256 IS NOT DISTINCT FROM %s AND prompt_version IS NOT DISTINCT FROM %s
  AND reference_id IS NOT DISTINCT FROM %s
  AND (%s::text IS NULL OR category = %s)
ORDER BY created_at DESC, calibration_id DESC LIMIT 1
"""
_SQL_LIST_CALIBRATIONS = f"""
SELECT {_CALIBRATION_COLUMNS} FROM score_calibrations
ORDER BY created_at DESC, calibration_id DESC LIMIT %s
"""

_SQL_TRUNCATE_ALL = """
TRUNCATE TABLE
    action_audit_logs, skill_registry, rag_chunks, anomaly_detections,
    fewshot_exemplars, sensor_telemetry, inspection_sessions, machine_readings,
    maintenance_tickets
RESTART IDENTITY CASCADE
"""


def _insert_readings_on_cursor(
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


class SessionRepository(BaseRepository):
    """Repository for `inspection_sessions` aggregate."""

    @staticmethod
    def _insert_on_cursor(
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

    def create(self, session: InspectionSession) -> InspectionSession:
        with self._cursor() as cur:
            return self._insert_on_cursor(cur, session)

    def create_with_readings(
        self, session: InspectionSession, readings: Sequence[SensorReading]
    ) -> InspectionSession:
        """Insert a session and its readings in one transaction (all or nothing)."""
        with self._cursor() as cur:
            created = self._insert_on_cursor(cur, session)
            _insert_readings_on_cursor(cur, readings)
        return created

    def get(self, session_id: UUID) -> InspectionSession:
        return self._fetch_one(
            _SQL_GET_SESSION, (session_id,), _row_to_session, f"Session not found: {session_id}"
        )

    def list(self) -> list[InspectionSession]:
        return self._fetch_all(_SQL_LIST_SESSIONS, (), _row_to_session)

    def find_by_image_uri(self, image_uri: str) -> InspectionSession | None:
        return self._fetch_optional(_SQL_FIND_SESSION_BY_IMAGE_URI, (image_uri,), _row_to_session)

    def find_by_asset_code(self, asset_code: str) -> InspectionSession | None:
        """Oldest session carrying asset_code, if any."""
        return self._fetch_optional(
            _SQL_FIND_SESSION_BY_ASSET_CODE, (asset_code,), _row_to_session
        )

    def set_status(self, session_id: UUID, status: SessionStatus) -> InspectionSession:
        return self._fetch_one(
            _SQL_SET_SESSION_STATUS,
            (status.value, session_id),
            _row_to_session,
            f"Session not found: {session_id}",
        )


class SensorRepository(BaseRepository):
    """Repository for `sensor_telemetry` aggregate."""

    def add_readings(self, readings: Sequence[SensorReading]) -> None:
        if not readings:
            return
        with self._cursor() as cur:
            _insert_readings_on_cursor(cur, readings)

    def list_readings(self, session_id: UUID) -> list[SensorReading]:
        return self._fetch_all(_SQL_LIST_READINGS, (session_id,), _row_to_reading)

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


class ExemplarRepository(BaseRepository):
    """Repository for `fewshot_exemplars` aggregate."""

    def create(self, exemplar: Exemplar, clip_emb: Sequence[float]) -> Exemplar:
        vec = _as_vector(clip_emb, IMAGE_DIM)
        return self._insert_returning(
            _SQL_INSERT_EXEMPLAR,
            (
                exemplar.exemplar_id,
                exemplar.defect_name,
                exemplar.crop_uri,
                vec,
                exemplar.created_at,
            ),
            _row_to_exemplar,
        )

    def get(self, exemplar_id: UUID) -> Exemplar:
        return self._fetch_one(
            _SQL_GET_EXEMPLAR,
            (exemplar_id,),
            _row_to_exemplar,
            f"Exemplar not found: {exemplar_id}",
        )


class DetectionRepository(BaseRepository):
    """Repository for `anomaly_detections` aggregate."""

    def add(self, detection: Detection, visual_emb: Sequence[float]) -> Detection:
        vec = _as_vector(visual_emb, IMAGE_DIM)
        return self._insert_returning(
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
            _row_to_detection,
        )

    def list(self, session_id: UUID) -> list[Detection]:
        return self._fetch_all(_SQL_LIST_DETECTIONS, (session_id,), _row_to_detection)


class RagRepository(BaseRepository):
    """Repository for `rag_chunks` aggregate."""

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
        title_prefix: str | None = None,
    ) -> list[RagHit]:
        """Top-k chunks: vector order, or vector+FTS RRF fusion when query_text is given.

        ``title_prefix`` restricts the search to documents whose title starts with it.
        """
        if top_k < 0:
            raise ValidationError("top_k must be non-negative")
        vec = _as_vector(emb, TEXT_DIM)
        if top_k == 0:
            return []
        prefix = (title_prefix,) if title_prefix else ()
        clean_query = query_text.strip() if query_text is not None else ""
        with self._cursor() as cur:
            if prefix:
                # A filtered HNSW scan keeps going until enough rows pass the prefix filter.
                cur.execute(_SQL_HNSW_ITERATIVE)
            if clean_query:
                candidate_k = max(top_k * 5, _HYBRID_MIN_CANDIDATES)
                sql = _SQL_SEARCH_CHUNKS_HYBRID_PREFIX if prefix else _SQL_SEARCH_CHUNKS_HYBRID
                params: tuple[Any, ...] = (
                    (clean_query, vec, *prefix, vec, candidate_k)
                    + (*prefix, candidate_k, _RRF_K, _RRF_K, vec, vec, top_k)
                )
            else:
                sql = _SQL_SEARCH_CHUNKS_PREFIX if prefix else _SQL_SEARCH_CHUNKS
                params = (vec, *prefix, vec, top_k)
            cur.execute(sql, params)
            rows = cur.fetchall()
        return [_row_to_rag_hit(row) for row in rows]


class SkillRepository(BaseRepository):
    """Repository for `skill_registry` aggregate."""

    def publish(self, skill: Skill, desc_emb: Sequence[float]) -> Skill:
        parsed_spec, _ = parse_skill_md(skill.body_md)
        if parsed_spec != skill.spec:
            raise ValidationError("Skill.body_md frontmatter spec does not match Skill.spec")
        vec = _as_vector(desc_emb, TEXT_DIM)
        return self._insert_returning(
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
            _row_to_skill,
        )

    def get(self, name: str) -> Skill:
        return self._fetch_one(
            _SQL_GET_LATEST_SKILL, (name,), _row_to_skill, f"Skill not found: {name}"
        )

    def list(self) -> list[Skill]:
        return self._fetch_all(_SQL_LIST_LATEST_SKILLS, (), _row_to_skill)

    def search(self, emb: Sequence[float], top_k: int = 5) -> list[tuple[Skill, float]]:
        if top_k < 0:
            raise ValidationError("top_k must be non-negative")
        vec = _as_vector(emb, TEXT_DIM)
        if top_k == 0:
            return []
        return self._fetch_all(_SQL_SEARCH_LATEST_SKILLS, (vec, vec, top_k), _row_to_skill_hit)


class AuditRepository(BaseRepository):
    """Repository for `action_audit_logs` aggregate."""

    def add(self, log: AuditLog) -> AuditLog:
        return self._insert_returning(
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
            _row_to_audit_log,
        )

    def list(self, session_id: UUID | None = None, limit: int = 100) -> list[AuditLog]:
        if limit < 0:
            raise ValidationError("limit must be non-negative")
        if limit == 0:
            return []
        if session_id is not None:
            return self._fetch_all(
                _SQL_LIST_AUDIT_LOGS_BY_SESSION, (session_id, limit), _row_to_audit_log
            )
        return self._fetch_all(_SQL_LIST_AUDIT_LOGS_ALL, (limit,), _row_to_audit_log)


class ImageEmbeddingRepository(BaseRepository):
    """Repository for `image_embeddings` aggregate (pgvector HNSW cosine)."""

    def upsert(self, rows: Sequence[tuple[ImageEmbedding, Sequence[float]]]) -> None:
        if not rows:
            return
        params = [
            (e.dataset, e.sample_id, e.model_id, e.sha256, _as_vector(vec, IMAGE_DIM), e.created_at)
            for e, vec in rows
        ]
        with self._cursor() as cur:
            cur.executemany(_SQL_UPSERT_IMAGE_EMBEDDING, params)

    def list(self, dataset: str, model_id: str) -> list[ImageEmbedding]:
        return self._fetch_all(
            _SQL_LIST_IMAGE_EMBEDDINGS, (dataset, model_id), lambda row: ImageEmbedding(**row)
        )

    def nearest(
        self,
        dataset: str,
        sample_id: str,
        model_id: str,
        candidates: Sequence[str],
        k: int = 1,
    ) -> list[tuple[str, float]]:
        """The k candidates closest to ``sample_id`` (never itself), with cosine similarity."""
        if k < 0:
            raise ValidationError("k must be non-negative")
        with self._cursor() as cur:
            cur.execute(_SQL_GET_IMAGE_VECTOR, (dataset, sample_id, model_id))
            row = cur.fetchone()
            if row is None:
                raise NotFoundError(
                    f"No {model_id} embedding for {dataset}/{sample_id}; run index-images first"
                )
            others = [c for c in candidates if c != sample_id]
            return self._nearest(cur, dataset, model_id, row["embedding"], others, k)

    def nearest_to_vector(
        self,
        dataset: str,
        model_id: str,
        vector: Sequence[float],
        candidates: Sequence[str],
        k: int = 1,
    ) -> list[tuple[str, float]]:
        """The k candidates closest to an image that is not indexed (an online query)."""
        if k < 0:
            raise ValidationError("k must be non-negative")
        with self._cursor() as cur:
            query = _as_vector(vector, IMAGE_DIM)
            return self._nearest(cur, dataset, model_id, query, candidates, k)

    @staticmethod
    def _nearest(
        cur: Any, dataset: str, model_id: str, query: Any, candidates: Sequence[str], k: int
    ) -> list[tuple[str, float]]:
        cur.execute(_SQL_HNSW_ITERATIVE)
        cur.execute(_SQL_NEAREST_IMAGES, (query, dataset, model_id, list(candidates), query, k))
        return [(r["sample_id"], float(r["similarity"])) for r in cur.fetchall()]


class ObservationRepository(BaseRepository):
    """Repository for `vlm_observations` aggregate (the VLM answer cache)."""

    @staticmethod
    def _key_params(key: ObservationKey) -> tuple[str, ...]:
        return (
            key.query_sha256,
            key.reference_sha256,
            key.exemplar_sha256,
            key.checklist_sha256,
            key.prompt_version,
            key.model.provider,
            key.model.model_name,
            key.model.effort,
        )

    def get(self, key: ObservationKey) -> VlmObservation | None:
        return self._fetch_optional(
            _SQL_GET_OBSERVATION, self._key_params(key), _row_to_observation
        )

    def put(self, observation: VlmObservation) -> VlmObservation:
        """Insert unless the key is already cached; return the cached row (first one wins)."""
        result = observation.result
        with self._cursor() as cur:
            cur.execute(
                _SQL_INSERT_OBSERVATION,
                (
                    observation.observation_id,
                    *self._key_params(observation.key),
                    result.defect,
                    result.confidence,
                    result.anomaly_score,
                    result.reason,
                    result.backend,
                    observation.created_at,
                ),
            )
            cur.execute(_SQL_GET_OBSERVATION, self._key_params(observation.key))
            row = cur.fetchone()
        assert row is not None
        return _row_to_observation(row)


def _scope_params(scope: CalibrationScope) -> tuple[object, ...]:
    """(scorer, checklist, provider, model, effort, reference policy, exemplar, prompt version,
    reference id); NULL for local scorers (and the last three for legacy VLM scopes)."""
    model = scope.model
    return (
        scope.scorer,
        scope.checklist_sha256,
        model.provider if model is not None else None,
        model.model_name if model is not None else None,
        model.effort if model is not None else None,
        scope.reference_policy.value if scope.reference_policy is not None else None,
        scope.exemplar_sha256,
        scope.prompt_version,
        scope.reference_id,
    )


class CalibrationRepository(BaseRepository):
    """Repository for `score_calibrations` aggregate (history kept; newest per scope wins)."""

    def add(self, calibration: ScoreCalibration) -> ScoreCalibration:
        return self._insert_returning(
            _SQL_INSERT_CALIBRATION,
            (
                calibration.calibration_id,
                *_scope_params(calibration.scope),
                calibration.method.value,
                calibration.threshold,
                calibration.dataset,
                calibration.category,
                list(calibration.sample_ids),
                calibration.created_at,
            ),
            _row_to_calibration,
        )

    def latest(
        self, scope: CalibrationScope, category: str | None = None
    ) -> ScoreCalibration | None:
        """Newest calibration of the scope (only of ``category`` when one is given)."""
        return self._fetch_optional(
            _SQL_LATEST_CALIBRATION,
            (*_scope_params(scope), category, category),
            _row_to_calibration,
        )

    def list(self, limit: int = 100) -> list[ScoreCalibration]:
        if limit < 0:
            raise ValidationError("limit must be non-negative")
        return self._fetch_all(_SQL_LIST_CALIBRATIONS, (limit,), _row_to_calibration)


class Repositories(BaseRepository):
    """Facade combining the 12 aggregate repositories over a shared database URL."""

    def __init__(self, database_url: str) -> None:
        super().__init__(database_url)
        self.sessions = SessionRepository(database_url)
        self.sensors = SensorRepository(database_url)
        self.exemplars = ExemplarRepository(database_url)
        self.detections = DetectionRepository(database_url)
        self.rag = RagRepository(database_url)
        self.skills = SkillRepository(database_url)
        self.audit = AuditRepository(database_url)
        self.image_embeddings = ImageEmbeddingRepository(database_url)
        self.observations = ObservationRepository(database_url)
        self.calibrations = CalibrationRepository(database_url)
        self.machines = MachineReadingRepository(database_url)
        self.tickets = MaintenanceTicketRepository(database_url)

    def ensure_schema(self) -> None:
        """Apply src/db/schema.sql (every statement is IF NOT EXISTS; no data is touched)."""
        with self._cursor() as cur:
            cur.execute(SCHEMA_PATH.read_text(encoding="utf-8"))

    def create_session(self, session: InspectionSession) -> InspectionSession:
        return self.sessions.create(session)

    def create_session_with_readings(
        self, session: InspectionSession, readings: Sequence[SensorReading]
    ) -> InspectionSession:
        return self.sessions.create_with_readings(session, readings)

    def get_session(self, session_id: UUID) -> InspectionSession:
        return self.sessions.get(session_id)

    def list_sessions(self) -> list[InspectionSession]:
        return self.sessions.list()

    def find_session_by_image_uri(self, image_uri: str) -> InspectionSession | None:
        return self.sessions.find_by_image_uri(image_uri)

    def find_session_by_asset_code(self, asset_code: str) -> InspectionSession | None:
        return self.sessions.find_by_asset_code(asset_code)

    def set_session_status(self, session_id: UUID, status: SessionStatus) -> InspectionSession:
        return self.sessions.set_status(session_id, status)

    def add_readings(self, readings: Sequence[SensorReading]) -> None:
        self.sensors.add_readings(readings)

    def list_readings(self, session_id: UUID) -> list[SensorReading]:
        return self.sensors.list_readings(session_id)

    def reference_ranges(self, process_type: str) -> dict[Metric, tuple[float, float]]:
        return self.sensors.reference_ranges(process_type)

    def create_exemplar(self, exemplar: Exemplar, clip_emb: Sequence[float]) -> Exemplar:
        return self.exemplars.create(exemplar, clip_emb)

    def get_exemplar(self, exemplar_id: UUID) -> Exemplar:
        return self.exemplars.get(exemplar_id)

    def add_detection(self, detection: Detection, visual_emb: Sequence[float]) -> Detection:
        return self.detections.add(detection, visual_emb)

    def list_detections(self, session_id: UUID) -> list[Detection]:
        return self.detections.list(session_id)

    def add_chunks(self, chunks: Sequence[tuple[RagChunk, Sequence[float]]]) -> None:
        self.rag.add_chunks(chunks)

    def search_chunks(
        self,
        emb: Sequence[float],
        top_k: int = 3,
        query_text: str | None = None,
        title_prefix: str | None = None,
    ) -> list[RagHit]:
        return self.rag.search_chunks(
            emb, top_k=top_k, query_text=query_text, title_prefix=title_prefix
        )

    def publish_skill(self, skill: Skill, desc_emb: Sequence[float]) -> Skill:
        return self.skills.publish(skill, desc_emb)

    def get_skill(self, name: str) -> Skill:
        return self.skills.get(name)

    def list_skills(self) -> list[Skill]:
        return self.skills.list()

    def search_skills(self, emb: Sequence[float], top_k: int = 5) -> list[tuple[Skill, float]]:
        return self.skills.search(emb, top_k=top_k)

    def add_audit_log(self, log: AuditLog) -> AuditLog:
        return self.audit.add(log)

    def list_audit_logs(
        self, session_id: UUID | None = None, limit: int = 100
    ) -> list[AuditLog]:
        return self.audit.list(session_id=session_id, limit=limit)

    def upsert_image_embeddings(
        self, rows: Sequence[tuple[ImageEmbedding, Sequence[float]]]
    ) -> None:
        self.image_embeddings.upsert(rows)

    def list_image_embeddings(self, dataset: str, model_id: str) -> list[ImageEmbedding]:
        return self.image_embeddings.list(dataset, model_id)

    def nearest_images(
        self,
        dataset: str,
        sample_id: str,
        model_id: str,
        candidates: Sequence[str],
        k: int = 1,
    ) -> list[tuple[str, float]]:
        return self.image_embeddings.nearest(dataset, sample_id, model_id, candidates, k=k)

    def nearest_images_to_vector(
        self,
        dataset: str,
        model_id: str,
        vector: Sequence[float],
        candidates: Sequence[str],
        k: int = 1,
    ) -> list[tuple[str, float]]:
        return self.image_embeddings.nearest_to_vector(dataset, model_id, vector, candidates, k=k)

    def get_observation(self, key: ObservationKey) -> VlmObservation | None:
        return self.observations.get(key)

    def put_observation(self, observation: VlmObservation) -> VlmObservation:
        return self.observations.put(observation)

    def add_calibration(self, calibration: ScoreCalibration) -> ScoreCalibration:
        return self.calibrations.add(calibration)

    def latest_calibration(
        self, scope: CalibrationScope, category: str | None = None
    ) -> ScoreCalibration | None:
        return self.calibrations.latest(scope, category)

    def list_calibrations(self, limit: int = 100) -> list[ScoreCalibration]:
        return self.calibrations.list(limit=limit)

    def upsert_machine_readings(self, readings: Sequence[MachineReading]) -> None:
        self.machines.upsert(readings)

    def count_machine_readings(self) -> int:
        return self.machines.count()

    def list_machine_ids(self) -> list[str]:
        return self.machines.machine_ids()

    def machine_exists(self, machine_id: str) -> bool:
        return self.machines.exists(machine_id)

    def machine_stats(self, machine_id: str, start: datetime, end: datetime) -> MachineWindowStats:
        return self.machines.stats(machine_id, start, end)

    def machine_failure_events(
        self, machine_id: str, start: datetime, end: datetime, limit: int
    ) -> list[FailureEvent]:
        return self.machines.failure_events(machine_id, start, end, limit)

    def machine_failures_by_machine(
        self, start: datetime, end: datetime
    ) -> list[MachineFailureCount]:
        return self.machines.failures_by_machine(start, end)

    def add_ticket(self, ticket: MaintenanceTicket) -> MaintenanceTicket:
        return self.tickets.add(ticket)

    def list_tickets(self, limit: int = 100) -> list[MaintenanceTicket]:
        return self.tickets.list(limit=limit)

    def reset(self) -> None:
        """Truncate the 9 seeded tables; the 3 derived ones (vectors, cache, calibrations) stay."""
        with self._cursor() as cur:
            cur.execute(_SQL_TRUNCATE_ALL)

