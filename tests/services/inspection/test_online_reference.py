"""Online re-check on the batch's path: locate returns the nearest good reference (MCP), the
harness shows it to the VLM and applies the calibration of the same scope (offline doubles)."""

from __future__ import annotations

import json
import math
import shutil
from collections.abc import Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

import mcp.types as types
import numpy as np
import pytest
from mcp.shared.memory import create_connected_server_and_client_session
from PIL import Image

from src.api.mcp.server import build_server
from src.core.config import Settings, storage_path, storage_uri
from src.core.errors import NotFoundError
from src.db.models import Exemplar, ImageEmbedding, InspectionSession, ScoreCalibration
from src.schemas.calibration import CalibrationSpec
from src.schemas.common import (
    CalibrationMethod,
    DecisionPolicy,
    ReferencePolicy,
    RiskLevel,
    RunEventType,
    SessionStatus,
    TrainRole,
)
from src.schemas.inspection import ReferenceMatch, VisualCheckRequest, VisualCheckResult
from src.schemas.llm import ModelIdentity
from src.schemas.skill import SkillSpec
from src.services.datasets import DatasetCatalog
from src.services.datasets.embeddings import index_images
from src.services.datasets.references import OnlineNearestReference
from src.services.embedding import HashEmbedder
from src.services.evaluation.calibration import resolve_calibration
from src.services.inspection import Harness
from src.services.inspection.harness.recheck import RECHECK_AUDIT_TOOL
from src.services.llm import RuleReasoner
from src.services.skills import make_skill
from src.services.vision.dinov2 import DINOV2_MODEL_ID
from tests import helpers
from tests.fakes import InMemoryRepository
from tests.helpers import EventCollector, build_fake_mvtec_loco, connect_to_server, make_settings

CATEGORY = "splicing_connectors"
DATASET = "mvtec-loco"
SKILL = "loco-pin-check"
CHECKLIST = "左右連接器腳位數相同，導線顏色與腳位數相符。"
IDENTITY = ModelIdentity(provider="claude", model_name="sonnet", effort="high")
OLD_LOCATE_KEYS = {
    "bbox",
    "score",
    "overlay_uri",
    "matched",
    "threshold",
    "backend",
    "visual_check",
    "visual_check_hit",
}


def _cosine(a: Sequence[float], b: Sequence[float]) -> float:
    return sum(x * y for x, y in zip(a, b, strict=True))


class _IndexedRepo(InMemoryRepository):
    """InMemoryRepository plus an exact image_embeddings index (cosine on stored vectors)."""

    def __init__(self) -> None:
        super().__init__()
        self.vectors: dict[tuple[str, str, str], tuple[ImageEmbedding, list[float]]] = {}

    def upsert_image_embeddings(
        self, rows: Sequence[tuple[ImageEmbedding, Sequence[float]]]
    ) -> None:
        for entity, vec in rows:
            self.vectors[(entity.dataset, entity.sample_id, entity.model_id)] = (entity, list(vec))

    def list_image_embeddings(self, dataset: str, model_id: str) -> list[ImageEmbedding]:
        rows = [e for (d, _s, m), (e, _v) in self.vectors.items() if (d, m) == (dataset, model_id)]
        return sorted(rows, key=lambda e: e.sample_id)

    def nearest_images_to_vector(
        self,
        dataset: str,
        model_id: str,
        vector: Sequence[float],
        candidates: Sequence[str],
        k: int = 1,
    ) -> list[tuple[str, float]]:
        scored = [
            (sid, _cosine(vector, self.vectors[(dataset, sid, model_id)][1]))
            for sid in candidates
            if (dataset, sid, model_id) in self.vectors
        ]
        return sorted(scored, key=lambda pair: (-pair[1], pair[0]))[:k]

    def nearest_images(
        self,
        dataset: str,
        sample_id: str,
        model_id: str,
        candidates: Sequence[str],
        k: int = 1,
    ) -> list[tuple[str, float]]:
        key = (dataset, sample_id, model_id)
        if key not in self.vectors:
            raise NotFoundError(f"No embedding for {sample_id}")
        others = [c for c in candidates if c != sample_id]
        return self.nearest_images_to_vector(dataset, model_id, self.vectors[key][1], others, k)


class _ColourEncoder:
    """Stands in for DINOv2: the normalised mean colour, padded to 768 dims."""

    model_id = DINOV2_MODEL_ID

    def __init__(self) -> None:
        self.calls = 0

    def embed(self, path: Path) -> list[float]:
        self.calls += 1
        with Image.open(path) as img:
            pixels = np.asarray(img.convert("RGB"), dtype=np.float64).reshape(-1, 3)
        mean = [float(v) + 1.0 for v in pixels.mean(axis=0)]
        norm = math.sqrt(sum(v * v for v in mean))
        return [v / norm for v in mean] + [0.0] * 765


@dataclass
class _World:
    settings: Settings
    repo: _IndexedRepo
    catalog: DatasetCatalog
    encoder: _ColourEncoder
    finder: OnlineNearestReference
    session: InspectionSession
    spec: SkillSpec
    embedder: HashEmbedder = field(default_factory=HashEmbedder)

    def loco(self, rel: str) -> Path:
        return self.settings.storage_dir / "datasets" / "mvtec-loco-full" / CATEGORY / rel

    def pool(self) -> tuple[Any, ...]:
        return self.catalog.train_good(DATASET, CATEGORY, TrainRole.REFERENCE)

    def batch_reference_id(self) -> str:
        resolved = self._calibration_batch()
        return resolved.visual_inputs[CATEGORY].reference_id

    def _calibration_batch(self) -> Any:
        spec = CalibrationSpec(
            category=CATEGORY, checklist_skill=SKILL, reference_policy=ReferencePolicy.NEAREST
        )
        return resolve_calibration(spec, self.catalog, self.repo, self.settings)

    def calibrate(self, threshold: float, category: str = CATEGORY) -> ScoreCalibration:
        """Store a calibration exactly as `evoskill calibrate --reference-policy nearest` does."""
        return self.repo.add_calibration(
            ScoreCalibration(
                calibration_id=uuid4(),
                scope=self._calibration_batch().vlm_scope(CATEGORY, IDENTITY),
                method=CalibrationMethod.GOOD_MAX,
                threshold=threshold,
                dataset=DATASET,
                category=category,
                sample_ids=["calibration"],
                created_at=datetime.now(UTC),
            )
        )

    def session_for(self, process_type: str, source: Path) -> InspectionSession:
        uri = storage_uri(f"images/{uuid4().hex}.png")
        target = storage_path(uri, self.settings)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        return self.repo.create_session(
            InspectionSession(
                session_id=uuid4(),
                asset_code=f"{process_type}-{uuid4().hex[:6]}",
                process_type=process_type,
                image_uri=uri,
                status=SessionStatus.PENDING,
                created_at=datetime.now(UTC),
            )
        )


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> _World:
    """Fake LOCO with 60 train/good splicing_connectors images, all indexed, one visual skill."""
    monkeypatch.setitem(helpers.FAKE_LOCO_LAYOUT[CATEGORY], "train", {"good": 60})
    settings = make_settings(tmp_path, vlm_recheck="always")
    build_fake_mvtec_loco(settings.storage_dir)
    repo = _IndexedRepo()
    catalog = DatasetCatalog(settings)
    encoder = _ColourEncoder()
    index_images(catalog, repo, encoder, DATASET, CATEGORY)

    crop_uri = storage_uri("exemplars/crop.png")
    crop_path = storage_path(crop_uri, settings)
    crop_path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (4, 4), (200, 10, 10)).save(crop_path)
    exemplar = repo.create_exemplar(
        Exemplar(
            exemplar_id=uuid4(),
            defect_name="pin-mismatch",
            crop_uri=crop_uri,
            created_at=datetime.now(UTC),
        ),
        [],
    )
    spec = SkillSpec(
        name=SKILL,
        description=CHECKLIST,
        version="1.0.0",
        risk_level=RiskLevel.L0,
        process_type="assembly",
        exemplar_id=exemplar.exemplar_id,
        threshold=0.99,
    )
    embedder = HashEmbedder()
    repo.publish_skill(make_skill(spec, "# check"), embedder.embed_text(spec.description))
    finder = OnlineNearestReference(settings, catalog, repo, encoder)
    world = _World(settings, repo, catalog, encoder, finder, None, spec, embedder)  # type: ignore[arg-type]
    world.session = world.session_for("assembly", world.loco("test/good/000.png"))
    return world


# --- the lookup (MCP process) ---------------------------------------------------------------


def test_nearest_reference_is_a_pool_image_named_as_the_batch_names_the_pool(world) -> None:
    query = storage_path(world.session.image_uri, world.settings)
    match = world.finder.find("assembly", query)

    assert match is not None
    assert (match.dataset, match.category, match.policy) == (
        DATASET,
        CATEGORY,
        ReferencePolicy.NEAREST,
    )
    pool = {r.sample_id: r for r in world.pool()}
    assert match.sample_id in pool
    assert storage_path(match.image_uri, world.settings) == world.catalog.image_path(
        DATASET, match.sample_id
    )
    # The scope key is the batch's own: same pool digest and embedding model.
    assert match.reference_id == world.batch_reference_id()
    vector = world.encoder.embed(query)
    best = max(
        _cosine(vector, world.repo.vectors[(DATASET, sid, DINOV2_MODEL_ID)][1]) for sid in pool
    )
    assert match.similarity == pytest.approx(best)


def test_nearest_reference_is_never_the_query_image_itself(world) -> None:
    own = world.pool()[0]
    query = world.catalog.image_path(DATASET, own.sample_id)
    match = world.finder.find("assembly", query)
    assert match is not None and match.sample_id != own.sample_id
    assert match.reference_id == world.batch_reference_id()  # still the whole pool


def test_no_reference_when_the_process_is_unmapped_or_the_pool_is_not_indexed(world) -> None:
    query = storage_path(world.session.image_uri, world.settings)
    calls = world.encoder.calls
    assert world.finder.find("am", query) is None  # no mapping
    assert world.finder.find("assembly-pushpins", query) is None  # mapped, never indexed
    empty = OnlineNearestReference(world.settings, world.catalog, _IndexedRepo(), world.encoder)
    assert empty.find("assembly", query) is None
    assert world.encoder.calls == calls  # nothing is embedded without an indexed pool


# --- the MCP tool ---------------------------------------------------------------------------


async def _locate(world: _World, session: InspectionSession) -> dict[str, Any]:
    server = build_server(world.settings, world.repo, world.embedder, references=world.finder)
    async with create_connected_server_and_client_session(server) as client:
        result = await client.call_tool(
            "oneshot_visual_locate",
            {
                "query_uri": session.image_uri,
                "exemplar_id": str(world.spec.exemplar_id),
                "threshold": 0.99,
            },
        )
    assert result.isError is False, result.content
    block = result.content[0]
    assert isinstance(block, types.TextContent)
    return json.loads(block.text)


@pytest.mark.asyncio
async def test_locate_tool_returns_the_reference_only_for_a_mapped_category(world) -> None:
    mapped = await _locate(world, world.session)
    assert set(mapped) == OLD_LOCATE_KEYS | {"reference"}
    reference = ReferenceMatch.model_validate(mapped["reference"])
    assert reference.sample_id in {r.sample_id for r in world.pool()}
    assert reference.reference_id == world.batch_reference_id()

    unmapped = await _locate(world, world.session_for("am", world.loco("test/good/001.png")))
    assert set(unmapped) == OLD_LOCATE_KEYS  # the tool's old output, unchanged


# --- the harness re-check -------------------------------------------------------------------


@dataclass
class _IdentifiedVlm(RuleReasoner):
    """RuleReasoner with a model identity whose visual_check answers one scripted result."""

    result: VisualCheckResult | None = None
    identity: ModelIdentity | None = IDENTITY
    requests: list[VisualCheckRequest] = field(default_factory=list)

    async def visual_check(self, request: VisualCheckRequest) -> VisualCheckResult | None:
        self.requests.append(request)
        return self.result


def _good(confidence: float) -> VisualCheckResult:
    return VisualCheckResult(
        defect=False, confidence=confidence, reason="接頭數一致", backend="cli"
    )


async def _inspect(world: _World, reasoner: _IdentifiedVlm, connect: Any = None) -> Any:
    connect = connect or connect_to_server(
        build_server(world.settings, world.repo, world.embedder, references=world.finder)
    )
    harness = Harness(world.settings, world.repo, reasoner, world.embedder, connect=connect)
    collector = EventCollector()
    answer = await harness.inspect(world.session.session_id, "接頭腳位數是否一致？", collector)
    node = next(e.payload for e in collector.events if e.type == RunEventType.NODE_FINISHED)
    return answer, node


def _recheck_audits(world: _World) -> list[Any]:
    return [
        log for log in world.repo.list_audit_logs()
        if log.tool_trace.get("tool") == RECHECK_AUDIT_TOOL
    ]


@pytest.mark.asyncio
async def test_harness_shows_the_nearest_reference_and_applies_its_calibration(world) -> None:
    calibration = world.calibrate(threshold=0.05)
    reasoner = _IdentifiedVlm(result=_good(0.9))  # anomaly score 0.1 > 0.05
    answer, node = await _inspect(world, reasoner)

    reference = ReferenceMatch.model_validate(node["locate"]["reference"])
    (request,) = reasoner.requests
    assert request.reference_path == world.catalog.image_path(DATASET, reference.sample_id)
    decision = node["locate"]["visual_decision"]
    assert decision == {
        "policy": DecisionPolicy.CALIBRATED.value,
        "threshold": 0.05,
        "calibration_id": str(calibration.calibration_id),
        "reference_policy": ReferencePolicy.NEAREST.value,
        "reference_sample_id": reference.sample_id,
    }
    assert answer.detection.visual_check_hit is True
    assert "校正門檻 0.050" in answer.text

    (audit,) = _recheck_audits(world)
    assert audit.session_id == world.session.session_id
    assert audit.tool_trace["result"]["decision"] == decision
    assert audit.tool_trace["result"]["vlm_hit"] is True


@pytest.mark.asyncio
async def test_harness_without_a_matching_calibration_uses_the_raw_rule(world) -> None:
    world.calibrate(threshold=0.05, category="pushpins")  # same scope, another category
    answer, node = await _inspect(world, _IdentifiedVlm(result=_good(0.9)))

    decision = node["locate"]["visual_decision"]
    assert decision["policy"] == DecisionPolicy.RAW.value
    assert decision["threshold"] == pytest.approx(world.settings.vlm_min_confidence)
    assert decision["calibration_id"] is None
    assert decision["reference_policy"] == ReferencePolicy.NEAREST.value
    assert answer.detection.visual_check_hit is False
    assert "模型是非" in answer.text


@pytest.mark.asyncio
async def test_a_failed_recheck_audit_write_keeps_the_verdict(world, monkeypatch) -> None:
    from src.services.inspection.harness.recheck import VisualRecheck

    def _fail(*_args: Any, **_kwargs: Any) -> None:
        raise RuntimeError("audit table unavailable")

    monkeypatch.setattr(VisualRecheck, "_audit", _fail)
    world.calibrate(threshold=0.05)
    answer, node = await _inspect(world, _IdentifiedVlm(result=_good(0.9)))

    assert node["locate"]["visual_decision"]["policy"] == DecisionPolicy.CALIBRATED.value
    assert answer.detection.visual_check_hit is True
    assert _recheck_audits(world) == []


class _OldLocateSession:
    """An MCP server from before the reference field: locate answers the old payload."""

    async def call_tool(self, name: str, args: dict[str, Any]) -> types.CallToolResult:
        assert name == "oneshot_visual_locate"
        payload = {"bbox": None, "score": 0.2, "overlay_uri": None, "matched": False}
        return types.CallToolResult(
            content=[types.TextContent(type="text", text=json.dumps(payload))], isError=False
        )


@pytest.mark.asyncio
async def test_old_locate_output_keeps_the_fixed_reference_and_its_scope(world) -> None:
    @asynccontextmanager
    async def _connect(_cb: Any, _info: Any) -> Any:
        yield _OldLocateSession()

    world.calibrate(threshold=0.05)  # a nearest calibration never applies to a fixed reference
    reasoner = _IdentifiedVlm(result=_good(0.9))
    answer, node = await _inspect(world, reasoner, connect=_connect)

    assert node["locate"]["reference"] is None
    (request,) = reasoner.requests
    assert request.reference_path is None  # no GOOD session of the process yet
    assert node["locate"]["visual_decision"]["policy"] == DecisionPolicy.RAW.value
    assert node["locate"]["visual_decision"]["reference_policy"] == ReferencePolicy.FIXED.value
    assert node["locate"]["visual_decision"]["reference_sample_id"] is None
    assert answer.detection.visual_check_hit is False
