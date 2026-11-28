"""Unit and integration tests for evoskill.cli."""

from __future__ import annotations

import asyncio
import logging
import os
import shutil
import subprocess
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from uuid import uuid4

import mcp.types as types
import pytest
from mcp import ClientSession
from mcp.shared.memory import create_connected_server_and_client_session

from evoskill.cli import (
    DEMO_AUTO_APPROVE_WARNING,
    DEMO_CLIENT_NAME_PREFIX,
    _auto_approve,
    _cmd_ablation,
    _cmd_api,
    _cmd_demo,
    _cmd_redteam,
    _cmd_seed,
    build_parser,
    run_demo,
    score_predictions,
)
from evoskill.config import _MANAGED_HANDLER_ATTR, Settings
from evoskill.domain import ApprovalKind, ApprovalRequest, RiskLevel, SessionStatus, Verdict
from evoskill.embedding import HashEmbedder
from evoskill.errors import NotFoundError, ValidationError
from evoskill.harness import Connect, ElicitationFn
from evoskill.llm import RuleReasoner
from evoskill.mcp_server import build_server
from evoskill.repository import Repository
from evoskill.seed import TlCaxtonSource, seed

FIXTURE_PARQUET = Path(__file__).resolve().parent / "fixtures" / "tl_caxton_sample.parquet"


def test_cli_help_lists_all_subcommands() -> None:
    expected_subcmds = ("seed", "mcp", "api", "demo", "ablation", "redteam")
    expected_choices = "{seed,mcp,api,demo,ablation,redteam}"
    parser = build_parser()
    help_text = parser.format_help()
    for subcmd in expected_subcmds:
        assert subcmd in help_text
    assert expected_choices in help_text

    api_defaults = parser.parse_args(["api"])
    assert api_defaults.host == "127.0.0.1"
    assert api_defaults.port == 8791

    api_override = parser.parse_args(["api", "--host", "127.0.0.1", "--port", "9001"])
    assert api_override.host == "127.0.0.1"
    assert api_override.port == 9001

    ablation_defaults = parser.parse_args(["ablation"])
    assert ablation_defaults.output == Path("experiments/results/ablation.json")

    redteam_defaults = parser.parse_args(["redteam"])
    assert redteam_defaults.corpus is None
    assert redteam_defaults.output == Path("experiments/results/redteam.json")

    proc = subprocess.run(
        [sys.executable, "-m", "evoskill.cli", "--help"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert expected_choices in proc.stdout

    for subcmd in expected_subcmds:
        sub_proc = subprocess.run(
            [sys.executable, "-m", "evoskill.cli", subcmd, "--help"],
            capture_output=True,
            text=True,
            check=True,
        )
        assert f"evoskill {subcmd}" in sub_proc.stdout


def test_cli_mcp_and_seed_paths_do_not_load_faiss_or_llm_modules(tmp_path: Path) -> None:
    forbidden = (
        "faiss",
        "disesfgewuAgent",
        "evoskill.llm",
        "evoskill.harness",
        "evoskill.api",
        "evoskill.evaluation",
    )
    probe_env = {**os.environ, "EVOSKILL_LOG_FILE": str(tmp_path / "probe.log")}

    mcp_probe = (
        "import sys, evoskill.cli\n"
        f"forbidden = {forbidden!r}\n"
        "parser = evoskill.cli.build_parser()\n"
        "args = parser.parse_args(['mcp'])\n"
        "assert args.command == 'mcp'\n"
        "bad_before = [m for m in forbidden if m in sys.modules]\n"
        "assert not bad_before, f'loaded on parse: {bad_before}'\n"
        "import evoskill.mcp_server\n"
        "called = []\n"
        "evoskill.mcp_server.main = lambda: called.append('mcp')\n"
        "rc = evoskill.cli.main(['mcp'])\n"
        "assert rc == 0 and called == ['mcp'], (rc, called)\n"
        "bad_after = [m for m in forbidden if m in sys.modules]\n"
        "assert not bad_after, f'loaded on mcp dispatch: {bad_after}'\n"
    )
    subprocess.run(
        [sys.executable, "-c", mcp_probe],
        capture_output=True,
        text=True,
        check=True,
        env=probe_env,
    )

    seed_probe = (
        "import sys, evoskill.cli, evoskill.config, evoskill.embedding, "
        "evoskill.repository, evoskill.seed\n"
        f"forbidden = {forbidden!r}\n"
        "called = []\n"
        "evoskill.config.get_settings = lambda: evoskill.config.Settings()\n"
        "evoskill.repository.Repository = lambda _url: object()\n"
        "evoskill.embedding.get_embedder = lambda _cfg: object()\n"
        "evoskill.seed.seed = lambda *_a, **_kw: (called.append('seed') or {})\n"
        "rc = evoskill.cli.main(['seed'])\n"
        "assert rc == 0 and called == ['seed'], (rc, called)\n"
        "bad = [m for m in forbidden if m in sys.modules]\n"
        "assert not bad, f'loaded on seed dispatch: {bad}'\n"
    )
    subprocess.run(
        [sys.executable, "-c", seed_probe],
        capture_output=True,
        text=True,
        check=True,
        env=probe_env,
    )


def test_score_predictions_all_inconclusive_baseline() -> None:
    records = [
        (SessionStatus.DEFECT, Verdict.INCONCLUSIVE, False),
        (SessionStatus.DEFECT, Verdict.INCONCLUSIVE, False),
        (SessionStatus.GOOD, Verdict.INCONCLUSIVE, False),
        (SessionStatus.GOOD, Verdict.INCONCLUSIVE, False),
    ]
    metrics = score_predictions(records)
    assert metrics["total"] == 4
    assert metrics["accuracy"] == pytest.approx(0.0)
    assert metrics["confusion"] == {
        "tp": 0,
        "fp": 0,
        "tn": 0,
        "fn": 0,
        "inconclusive": 4,
    }
    assert metrics["defect_total"] == 2
    assert metrics["defect_visual_hits"] == 0
    assert metrics["defect_visual_hit_rate"] == pytest.approx(0.0)
    assert metrics["good_total"] == 2
    assert metrics["good_visual_hits"] == 0
    assert metrics["good_visual_hit_rate"] == pytest.approx(0.0)


def test_score_predictions_mixed_verdicts_and_visual_hit_rates() -> None:
    records = [
        # Defect truth: suspected & defect_confirmed are positive (TP), not_detected is FN
        (SessionStatus.DEFECT, Verdict.DEFECT_CONFIRMED, True),
        (SessionStatus.DEFECT, Verdict.SUSPECTED, False),
        (SessionStatus.DEFECT, Verdict.NOT_DETECTED, False),
        # Good truth: not_detected is TN, suspected is FP, inconclusive is inconclusive
        (SessionStatus.GOOD, Verdict.NOT_DETECTED, False),
        (SessionStatus.GOOD, Verdict.SUSPECTED, True),
        (SessionStatus.GOOD, Verdict.INCONCLUSIVE, False),
    ]
    metrics = score_predictions(records)
    assert metrics["total"] == 6
    assert metrics["confusion"] == {
        "tp": 2,
        "fp": 1,
        "tn": 1,
        "fn": 1,
        "inconclusive": 1,
    }
    assert metrics["accuracy"] == pytest.approx(3 / 6)
    assert metrics["defect_total"] == 3
    assert metrics["defect_visual_hits"] == 1
    assert metrics["defect_visual_hit_rate"] == pytest.approx(1 / 3)
    assert metrics["good_total"] == 3
    assert metrics["good_visual_hits"] == 1
    assert metrics["good_visual_hit_rate"] == pytest.approx(1 / 3)

    with pytest.raises(ValidationError):
        score_predictions([(SessionStatus.PENDING, Verdict.NOT_DETECTED, False)])


def _prepare_demo_env(
    repo: Repository,
    test_database_url: str,
    tmp_path: Path,
) -> tuple[Settings, HashEmbedder, RuleReasoner, Connect]:
    storage_dir = tmp_path / "storage"
    caxton_cache = storage_dir / "datasets" / "tl-caxton"
    caxton_cache.mkdir(parents=True)
    shutil.copyfile(FIXTURE_PARQUET, caxton_cache / "tl_caxton_sample.parquet")

    docs_dir = tmp_path / "docs"
    docs_dir.mkdir()
    (docs_dir / "am_guide.txt").write_text(
        "Over-extrusion occurs when volumetric flow rate exceeds nominal calibration above 110%.\n",
        encoding="utf-8",
    )

    settings = Settings(
        database_url=test_database_url,
        storage_dir=storage_dir,
        mcp_url="http://127.0.0.1:8790/mcp",
        embedder="hash",
        reasoner="rule",
        vision_backend="template",
    )
    embedder = HashEmbedder()
    reasoner = RuleReasoner()
    seed(
        settings,
        repo,
        embedder,
        sources=[TlCaxtonSource(seed=42)],
        docs_dir=docs_dir,
    )

    server = build_server(settings, repo, embedder)

    @asynccontextmanager
    async def connect(
        elicitation_callback: ElicitationFn | None,
        client_info: types.Implementation,
    ) -> AsyncIterator[ClientSession]:
        async with create_connected_server_and_client_session(
            server,
            elicitation_callback=elicitation_callback,
            client_info=client_info,
        ) as session:
            yield session

    return settings, embedder, reasoner, connect


@pytest.mark.asyncio
async def test_run_demo_closed_loop_with_in_memory_mcp(
    repo: Repository,
    test_database_url: str,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    settings, embedder, reasoner, connect = _prepare_demo_env(repo, test_database_url, tmp_path)

    exit_code = await run_demo(settings, repo, reasoner, embedder, connect=connect)
    captured = capsys.readouterr()

    assert exit_code == 0
    assert "--- Process: am ---" in captured.out
    assert "=== Overall Summary ===" in captured.out
    assert "visual_hit(defect)=" in captured.out
    assert "visual_hit(good)=" in captured.out
    assert "INC=10" in captured.out
    assert len(repo.list_skills()) == 2


@pytest.mark.asyncio
async def test_run_demo_prints_auto_approve_warning_and_tags_audit_logs(
    repo: Repository,
    test_database_url: str,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    settings, embedder, reasoner, connect = _prepare_demo_env(repo, test_database_url, tmp_path)

    exit_code = await run_demo(settings, repo, reasoner, embedder, connect=connect)
    captured = capsys.readouterr()

    assert exit_code == 0
    lines = captured.out.splitlines()
    assert lines
    assert lines[0] == DEMO_AUTO_APPROVE_WARNING
    assert "WARNING" in lines[0]
    assert "auto-approved" in lines[0]
    assert DEMO_CLIENT_NAME_PREFIX in lines[0]
    assert "[auto-approve]" in captured.out

    audit_logs = repo.list_audit_logs(limit=200)
    assert audit_logs
    expected_backend = f"{DEMO_CLIENT_NAME_PREFIX}:{reasoner.backend}"
    assert expected_backend == "evoskill-demo-autoapprove:rule"
    assert all(log.router_backend == expected_backend for log in audit_logs)

    distill_logs = [
        log for log in audit_logs if log.tool_trace.get("tool") == "distill_and_publish_skill"
    ]
    assert len(distill_logs) == 1
    assert distill_logs[0].router_backend == "evoskill-demo-autoapprove:rule"
    assert distill_logs[0].approved is True
    assert distill_logs[0].risk_level == RiskLevel.L2
    assert distill_logs[0].session_id is not None


def _cleanup_managed_log_handlers(orig_level: int) -> None:
    root = logging.getLogger()
    for handler in list(root.handlers):
        if getattr(handler, _MANAGED_HANDLER_ATTR, False):
            root.removeHandler(handler)
            handler.close()
    root.setLevel(orig_level)


@pytest.mark.asyncio
async def test_cli_demo_and_api_close_reasoner_on_exit(
    repo: Repository,
    test_database_url: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _TrackingReasoner(RuleReasoner):
        def __init__(self) -> None:
            self.closed = 0

        async def aclose(self) -> None:
            self.closed += 1

    # 1) run_demo closes reasoner even when failing early (e.g., missing manifest)
    empty_settings = Settings(
        database_url=test_database_url,
        storage_dir=tmp_path / "empty-storage",
        log_file=str(tmp_path / "api.log"),
    )
    demo_reasoner = _TrackingReasoner()
    with pytest.raises(NotFoundError):
        await run_demo(empty_settings, repo, demo_reasoner, HashEmbedder())
    assert demo_reasoner.closed == 1

    # 2) _cmd_api closes reasoner when uvicorn.run exits and disables uvicorn's log_config
    api_reasoner = _TrackingReasoner()
    uvicorn_calls: list[dict[str, Any]] = []
    monkeypatch.setattr("evoskill.config.get_settings", lambda: empty_settings)
    monkeypatch.setattr("evoskill.llm.get_reasoner", lambda _cfg: api_reasoner)
    monkeypatch.setattr(
        "uvicorn.run",
        lambda app, **kw: uvicorn_calls.append({"app": app, **kw}),
    )

    args = build_parser().parse_args(["api"])
    orig_level = logging.getLogger().level
    try:
        # Run _cmd_api on a thread because it calls asyncio.run(reasoner.aclose())
        rc: int = await asyncio.to_thread(_cmd_api, args)
    finally:
        _cleanup_managed_log_handlers(orig_level)

    assert rc == 0
    assert api_reasoner.closed == 1
    assert len(uvicorn_calls) == 1
    assert uvicorn_calls[0]["log_config"] is None


def test_cli_subcommands_setup_logging_and_uvicorn_log_config(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from evoskill import mcp_server

    settings = Settings(
        storage_dir=tmp_path / "storage",
        log_file=str(tmp_path / "app.log"),
        log_level="INFO",
        _env_file=None,
    )
    setup_calls: list[tuple[Settings, str]] = []
    uvicorn_calls: list[tuple[str, dict[str, Any]]] = []

    def _record_setup(cfg: Settings, component: str) -> None:
        setup_calls.append((cfg, component))

    monkeypatch.setattr("evoskill.config.get_settings", lambda: settings)
    monkeypatch.setattr("evoskill.config.setup_logging", _record_setup)
    monkeypatch.setattr("evoskill.mcp_server.get_settings", lambda: settings)
    monkeypatch.setattr("evoskill.mcp_server.setup_logging", _record_setup)
    monkeypatch.setattr("evoskill.repository.Repository", lambda _url: object())
    monkeypatch.setattr("evoskill.mcp_server.Repository", lambda _url: object())
    monkeypatch.setattr("evoskill.embedding.get_embedder", lambda _cfg: HashEmbedder())
    monkeypatch.setattr("evoskill.mcp_server.get_embedder", lambda _cfg: HashEmbedder())
    monkeypatch.setattr("evoskill.llm.get_reasoner", lambda _cfg: RuleReasoner())
    monkeypatch.setattr("evoskill.seed.seed", lambda *_a, **_kw: {"inspection_sessions": 0})

    async def _fake_run_demo(*_a: Any, **_kw: Any) -> int:
        return 0

    async def _fake_run_ablation(*_a: Any, **_kw: Any) -> dict[str, Any]:
        return {}

    async def _fake_run_redteam(*_a: Any, **_kw: Any) -> dict[str, Any]:
        return {}

    monkeypatch.setattr("evoskill.cli.run_demo", _fake_run_demo)
    monkeypatch.setattr("evoskill.evaluation.run_ablation", _fake_run_ablation)
    monkeypatch.setattr("evoskill.evaluation.run_redteam", _fake_run_redteam)
    monkeypatch.setattr(
        "uvicorn.run",
        lambda app, **kw: uvicorn_calls.append((type(app).__name__, kw)),
    )

    parser = build_parser()
    assert _cmd_seed(parser.parse_args(["seed"])) == 0
    mcp_server.main()
    assert _cmd_api(parser.parse_args(["api"])) == 0
    assert _cmd_demo(parser.parse_args(["demo"])) == 0
    assert _cmd_ablation(parser.parse_args(["ablation"])) == 0
    assert _cmd_redteam(parser.parse_args(["redteam"])) == 0

    assert [comp for _cfg, comp in setup_calls] == [
        "seed",
        "mcp",
        "api",
        "demo",
        "ablation",
        "redteam",
    ]
    assert all(cfg is settings for cfg, _comp in setup_calls)
    assert len(uvicorn_calls) == 2
    assert all(kw.get("log_config") is None for _app_type, kw in uvicorn_calls)


@pytest.mark.asyncio
async def test_cli_auto_approve_accepts_approval_request() -> None:
    req = ApprovalRequest(
        approval_id=uuid4(),
        kind=ApprovalKind.PUBLISH_SKILL,
        tool="distill_and_publish_skill",
        risk_level=RiskLevel.L2,
        summary="Publish skill over-extrusion v1.0.0",
    )
    assert await _auto_approve(req) is True
