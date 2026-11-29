"""Verdicts: the pure single-node ``decide_verdict`` and the run-level tally of node outcomes."""

from __future__ import annotations

from dataclasses import dataclass, field
from uuid import UUID

from src.db.models import RagHit, SensorRagResult
from src.schemas.common import Verdict
from src.schemas.inspection import LocateResult, SensorSummary
from src.services.inspection._mcp_client import _VERDICT_SEVERITY


def decide_verdict(
    visual_hit: bool,
    has_exemplar: bool,
    n_conditions: int,
    conditions_hold: bool,
) -> Verdict | None:
    """Pure single-node verdict function (sole verdict implementation, shared with eval)."""
    if not has_exemplar:
        return None
    has_conditions = n_conditions > 0
    effective_hold = conditions_hold if has_conditions else True
    if visual_hit and effective_hold:
        return Verdict.DEFECT_CONFIRMED
    if visual_hit or (has_conditions and effective_hold):
        return Verdict.SUSPECTED
    return Verdict.NOT_DETECTED


@dataclass
class NodeOutcome:
    """Evidence produced by one skill node; sensor_rag is None when the node did not query it."""

    verdict: Verdict | None
    detection: LocateResult | None
    sensor_rag: SensorRagResult | None


@dataclass
class InspectionTally:
    """Folds node outcomes into the run's most severe verdict, latest sensor and citations."""

    best_verdict: Verdict | None = None
    best_detection: LocateResult | None = None
    latest_sensor: SensorSummary | None = None
    citations_by_id: dict[UUID, RagHit] = field(default_factory=dict)

    def add(self, outcome: NodeOutcome) -> None:
        if outcome.sensor_rag is not None:
            self.latest_sensor = outcome.sensor_rag.sensor
            for hit in outcome.sensor_rag.hits:
                prev = self.citations_by_id.get(hit.chunk.chunk_id)
                if prev is None or hit.similarity > prev.similarity:
                    self.citations_by_id[hit.chunk.chunk_id] = hit
        verdict = outcome.verdict
        if verdict is not None and (
            self.best_verdict is None
            or _VERDICT_SEVERITY[verdict] > _VERDICT_SEVERITY[self.best_verdict]
        ):
            self.best_verdict = verdict
            self.best_detection = outcome.detection

    def citations(self) -> list[RagHit]:
        return sorted(self.citations_by_id.values(), key=lambda hit: hit.similarity, reverse=True)
