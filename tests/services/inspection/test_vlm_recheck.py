"""Harness VLM re-check (product.md §6.1): offline, fake MCP session + fake reasoners."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

import mcp.types as types
import pytest
from PIL import Image

from src.core.config import Settings, storage_path, storage_uri
from src.db.models import Exemplar, InspectionAnswer, InspectionSession, Skill
from src.schemas.common import RiskLevel, RunEventType, SessionStatus, Verdict
from src.schemas.inspection import (
    VLM_REASON_MAX_CHARS,
    RunEvent,
    VisualCheckRequest,
    VisualCheckResult,
)
from src.schemas.llm import LlmSelection
from src.schemas.skill import SkillSpec
from src.services.embedding import HashEmbedder
from src.services.inspection import ElicitationFn, Harness
from src.services.llm import RuleReasoner, SwitchableReasoner
from src.services.skills import cp_score, render_skill_md, skill_uri
from tests.fakes import InMemoryRepository
from tests.helpers import EventCollector, make_settings

SKILL_DESCRIPTION = "左右接頭腳位數必須相同；一邊 2 個接頭、一邊 5 個即為邏輯瑕疵。"


@dataclass
class _Workspace:
    settings: Settings
    repo: InMemoryRepository
    embedder: HashEmbedder
    session: InspectionSession
    reference: InspectionSession
    exemplar: Exemplar


def _png(path: Path, color: tuple[int, int, int]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (32, 24), color).save(path)


def _workspace(tmp_path: Path, **overrides: Any) -> _Workspace:
    settings = make_settings(
        tmp_path, vision_backend_by_process={"assembly": "patchcore"}, **overrides
    )
    repo = InMemoryRepository()
    embedder = HashEmbedder()
    now = datetime.now(UTC)

    def _session(asset: str, rel: str, status: SessionStatus, offset: int) -> InspectionSession:
        uri = storage_uri(rel)
        _png(storage_path(uri, settings), (offset * 40 % 256, 90, 140))
        return repo.create_session(
            InspectionSession(
                session_id=uuid4(),
                asset_code=asset,
                process_type="assembly",
                image_uri=uri,
                status=status,
                created_at=now + timedelta(seconds=offset),
            )
        )

    reference = _session("assembly-ref-01", "images/asm_ref_01.png", SessionStatus.GOOD, 1)
    _session("assembly-ref-02", "images/asm_ref_02.png", SessionStatus.GOOD, 2)
    session = _session("assembly-teach-01", "images/asm_teach.png", SessionStatus.PENDING, 5)

    exemplar_id = uuid4()
    crop_uri = storage_uri(f"exemplars/{exemplar_id}.png")
    _png(storage_path(crop_uri, settings), (200, 10, 10))
    exemplar = repo.create_exemplar(
        Exemplar(
            exemplar_id=exemplar_id,
            defect_name="pin-count-mismatch",
            crop_uri=crop_uri,
            created_at=now,
        ),
        [],
    )

    spec = SkillSpec(
        name="pin-count-mismatch",
        description=SKILL_DESCRIPTION,
        version="1.0.0",
        requires=[],
        risk_level=RiskLevel.L0,
        process_type="assembly",
        exemplar_id=exemplar_id,
        threshold=0.6,
    )
    body = render_skill_md(spec, "# pin-count-mismatch\n\n接頭腳位數不一致。")
    repo.publish_skill(
        Skill(
            skill_id=uuid4(),
            spec=spec,
            mcp_uri=skill_uri(spec.name),
            body_md=body,
            cp_score=cp_score(spec, body),
            created_at=now,
        ),
        embedder.embed_text(spec.description),
    )
    return _Workspace(settings, repo, embedder, session, reference, exemplar)


class _ScriptedLocateSession:
    """Fake MCP ClientSession answering oneshot_visual_locate with a fixed score."""

    def __init__(self, score: float, threshold: float = 0.6) -> None:
        self.score = score
        self.threshold = threshold
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def call_tool(self, name: str, args: dict[str, Any]) -> types.CallToolResult:
        self.calls.append((name, args))
        assert name == "oneshot_visual_locate"
        matched = self.score >= args["threshold"]
        payload = {
            "bbox": {"x1": 1, "y1": 2, "x2": 20, "y2": 18} if matched else None,
            "score": self.score,
            "overlay_uri": "storage://overlays/x.png" if matched else None,
            "matched": matched,
        }
        return types.CallToolResult(
            content=[types.TextContent(type="text", text=json.dumps(payload))],
            isError=False,
        )


def _connect(fake: _ScriptedLocateSession) -> Any:
    @asynccontextmanager
    async def _c(
        _cb: ElicitationFn | None, _info: types.Implementation
    ) -> AsyncIterator[Any]:
        yield fake

    return _c


@dataclass
class _FakeVlmReasoner(RuleReasoner):
    """RuleReasoner whose visual_check returns a scripted result and records requests."""

    result: VisualCheckResult | None = None
    requests: list[VisualCheckRequest] = field(default_factory=list)

    async def visual_check(self, request: VisualCheckRequest) -> VisualCheckResult | None:
        self.requests.append(request)
        return self.result


_PIN_REASON = "一邊 2 個接頭、一邊 5 個"


def _vlm(defect: bool, confidence: float, reason: str = _PIN_REASON) -> VisualCheckResult:
    return VisualCheckResult(defect=defect, confidence=confidence, reason=reason, backend="cli")


async def _inspect(
    ws: _Workspace, reasoner: RuleReasoner, score: float
) -> tuple[InspectionAnswer, list[RunEvent]]:
    harness = Harness(
        ws.settings, ws.repo, reasoner, ws.embedder, connect=_connect(_ScriptedLocateSession(score))
    )
    collector = EventCollector()
    answer = await harness.inspect(ws.session.session_id, "接頭腳位數是否一致？", collector)
    return answer, collector.events


def _node_finished(events: list[RunEvent]) -> dict[str, Any]:
    return next(e.payload for e in events if e.type == RunEventType.NODE_FINISHED)


@pytest.mark.asyncio
async def test_vlm_defect_promotes_locate_miss_to_confirmed(tmp_path: Path) -> None:
    ws = _workspace(tmp_path)
    reasoner = _FakeVlmReasoner(result=_vlm(True, 0.92))
    answer, events = await _inspect(ws, reasoner, score=0.3436)

    assert answer.verdict == Verdict.DEFECT_CONFIRMED
    assert answer.detection is not None
    assert answer.detection.matched is False
    assert answer.detection.visual_check_hit is True
    assert answer.detection.threshold == pytest.approx(0.6)
    assert answer.detection.visual_check == _vlm(True, 0.92)

    # Request carries the three absolute image paths and the skill description as checklist.
    assert len(reasoner.requests) == 1
    req = reasoner.requests[0]
    assert req.query_path == storage_path(ws.session.image_uri, ws.settings)
    assert req.exemplar_path == storage_path(ws.exemplar.crop_uri, ws.settings)
    assert req.reference_path == storage_path(ws.reference.image_uri, ws.settings)
    assert req.skill_name == "pin-count-mismatch"
    assert req.checklist == SKILL_DESCRIPTION

    node = _node_finished(events)
    assert node["verdict"] == Verdict.DEFECT_CONFIRMED.value
    assert node["visual_hit"] is True
    assert node["visual_hit_by"] == "vlm"
    assert node["locate"]["matched"] is False
    assert node["locate"]["score"] == pytest.approx(0.3436)
    assert node["visual_check"]["defect"] is True
    assert node["visual_check"]["confidence"] == pytest.approx(0.92)

    assert "分數 0.344 低於門檻 0.600" in answer.text
    assert "PatchCore" in answer.text
    assert "VLM 複判" in answer.text and "信心 0.92" in answer.text
    assert "一邊 2 個接頭、一邊 5 個" in answer.text
    assert "由 VLM 複判觸發命中" in answer.text
    assert "VLM 複判命中（此技能無感測條件）" in answer.text


@pytest.mark.asyncio
async def test_vlm_below_min_confidence_does_not_hit(tmp_path: Path) -> None:
    ws = _workspace(tmp_path, vlm_min_confidence=0.6)
    answer, events = await _inspect(ws, _FakeVlmReasoner(result=_vlm(True, 0.55)), score=0.34)

    assert answer.verdict == Verdict.NOT_DETECTED
    assert answer.detection is not None
    assert answer.detection.visual_check_hit is False
    assert answer.detection.visual_check is not None
    node = _node_finished(events)
    assert node["visual_hit"] is False
    assert node["visual_hit_by"] is None
    assert node["visual_check"]["confidence"] == pytest.approx(0.55)
    assert "信心未達最低門檻" in answer.text


@pytest.mark.asyncio
async def test_rule_reasoner_none_keeps_verdict_and_states_score_vs_threshold(
    tmp_path: Path,
) -> None:
    miss_on, ev_on = await _inspect(_workspace(tmp_path / "a"), RuleReasoner(), score=0.34)
    miss_off, ev_off = await _inspect(
        _workspace(tmp_path / "b", vlm_recheck="off"), RuleReasoner(), score=0.34
    )
    for answer in (miss_on, miss_off):
        assert answer.verdict == Verdict.NOT_DETECTED
        assert answer.detection is not None
        assert answer.detection.matched is False
        assert answer.detection.visual_check is None
        assert answer.detection.visual_check_hit is False
        assert "未命中（分數 0.340 低於門檻 0.600" in answer.text
        assert "VLM" not in answer.text
    assert _node_finished(ev_on)["visual_check"] is None
    assert _node_finished(ev_on) == _node_finished(ev_off)

    hit, _ = await _inspect(_workspace(tmp_path / "c"), RuleReasoner(), score=0.81)
    assert hit.verdict == Verdict.DEFECT_CONFIRMED
    assert hit.detection is not None and hit.detection.matched is True
    assert "視覺定位命中（此技能無感測條件）" in hit.text


@pytest.mark.asyncio
async def test_vlm_recheck_off_never_calls_reasoner(tmp_path: Path) -> None:
    ws = _workspace(tmp_path, vlm_recheck="off")
    reasoner = _FakeVlmReasoner(result=_vlm(True, 0.99))
    answer, _ = await _inspect(ws, reasoner, score=0.2)
    assert reasoner.requests == []
    assert answer.verdict == Verdict.NOT_DETECTED


@pytest.mark.asyncio
async def test_vlm_recheck_on_miss_skips_hits_but_always_calls_on_hit(tmp_path: Path) -> None:
    on_miss = _FakeVlmReasoner(result=_vlm(False, 0.9, "接頭數一致"))
    hit_answer, _ = await _inspect(_workspace(tmp_path / "a"), on_miss, score=0.8)
    assert on_miss.requests == []
    assert hit_answer.verdict == Verdict.DEFECT_CONFIRMED

    always = _FakeVlmReasoner(result=_vlm(False, 0.9, "接頭數一致"))
    answer, events = await _inspect(
        _workspace(tmp_path / "b", vlm_recheck="always"), always, score=0.8
    )
    assert len(always.requests) == 1
    # Locate hit stands even though the VLM disagrees; the VLM verdict is still recorded.
    assert answer.verdict == Verdict.DEFECT_CONFIRMED
    node = _node_finished(events)
    assert node["visual_hit_by"] == "locate"
    assert node["visual_check"]["defect"] is False
    assert "視覺命中來源：定位命中" in answer.text


@pytest.mark.asyncio
async def test_failing_visual_check_does_not_fail_inspection(tmp_path: Path) -> None:
    class _Boom(RuleReasoner):
        async def visual_check(self, request: VisualCheckRequest) -> VisualCheckResult | None:
            raise RuntimeError("boom")

    answer, _ = await _inspect(_workspace(tmp_path), _Boom(), score=0.3)
    assert answer.verdict == Verdict.NOT_DETECTED
    assert answer.detection is not None and answer.detection.visual_check is None


def test_visual_check_result_bounds_untrusted_reason() -> None:
    result = VisualCheckResult(
        defect=True, confidence=1.0, reason="<b>x</b>" * 200, backend="cli"
    )
    assert len(result.reason) == VLM_REASON_MAX_CHARS
    with pytest.raises(ValueError):
        VisualCheckResult(defect=True, confidence=1.5, reason="r", backend="cli")


@pytest.mark.asyncio
async def test_vlm_good_with_high_confidence_is_not_a_hit(tmp_path: Path) -> None:
    answer, events = await _inspect(
        _workspace(tmp_path), _FakeVlmReasoner(result=_vlm(False, 0.99, "接頭數一致")), score=0.3
    )
    assert answer.verdict == Verdict.NOT_DETECTED
    assert answer.detection is not None
    assert answer.detection.visual_check_hit is False
    assert _node_finished(events)["visual_hit_by"] is None


@pytest.mark.asyncio
async def test_vlm_confidence_equal_to_min_confidence_is_a_hit(tmp_path: Path) -> None:
    answer, events = await _inspect(
        _workspace(tmp_path, vlm_min_confidence=0.6),
        _FakeVlmReasoner(result=_vlm(True, 0.6)),
        score=0.3,
    )
    assert answer.verdict == Verdict.DEFECT_CONFIRMED
    assert _node_finished(events)["visual_hit_by"] == "vlm"


@pytest.mark.asyncio
@pytest.mark.parametrize(("confidence", "expected_hit"), [(0.7, False), (0.85, True)])
async def test_non_default_min_confidence_is_honoured(
    tmp_path: Path, confidence: float, expected_hit: bool
) -> None:
    answer, events = await _inspect(
        _workspace(tmp_path, vlm_min_confidence=0.8),
        _FakeVlmReasoner(result=_vlm(True, confidence)),
        score=0.3,
    )
    expected = Verdict.DEFECT_CONFIRMED if expected_hit else Verdict.NOT_DETECTED
    assert answer.verdict == expected
    assert _node_finished(events)["visual_hit"] is expected_hit


@dataclass
class _ProbeReasoner(RuleReasoner):
    """Records which instance served each call; ``on_visual`` runs inside visual_check."""

    name: str = ""
    calls: list[str] = field(default_factory=list)
    closed: int = 0
    on_visual: Callable[[], Awaitable[None]] | None = None

    async def visual_check(self, request: VisualCheckRequest) -> VisualCheckResult | None:
        self.calls.append("visual_check")
        if self.on_visual is not None:
            await self.on_visual()
        return _vlm(True, 0.92)

    async def compose_answer(self, answer: InspectionAnswer) -> str:
        self.calls.append(f"compose_answer(closed={self.closed})")
        return f"{self.name}: " + await super().compose_answer(answer)

    async def aclose(self) -> None:
        self.closed += 1


@pytest.mark.asyncio
async def test_switch_mid_run_keeps_the_run_on_its_pinned_instance(tmp_path: Path) -> None:
    ws = _workspace(tmp_path)
    sonnet = LlmSelection(
        provider="claude", complex_model="sonnet", simple_model="haiku", effort="low"
    )
    opus = sonnet.model_copy(update={"complex_model": "opus"})
    built: list[_ProbeReasoner] = []

    def _factory(selection: LlmSelection) -> _ProbeReasoner:
        built.append(_ProbeReasoner(name=selection.complex_model))
        return built[-1]

    proxy = SwitchableReasoner(_factory, sonnet)

    async def _switch() -> None:  # between the run's visual_check and its compose_answer
        await proxy.switch(opus)

    built[0].on_visual = _switch
    answer, _events = await _inspect(ws, proxy, score=0.34)  # type: ignore[arg-type]

    first, second = built
    assert answer.text.startswith("sonnet: ")
    assert first.calls == ["visual_check", "compose_answer(closed=0)"]
    assert second.calls == []
    assert first.closed == 1 and second.closed == 0  # the old one closes when the run ends
    answer2, _ = await _inspect(ws, proxy, score=0.34)  # type: ignore[arg-type]
    assert answer2.text.startswith("opus: ") and second.calls[0] == "visual_check"
    await proxy.aclose()
    assert second.closed == 1
