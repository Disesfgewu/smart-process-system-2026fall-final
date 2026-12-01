"""Shared in-memory test doubles for offline EvoSkill unit and integration tests."""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path
from uuid import UUID

import numpy as np

from src.core.errors import NotFoundError
from src.db.models import (
    AuditLog,
    CalibrationScope,
    Detection,
    Exemplar,
    InspectionSession,
    MachineReading,
    ObservationKey,
    RagChunk,
    RagHit,
    ScoreCalibration,
    SensorReading,
    Skill,
    VlmObservation,
)
from src.schemas.common import Metric, SessionStatus
from src.services.embedding import EmbedRole, HashEmbedder
from src.services.llm.vlm_response import RETRY_FORMAT_SUFFIX


def _dot(a: Sequence[float], b: Sequence[float]) -> float:
    return float(np.dot(np.asarray(a, dtype=np.float64), np.asarray(b, dtype=np.float64)))


class RecordingEmbedder:
    """Fake Embedder delegating to HashEmbedder while recording (text, role) calls."""

    def __init__(self) -> None:
        self._inner = HashEmbedder()
        self.text_calls: list[tuple[str, EmbedRole]] = []

    def embed_text(self, text: str, role: EmbedRole = "query") -> list[float]:
        vec = self._inner.embed_text(text, role=role)
        self.text_calls.append((text, role))
        return vec

    def embed_image(self, path: Path) -> list[float]:
        return self._inner.embed_image(path)


class InMemoryRepository:
    """In-memory Repositories double for offline seed, MCP, Harness, and evaluation tests."""

    def __init__(self) -> None:
        self.sessions: dict[UUID, InspectionSession] = {}
        self.readings: dict[UUID, list[SensorReading]] = {}
        self.exemplars: dict[UUID, Exemplar] = {}
        self.detections: dict[UUID, list[Detection]] = {}
        self.chunks: list[tuple[RagChunk, list[float]]] = []
        self.skills: dict[str, tuple[Skill, list[float]]] = {}
        self.audit_logs: list[AuditLog] = []
        self.observations: dict[ObservationKey, VlmObservation] = {}
        self.calibrations: list[ScoreCalibration] = []
        self.machine_readings: dict[int, MachineReading] = {}

    def reset(self) -> None:
        self.machine_readings.clear()
        self.sessions.clear()
        self.readings.clear()
        self.exemplars.clear()
        self.detections.clear()
        self.chunks.clear()
        self.skills.clear()
        self.audit_logs.clear()

    def create_session(self, session: InspectionSession) -> InspectionSession:
        self.sessions[session.session_id] = session
        return session

    def get_session(self, session_id: UUID) -> InspectionSession:
        if session_id not in self.sessions:
            raise NotFoundError(f"Session not found: {session_id}")
        return self.sessions[session_id]

    def list_sessions(self) -> list[InspectionSession]:
        return list(self.sessions.values())

    def find_session_by_image_uri(self, image_uri: str) -> InspectionSession | None:
        for sess in self.sessions.values():
            if sess.image_uri == image_uri:
                return sess
        return None

    def find_session_by_asset_code(self, asset_code: str) -> InspectionSession | None:
        matches = [s for s in self.sessions.values() if s.asset_code == asset_code]
        return min(matches, key=lambda s: (s.created_at, str(s.session_id))) if matches else None

    def set_session_status(self, session_id: UUID, status: SessionStatus) -> InspectionSession:
        sess = self.get_session(session_id)
        updated = sess.model_copy(update={"status": status})
        self.sessions[session_id] = updated
        return updated

    def add_readings(self, readings: Sequence[SensorReading]) -> None:
        for reading in readings:
            self.readings.setdefault(reading.session_id, []).append(reading)

    def list_readings(self, session_id: UUID) -> list[SensorReading]:
        return list(self.readings.get(session_id, []))

    def reference_ranges(self, process_type: str) -> dict[Metric, tuple[float, float]]:
        by_metric: dict[Metric, list[float]] = {}
        for sess in self.sessions.values():
            if sess.process_type != process_type or sess.status != SessionStatus.GOOD:
                continue
            for reading in self.readings.get(sess.session_id, []):
                for metric in Metric:
                    val = getattr(reading, metric.value)
                    if val is not None:
                        by_metric.setdefault(metric, []).append(float(val))
        ranges: dict[Metric, tuple[float, float]] = {}
        for metric, vals in by_metric.items():
            arr = np.asarray(vals, dtype=np.float64)
            mean = float(arr.mean())
            std = float(arr.std(ddof=0))
            ranges[metric] = (mean - 3.0 * std, mean + 3.0 * std)
        return ranges

    def create_exemplar(self, exemplar: Exemplar, _clip_emb: Sequence[float]) -> Exemplar:
        self.exemplars[exemplar.exemplar_id] = exemplar
        return exemplar

    def get_exemplar(self, exemplar_id: UUID) -> Exemplar:
        if exemplar_id not in self.exemplars:
            raise NotFoundError(f"Exemplar not found: {exemplar_id}")
        return self.exemplars[exemplar_id]

    def add_detection(self, detection: Detection, _visual_emb: Sequence[float]) -> Detection:
        self.detections.setdefault(detection.session_id, []).append(detection)
        return detection

    def list_detections(self, session_id: UUID) -> list[Detection]:
        return list(self.detections.get(session_id, []))

    def upsert_machine_readings(self, readings: Sequence[MachineReading]) -> None:
        self.machine_readings.update((r.udi, r) for r in readings)

    def add_chunks(self, items: Sequence[tuple[RagChunk, Sequence[float]]]) -> None:
        self.chunks.extend((chunk, list(emb)) for chunk, emb in items)

    def search_chunks(
        self,
        query_emb: Sequence[float],
        top_k: int = 3,
        query_text: str | None = None,
    ) -> list[RagHit]:
        del query_text
        scored = [
            RagHit(chunk=chunk, similarity=_dot(query_emb, emb))
            for chunk, emb in self.chunks
        ]
        scored.sort(key=lambda hit: hit.similarity, reverse=True)
        return scored[:top_k]

    def publish_skill(self, skill: Skill, desc_emb: Sequence[float]) -> Skill:
        self.skills[skill.spec.name] = (skill, list(desc_emb))
        return skill

    def get_skill(self, name: str) -> Skill:
        if name not in self.skills:
            raise NotFoundError(f"Skill not found: {name}")
        return self.skills[name][0]

    def list_skills(self) -> list[Skill]:
        return [skill for skill, _emb in self.skills.values()]

    def search_skills(
        self,
        query_emb: Sequence[float],
        top_k: int = 5,
    ) -> list[tuple[Skill, float]]:
        scored = [(skill, _dot(query_emb, emb)) for skill, emb in self.skills.values()]
        scored.sort(key=lambda pair: pair[1], reverse=True)
        return scored[:top_k]

    def add_audit_log(self, log: AuditLog) -> AuditLog:
        self.audit_logs.append(log)
        return log

    def list_audit_logs(
        self,
        session_id: UUID | None = None,
        limit: int = 100,
    ) -> list[AuditLog]:
        logs = (
            [log for log in self.audit_logs if log.session_id == session_id]
            if session_id is not None
            else list(self.audit_logs)
        )
        logs.reverse()
        return logs[:limit]

    def get_observation(self, key: ObservationKey) -> VlmObservation | None:
        return self.observations.get(key)

    def put_observation(self, observation: VlmObservation) -> VlmObservation:
        return self.observations.setdefault(observation.key, observation)

    def add_calibration(self, calibration: ScoreCalibration) -> ScoreCalibration:
        self.calibrations.append(calibration)
        return calibration

    def latest_calibration(
        self, scope: CalibrationScope, category: str | None = None
    ) -> ScoreCalibration | None:
        matches = [
            c
            for c in self.calibrations
            if c.scope == scope and (category is None or c.category == category)
        ]
        return max(matches, key=lambda c: c.created_at) if matches else None

    def list_calibrations(self, limit: int = 100) -> list[ScoreCalibration]:
        return sorted(self.calibrations, key=lambda c: c.created_at, reverse=True)[:limit]


class ReaskRouter:
    """CliLlmRouter stand-in for LlmReasoner: an unparseable first answer to every check.

    The format re-ask (prompt ending in RETRY_FORMAT_SUFFIX) gets a valid ``defect`` verdict;
    every prompt is recorded, so tests count the requests actually sent.
    """

    last_protocol: str | None = "cli"
    backend: str = "cli"

    def __init__(self, *, defect: bool = False) -> None:
        self.defect = defect
        self.prompts: list[str] = []

    async def connect(
        self,
        inputStr: str,
        modelName: str | None = None,
        priority: str = "",
        isComplex: bool = True,
    ) -> str:
        del modelName, priority, isComplex
        self.prompts.append(inputStr)
        if not inputStr.endswith(RETRY_FORMAT_SUFFIX):
            return "我覺得看起來還好"
        return json.dumps({"defect": self.defect, "confidence": 0.9, "reason": "ok"})

    async def close(self) -> None:
        return None
