"""Unit tests for src.services.llm (CliLlmRouter, RuleReasoner, LlmReasoner, get_reasoner)."""

from __future__ import annotations

import os
import re
import sys
import time
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from disesfgewuAgent.llmRouter import llmRouter

from src.core.config import Settings
from src.core.errors import BackendError, ValidationError
from src.db.models import InspectionAnswer, RagChunk, RagHit
from src.schemas.common import BBox, Metric, Verdict
from src.schemas.inspection import LocateResult, MetricSummary, SensorSummary
from src.services import skills
from src.services.llm import LlmReasoner, RuleReasoner, SwitchableReasoner, get_reasoner
from src.services.llm.providers import ProviderRegistry
from src.services.llm.router import CliLlmRouter

REPO_ROOT = Path(__file__).resolve().parents[3]
PROVIDERS_CONFIG = REPO_ROOT / "config" / "providers.json"


def _cli_entry(
    model_name: str,
    command: list[str],
    *,
    timeout: float = 5.0,
    tier: int = 3,
    provider: str = "fake-cli",
) -> dict[str, Any]:
    return {
        "provider": provider,
        "protocol": "cli",
        "modelName": model_name,
        "command": command,
        "timeout": timeout,
        "tier": tier,
    }


def _api_entry(
    model_name: str = "gpt-test",
    *,
    tier: int = 1,
    protocol: str = "openai",
) -> dict[str, Any]:
    return {
        "provider": "openai",
        "protocol": protocol,
        "modelName": model_name,
        "endpointUrl": "https://api.example.invalid/v1/chat/completions",
        "apiKey": "",
        "maxInputToken": 128000,
        "maxOutputToken": 4096,
        "tier": tier,
    }


def _sample_summary(*, with_anomalies: bool = True) -> SensorSummary:
    if not with_anomalies:
        return SensorSummary(
            session_id=uuid4(),
            n_readings=4,
            metrics=[
                MetricSummary(
                    metric=Metric.FLOW_RATE_PCT,
                    mean=100.0,
                    min=98.0,
                    max=102.0,
                    normal_low=90.0,
                    normal_high=110.0,
                    anomalous=False,
                ),
            ],
        )

    return SensorSummary(
        session_id=uuid4(),
        n_readings=12,
        metrics=[
            MetricSummary(
                metric=Metric.FLOW_RATE_PCT,
                mean=128.5,
                min=122.0,
                max=134.0,
                normal_low=90.0,
                normal_high=110.0,
                anomalous=True,
            ),
            MetricSummary(
                metric=Metric.BED_TEMP_C,
                mean=48.2,
                min=46.5,
                max=50.0,
                normal_low=55.0,
                normal_high=65.0,
                anomalous=True,
            ),
            MetricSummary(
                metric=Metric.SPINDLE_AMP,
                mean=3.1,
                min=3.0,
                max=3.2,
                normal_low=2.5,
                normal_high=3.8,
                anomalous=False,
            ),
        ],
    )


def _sample_answer(verdict: Verdict) -> InspectionAnswer:
    return InspectionAnswer(
        session_id=uuid4(),
        verdict=verdict,
        skill_names=["general-inspection", "over-extrusion"],
        detection=LocateResult(
            bbox=BBox(x1=10, y1=20, x2=110, y2=120),
            score=0.87,
            overlay_uri="storage://overlays/sample.png",
            matched=verdict in {Verdict.SUSPECTED, Verdict.DEFECT_CONFIRMED},
        ),
        sensor=_sample_summary(with_anomalies=True),
        citations=[
            RagHit(
                chunk=RagChunk(
                    chunk_id=uuid4(),
                    doc_title="NIST.AMS.300-1",
                    page_no=14,
                    content_text="Flow rate deviations above 110% correlate with over-extrusion.",
                ),
                similarity=0.91,
            ),
            RagHit(
                chunk=RagChunk(
                    chunk_id=uuid4(),
                    doc_title="NIST.AMS.200-2",
                    page_no=7,
                    content_text="Bed temperature drops can induce warping and surface anomalies.",
                ),
                similarity=0.83,
            ),
        ],
        text="",
    )


# --- CliLlmRouter tests -----------------------------------------------------


@pytest.mark.asyncio
async def test_cli_stdin_prompt_delivery_and_whitespace_strip() -> None:
    router = CliLlmRouter(
        [
            _cli_entry(
                "echo-stdin",
                [
                    sys.executable,
                    "-c",
                    "import sys; data = sys.stdin.read(); print(f'  GOT:{data}  \\n')",
                ],
            )
        ]
    )

    out = await router.connect("hello from stdin")
    assert out == "GOT:hello from stdin"
    assert router.last_protocol == "cli"
    assert router.last_model == "echo-stdin"


@pytest.mark.asyncio
async def test_cli_model_name_and_prompt_placeholder_substitution() -> None:
    router = CliLlmRouter(
        [
            _cli_entry(
                "custom-model-v2",
                [
                    sys.executable,
                    "-c",
                    "import sys; print(f'model={sys.argv[1]}|prompt={sys.argv[2]}')",
                    "{modelName}",
                    "{prompt}",
                ],
            )
        ]
    )

    out = await router.connect("check nozzle flow")
    assert out == "model=custom-model-v2|prompt=check nozzle flow"


@pytest.mark.asyncio
async def test_cli_prompt_not_executed_by_shell_stdin_and_arg() -> None:
    tricky_prompt = """status; rm -rf / && $(echo injected) `uname` "double" 'single'"""

    router_stdin = CliLlmRouter(
        [
            _cli_entry(
                "safe-stdin",
                [sys.executable, "-c", "import sys; sys.stdout.write(sys.stdin.read())"],
            )
        ]
    )
    assert await router_stdin.connect(tricky_prompt) == tricky_prompt

    router_arg = CliLlmRouter(
        [
            _cli_entry(
                "safe-arg",
                [
                    sys.executable,
                    "-c",
                    "import sys; sys.stdout.write(sys.argv[1])",
                    "{prompt}",
                ],
            )
        ]
    )
    assert await router_arg.connect(tricky_prompt) == tricky_prompt


@pytest.mark.asyncio
async def test_cli_nonzero_exit_falls_back_to_next_model() -> None:
    router = CliLlmRouter(
        [
            _cli_entry(
                "failing-cli",
                [sys.executable, "-c", "import sys; sys.stderr.write('boom'); sys.exit(2)"],
            ),
            _cli_entry(
                "backup-cli",
                [sys.executable, "-c", "import sys; print('backup:' + sys.stdin.read())"],
            ),
        ]
    )

    out = await router.connect("ping")
    assert out == "backup:ping"
    assert router.last_model == "backup-cli"


@pytest.mark.asyncio
async def test_cli_missing_binary_falls_back_to_next_model() -> None:
    router = CliLlmRouter(
        [
            _cli_entry("missing-cli", ["nonexistent-evoskill-cli-binary-9999"]),
            _cli_entry(
                "working-cli",
                [sys.executable, "-c", "print('recovered')"],
            ),
        ]
    )

    out = await router.connect("hello")
    assert out == "recovered"
    assert router.last_model == "working-cli"


@pytest.mark.asyncio
async def test_cli_timeout_kills_subprocess_and_falls_back(tmp_path: Path) -> None:
    pid_file = tmp_path / "child.pid"
    sleeper_script = (
        "import os, pathlib, sys, time; "
        f"pathlib.Path({str(pid_file)!r}).write_text(str(os.getpid()), encoding='utf-8'); "
        "time.sleep(30)"
    )

    router = CliLlmRouter(
        [
            _cli_entry(
                "slow-cli",
                [sys.executable, "-c", sleeper_script],
                timeout=0.3,
            ),
            _cli_entry(
                "fast-cli",
                [sys.executable, "-c", "print('fast-ok')"],
                timeout=5.0,
            ),
        ]
    )

    out = await router.connect("run")
    assert out == "fast-ok"
    assert router.last_model == "fast-cli"

    assert pid_file.exists(), "Timed-out child process should have started and written its PID"
    child_pid = int(pid_file.read_text(encoding="utf-8").strip())
    with pytest.raises(ProcessLookupError):
        os.kill(child_pid, 0)


@pytest.mark.asyncio
async def test_non_cli_protocol_delegates_to_parent_llm_router(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[str, str, bool]] = []

    async def fake_parent_call(
        self: llmRouter,
        api: dict[str, Any],
        inputStr: str,
        jsonMode: bool = False,
    ) -> str:
        calls.append((api["protocol"], inputStr, jsonMode))
        return "from-parent-api"

    monkeypatch.setattr(llmRouter, "_callLLM", fake_parent_call)

    router = CliLlmRouter([_api_entry("gpt-4o-mini", protocol="openai")])
    out = await router.connect("hello api", jsonMode=True)

    assert out == "from-parent-api"
    assert calls == [("openai", "hello api", True)]
    assert router.last_protocol == "openai"
    assert router.backend == "api"


@pytest.mark.asyncio
async def test_llm_reasoner_raises_backend_error_when_all_models_fail() -> None:
    router = CliLlmRouter(
        [
            _cli_entry("bad-1", [sys.executable, "-c", "import sys; sys.exit(1)"]),
            _cli_entry("bad-2", ["nonexistent-evoskill-cli-binary-9999"]),
        ]
    )
    reasoner = LlmReasoner(router)

    with pytest.raises(BackendError):
        await reasoner.describe_defect("over-extrusion", "Excess material", _sample_summary())

    with pytest.raises(BackendError):
        await reasoner.compose_answer(_sample_answer(Verdict.SUSPECTED))


def test_decompose_rejects_invalid_command_or_timeout() -> None:
    with pytest.raises(ValidationError):
        CliLlmRouter([_cli_entry("bad-cmd", [])])

    with pytest.raises(ValidationError):
        CliLlmRouter([_cli_entry("bad-timeout", [sys.executable, "-c", "print(1)"], timeout=0)])


# --- RuleReasoner tests -----------------------------------------------------

_CJK_RE = re.compile(r"[\u4e00-\u9fff]")

_EXPECTED_VERDICT_ZH: list[tuple[Verdict, str]] = [
    (Verdict.INCONCLUSIVE, "無法判定"),
    (Verdict.NOT_DETECTED, "未檢出"),
    (Verdict.SUSPECTED, "疑似瑕疵"),
    (Verdict.DEFECT_CONFIRMED, "確認瑕疵"),
]


@pytest.mark.asyncio
async def test_rule_reasoner_describe_defect_and_audit_clean() -> None:
    reasoner = RuleReasoner()
    assert reasoner.backend == "rule"

    summary = _sample_summary(with_anomalies=True)
    body1 = await reasoner.describe_defect(
        "over-extrusion",
        "Excessive filament deposition around nozzle path",
        summary,
    )
    body2 = await reasoner.describe_defect(
        "over-extrusion",
        "Excessive filament deposition around nozzle path",
        summary,
    )

    assert body1 == body2
    assert _CJK_RE.search(body1) is not None
    assert "over-extrusion" in body1
    assert "Excessive filament deposition around nozzle path" in body1
    # Both anomalous metrics with Traditional Chinese directions must appear.
    assert "flow_rate_pct" in body1
    assert "高於正常範圍" in body1
    assert "bed_temp_c" in body1
    assert "低於正常範圍" in body1
    # Security audit must report zero findings.
    assert skills.audit(body1) == []


@pytest.mark.asyncio
async def test_rule_reasoner_describe_defect_without_anomalies_is_clean() -> None:
    reasoner = RuleReasoner()
    body = await reasoner.describe_defect(
        "connector-misalignment",
        "Cable misplaced in splicing connector slot",
        _sample_summary(with_anomalies=False),
    )

    assert _CJK_RE.search(body) is not None
    assert "connector-misalignment" in body
    assert "Cable misplaced in splicing connector slot" in body
    assert skills.audit(body) == []


@pytest.mark.asyncio
@pytest.mark.parametrize(("verdict", "expected_zh"), _EXPECTED_VERDICT_ZH)
async def test_rule_reasoner_compose_answer_all_verdicts_and_deterministic(
    verdict: Verdict,
    expected_zh: str,
) -> None:
    reasoner = RuleReasoner()
    answer = _sample_answer(verdict)

    text1 = await reasoner.compose_answer(answer)
    text2 = await reasoner.compose_answer(answer)

    assert text1 == text2
    assert _CJK_RE.search(text1) is not None
    assert expected_zh in text1
    assert verdict.value in text1
    for skill_name in answer.skill_names:
        assert skill_name in text1
    for hit in answer.citations:
        assert hit.chunk.doc_title in text1
        assert str(hit.chunk.page_no) in text1


@pytest.mark.asyncio
async def test_llm_reasoner_prompts_request_traditional_chinese() -> None:
    echo_router = CliLlmRouter(
        [
            _cli_entry(
                "echo-prompt",
                [sys.executable, "-c", "import sys; sys.stdout.write(sys.stdin.read())"],
            )
        ]
    )
    reasoner = LlmReasoner(echo_router)

    defect_prompt = await reasoner.describe_defect(
        "over-extrusion",
        "Excessive filament deposition",
        _sample_summary(with_anomalies=True),
    )
    assert "繁體中文" in defect_prompt
    assert "over-extrusion" in defect_prompt
    assert "flow_rate_pct" in defect_prompt

    answer_prompt = await reasoner.compose_answer(_sample_answer(Verdict.DEFECT_CONFIRMED))
    assert "繁體中文" in answer_prompt
    assert "確認瑕疵" in answer_prompt
    assert Verdict.DEFECT_CONFIRMED.value in answer_prompt
    assert "NIST.AMS.300-1" in answer_prompt


@pytest.mark.asyncio
async def test_llm_reasoner_routes_by_complexity() -> None:
    calls: list[dict[str, Any]] = []

    class _RecordingRouter:
        last_protocol: str | None = "cli"
        backend: str = "cli"

        async def connect(
            self,
            inputStr: str,
            modelName: str | None = None,
            priority: str = "",
            isComplex: bool = True,
        ) -> str:
            calls.append(
                {
                    "inputStr": inputStr,
                    "modelName": modelName,
                    "priority": priority,
                    "isComplex": isComplex,
                }
            )
            return "recorded-response"

        async def close(self) -> None:
            return None

    reasoner = LlmReasoner(_RecordingRouter())  # type: ignore[arg-type]

    defect_out = await reasoner.describe_defect(
        "over-extrusion",
        "Excessive filament deposition",
        _sample_summary(with_anomalies=True),
    )
    answer_out = await reasoner.compose_answer(_sample_answer(Verdict.DEFECT_CONFIRMED))

    assert defect_out == "recorded-response"
    assert answer_out == "recorded-response"
    assert len(calls) == 2
    assert calls[0]["isComplex"] is True
    assert calls[1]["isComplex"] is False


@pytest.mark.asyncio
async def test_rule_and_llm_reasoner_wording_without_sensor_conditions() -> None:
    rule_reasoner = RuleReasoner()
    sid = uuid4()

    # Vision-only confirmed defect variants: sensor=None, 0 readings, and no anomalous metrics.
    no_sensor_cases = [
        None,
        SensorSummary(session_id=sid, n_readings=0, metrics=[]),
        _sample_summary(with_anomalies=False),
    ]
    for sensor_summary in no_sensor_cases:
        ans = InspectionAnswer(
            session_id=sid,
            verdict=Verdict.DEFECT_CONFIRMED,
            skill_names=["general-inspection", "connector-misalignment"],
            detection=LocateResult(
                bbox=BBox(x1=12, y1=18, x2=90, y2=110),
                score=0.91,
                overlay_uri="storage://overlays/loco.png",
                matched=True,
            ),
            sensor=sensor_summary,
            citations=[],
            text="",
        )
        text = await rule_reasoner.compose_answer(ans)
        assert "感測條件均成立" not in text
        assert "感測條件成立" not in text
        assert "無感測條件" in text
        assert "視覺定位命中（此技能無感測條件）" in text

    # With anomalous sensor evidence, combined wording is preserved.
    with_sensor_text = await rule_reasoner.compose_answer(_sample_answer(Verdict.DEFECT_CONFIRMED))
    assert "感測條件均成立" in with_sensor_text

    # LlmReasoner prompt also conveys no-sensor-condition wording cleanly.
    echo_router = CliLlmRouter(
        [
            _cli_entry(
                "echo-prompt",
                [sys.executable, "-c", "import sys; sys.stdout.write(sys.stdin.read())"],
            )
        ]
    )
    llm_reasoner = LlmReasoner(echo_router)
    no_sensor_ans = InspectionAnswer(
        session_id=sid,
        verdict=Verdict.DEFECT_CONFIRMED,
        skill_names=["connector-misalignment"],
        detection=LocateResult(
            bbox=BBox(x1=5, y1=5, x2=40, y2=40),
            score=0.88,
            overlay_uri="storage://overlays/loco2.png",
            matched=True,
        ),
        sensor=SensorSummary(session_id=sid, n_readings=0, metrics=[]),
        citations=[],
        text="",
    )
    prompt = await llm_reasoner.compose_answer(no_sensor_ans)
    assert "視覺定位命中（此技能無感測條件）" in prompt
    assert "感測條件均成立" not in prompt


# --- get_reasoner & LlmReasoner.backend tests -------------------------------


@pytest.mark.asyncio
async def test_get_reasoner_and_backend_reflection(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    rule_reasoner = get_reasoner(Settings(reasoner="rule"))
    assert isinstance(rule_reasoner, RuleReasoner)
    assert rule_reasoner.backend == "rule"

    llm_reasoner = get_reasoner(
        Settings(
            reasoner="llm",
            providers_config=PROVIDERS_CONFIG,
            llm_selection_file=tmp_path / "llm_selection.json",
        )
    )
    assert isinstance(llm_reasoner, SwitchableReasoner)
    assert isinstance(llm_reasoner.current, LlmReasoner)
    assert llm_reasoner.backend == "cli"
    await llm_reasoner.aclose()

    # CLI model succeeds -> backend stays "cli".
    cli_router = CliLlmRouter(
        [_cli_entry("ok-cli", [sys.executable, "-c", "print('ok response')"])]
    )
    cli_reasoner = LlmReasoner(cli_router)
    assert cli_reasoner.backend == "cli"
    reply = await cli_reasoner.compose_answer(_sample_answer(Verdict.NOT_DETECTED))
    assert reply == "ok response"
    assert cli_reasoner.backend == "cli"

    # CLI model fails and falls back to API model -> backend reflects "api".
    async def fake_api_call(
        self: llmRouter,
        api: dict[str, Any],
        inputStr: str,
        jsonMode: bool = False,
    ) -> str:
        return "api fallback answer"

    monkeypatch.setattr(llmRouter, "_callLLM", fake_api_call)

    mixed_router = CliLlmRouter(
        [
            _cli_entry("broken-cli", [sys.executable, "-c", "import sys; sys.exit(1)"], tier=3),
            _api_entry("gpt-fallback", tier=1, protocol="openai"),
        ],
        priority="taskComplex",
    )
    mixed_reasoner = LlmReasoner(mixed_router)
    assert mixed_reasoner.backend == "cli"

    fallback_reply = await mixed_reasoner.describe_defect(
        "over-extrusion", "Excess material", _sample_summary()
    )
    assert fallback_reply == "api fallback answer"
    assert mixed_reasoner.backend == "api"


def test_providers_config_structure_and_tiering(tmp_path: Path) -> None:
    registry = ProviderRegistry.load(PROVIDERS_CONFIG, storage_dir=tmp_path)
    assert {spec.name for spec in registry.providers} == {"agy", "claude", "codex"}

    router = CliLlmRouter(registry.router_config(registry.default_selection()), "taskComplex")
    model_names = list(router._api["models"])
    assert model_names == ["gemini-4-neon-high", "gemini-3.8-flash-high"]

    first = router._api["models"]["gemini-4-neon-high"]
    assert first["provider"] == "agy"
    assert first["protocol"] == "cli"
    assert any("{modelName}" in tok for tok in first["command"])
    assert any("{prompt}" in tok for tok in first["command"])

    # Hard task prefers the complex-task model, easy task the simple-task model.
    hard_order = router._getPriorityList("complex task", isComplex=True)
    assert hard_order[0] == "gemini-4-neon-high"
    easy_order = router._getPriorityList("easy task", isComplex=False)
    assert easy_order[0] == "gemini-3.8-flash-high"


@pytest.mark.asyncio
async def test_cli_timeout_kills_grandchild_holding_stdout(tmp_path: Path) -> None:
    child_pid_file = tmp_path / "child.pid"
    grandchild_pid_file = tmp_path / "grandchild.pid"

    grandchild_code = (
        "import os, pathlib, time; "
        f"pathlib.Path({str(grandchild_pid_file)!r}).write_text(str(os.getpid()), 'utf-8'); "
        "time.sleep(60)"
    )
    parent_code = (
        "import os, pathlib, subprocess, sys, time; "
        f"pathlib.Path({str(child_pid_file)!r}).write_text(str(os.getpid()), 'utf-8'); "
        f"subprocess.Popen([sys.executable, '-c', {grandchild_code!r}]); "
        "time.sleep(60)"
    )

    api = _cli_entry(
        "spawner-cli",
        [sys.executable, "-c", parent_code],
        timeout=1.0,
    )
    router = CliLlmRouter([api])

    start = time.monotonic()
    with pytest.raises(BackendError):
        await router._callCli(router._api["models"]["spawner-cli"], "hello")
    elapsed = time.monotonic() - start

    assert elapsed < 5.0
    assert child_pid_file.exists(), "Child process should have started and written its PID"
    assert grandchild_pid_file.exists(), "Grandchild process should have written its PID"

    child_pid = int(child_pid_file.read_text(encoding="utf-8").strip())
    grandchild_pid = int(grandchild_pid_file.read_text(encoding="utf-8").strip())

    # Allow brief kernel cleanup if needed, then verify both child and grandchild are dead.
    for pid in (child_pid, grandchild_pid):
        with pytest.raises(ProcessLookupError):
            os.kill(pid, 0)


@pytest.mark.asyncio
async def test_reasoner_aclose_closes_router_httpx_client_and_rule_noop() -> None:
    rule_reasoner = RuleReasoner()
    await rule_reasoner.aclose()

    router = CliLlmRouter([_api_entry("gpt-close-test")])
    llm_reasoner = LlmReasoner(router)

    http_client = await router._getClient()
    assert http_client.is_closed is False

    await llm_reasoner.aclose()
    assert http_client.is_closed is True
    # Repeated aclose is safe and idempotent.
    await llm_reasoner.aclose()
