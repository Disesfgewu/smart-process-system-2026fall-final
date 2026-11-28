"""RagChunk entity (`rag_chunks` table) and the result types that carry its hits."""

from __future__ import annotations

from uuid import UUID

from pydantic import Field

from src.schemas.common import Verdict, _FrozenModel
from src.schemas.inspection import LocateResult, SensorSummary


class RagChunk(_FrozenModel):
    chunk_id: UUID
    doc_title: str
    page_no: int
    content_text: str


class RagHit(_FrozenModel):
    chunk: RagChunk
    similarity: float


class SensorRagResult(_FrozenModel):
    sensor: SensorSummary
    hits: list[RagHit]


class InspectionAnswer(_FrozenModel):
    session_id: UUID
    verdict: Verdict
    skill_names: list[str]
    detection: LocateResult | None = None
    sensor: SensorSummary | None = None
    citations: list[RagHit] = Field(default_factory=list)
    text: str
