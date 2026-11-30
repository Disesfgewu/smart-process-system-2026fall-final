"""GET/PUT /api/llm: options, switching, 422 for names outside the registry, 409 cases."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from src.api.app import create_app
from src.schemas.llm import LlmSelection
from src.services.embedding import HashEmbedder
from src.services.inspection import Harness
from src.services.llm import LlmReasoner, RuleReasoner, SwitchableReasoner
from src.services.llm.providers import LlmSelectionStore, ProviderRegistry
from tests.fakes import InMemoryRepository
from tests.helpers import make_settings

PROVIDERS_CONFIG = Path(__file__).resolve().parents[2] / "config" / "providers.json"
CLAUDE_LOW = {
    "provider": "claude",
    "complex_model": "sonnet",
    "simple_model": "haiku",
    "effort": "low",
}


def _app(tmp_path: Path, *, llm: bool, installed: frozenset[str] = frozenset({"claude"})):
    settings = make_settings(
        tmp_path,
        reasoner="llm" if llm else "rule",
        providers_config=PROVIDERS_CONFIG,
        llm_selection_file=tmp_path / "llm_selection.json",
    )
    registry = ProviderRegistry.load(
        PROVIDERS_CONFIG,
        storage_dir=settings.storage_dir,
        which=lambda exe: f"/opt/bin/{exe}" if exe in installed else None,
    )
    if llm:
        reasoner = SwitchableReasoner(
            lambda sel: LlmReasoner.from_selection(registry, sel), registry.default_selection()
        )
    else:
        reasoner = RuleReasoner()
    repo = InMemoryRepository()
    harness = Harness(settings, repo, reasoner, HashEmbedder())
    app = create_app(
        settings, repo, harness, reasoner=reasoner, provider_registry=registry
    )
    client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")
    return client, reasoner, settings


@pytest.mark.asyncio
async def test_get_reports_providers_availability_and_selection(tmp_path: Path) -> None:
    client, reasoner, _settings = _app(tmp_path, llm=True)
    async with client:
        resp = await client.get("/api/llm")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["reasoner_mode"] == "llm"
    assert {p["name"]: p["available"] for p in body["providers"]} == {
        "agy": False,
        "claude": True,
        "codex": False,
    }
    assert body["selection"]["provider"] == "agy"
    claude = next(p for p in body["providers"] if p["name"] == "claude")
    assert [m["name"] for m in claude["models"]] == ["fable", "opus", "sonnet", "haiku"]
    assert claude["efforts"] == ["low", "medium", "high", "xhigh", "max"]
    assert "command" not in claude
    await reasoner.aclose()


@pytest.mark.asyncio
async def test_put_switches_reasoner_persists_and_reports(tmp_path: Path) -> None:
    client, reasoner, settings = _app(tmp_path, llm=True)
    assert isinstance(reasoner, SwitchableReasoner)
    old = reasoner.current
    closed: list[bool] = []
    original_aclose = old.aclose

    async def _tracking_aclose() -> None:
        closed.append(True)
        await original_aclose()

    old.aclose = _tracking_aclose  # type: ignore[method-assign]
    async with client:
        resp = await client.put("/api/llm", json=CLAUDE_LOW)
        assert resp.status_code == 200, resp.text
        assert resp.json()["selection"] == CLAUDE_LOW
        assert (await client.get("/api/llm")).json()["selection"] == CLAUDE_LOW
    assert reasoner.selection == LlmSelection(**CLAUDE_LOW)
    assert reasoner.current is not old
    assert closed == [True]
    assert LlmSelectionStore(settings.llm_selection_file).load() == LlmSelection(**CLAUDE_LOW)
    await reasoner.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "body",
    [
        {**CLAUDE_LOW, "provider": "codex"},
        {**CLAUDE_LOW, "complex_model": "gpt-4o"},
        {**CLAUDE_LOW, "effort": "ultra"},
        {**CLAUDE_LOW, "complex_model": "gemini-4-neon-high"},
        {**CLAUDE_LOW, "command": ["claude", "--dangerously-skip-permissions"]},
        {**CLAUDE_LOW, "provider": "../../etc"},
        {k: v for k, v in CLAUDE_LOW.items() if k != "effort"},
    ],
)
async def test_put_rejects_names_outside_registry_with_422(
    tmp_path: Path, body: dict[str, object]
) -> None:
    client, reasoner, settings = _app(tmp_path, llm=True)
    before = reasoner.selection  # type: ignore[attr-defined]
    async with client:
        resp = await client.put("/api/llm", json=body)
    assert resp.status_code == 422, resp.text
    assert resp.json()["error"]["type"] == "ValidationError"
    assert reasoner.selection == before  # type: ignore[attr-defined]
    assert not settings.llm_selection_file.exists()
    await reasoner.aclose()


@pytest.mark.asyncio
async def test_put_agy_model_family_and_effort(tmp_path: Path) -> None:
    client, reasoner, settings = _app(tmp_path, llm=True, installed=frozenset({"agy"}))
    agy_medium = {
        "provider": "agy",
        "complex_model": "gemini-4-neon",
        "simple_model": "gemini-3.8-flash",
        "effort": "medium",
    }
    async with client:
        bad = await client.put(
            "/api/llm",
            json={**agy_medium, "complex_model": "gemini-3.8-flash", "effort": "xhigh"},
        )
        assert bad.status_code == 422, bad.text
        assert "no effort 'xhigh'" in bad.json()["error"]["message"]
        resp = await client.put("/api/llm", json=agy_medium)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["selection"] == agy_medium
    assert body["model_ids"] == {
        "complex": "gemini-4-neon-medium",
        "simple": "gemini-3.8-flash-medium",
    }
    agy = next(p for p in body["providers"] if p["name"] == "agy")
    assert [(m["name"], m["efforts"]) for m in agy["models"]] == [
        ("gemini-4-neon", ["low", "medium", "high", "xhigh"]),
        ("gemini-3.8-flash", ["low", "medium", "high"]),
    ]
    assert LlmSelectionStore(settings.llm_selection_file).load() == LlmSelection(**agy_medium)
    await reasoner.aclose()


@pytest.mark.asyncio
async def test_put_unavailable_cli_returns_409(tmp_path: Path) -> None:
    client, reasoner, settings = _app(tmp_path, llm=True, installed=frozenset({"claude"}))
    before = reasoner.selection  # type: ignore[attr-defined]
    async with client:
        resp = await client.put(
            "/api/llm",
            json={
                "provider": "agy",
                "complex_model": "gemini-4-neon-high",
                "simple_model": "gemini-3.8-flash-high",
                "effort": "high",
            },
        )
    assert resp.status_code == 409, resp.text
    assert "not installed" in resp.json()["error"]["message"]
    assert reasoner.selection == before  # type: ignore[attr-defined]
    assert not settings.llm_selection_file.exists()
    await reasoner.aclose()


@pytest.mark.asyncio
async def test_rule_mode_get_reports_rule_and_put_is_409(tmp_path: Path) -> None:
    client, _reasoner, settings = _app(tmp_path, llm=False)
    async with client:
        got = await client.get("/api/llm")
        put = await client.put("/api/llm", json=CLAUDE_LOW)
    assert got.status_code == 200
    assert got.json()["reasoner_mode"] == "rule"
    assert got.json()["selection"] is None
    assert len(got.json()["providers"]) == 3
    assert put.status_code == 409
    assert "rule mode" in put.json()["error"]["message"]
    assert not settings.llm_selection_file.exists()
