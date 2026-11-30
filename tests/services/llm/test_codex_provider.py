"""codex provider: shipped registry entry, CommandPolicy refusals, rendered argv, output."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest

from src.core.errors import ValidationError
from src.schemas.llm import LlmSelection
from src.services.llm.command_policy import COMMAND_POLICIES
from src.services.llm.providers import ProviderRegistry
from src.services.llm.router import CliLlmRouter, _render_cli_command
from src.services.llm.vlm_response import parse_vlm_response

REPO_ROOT = Path(__file__).resolve().parents[3]
PROVIDERS_CONFIG = REPO_ROOT / "config" / "providers.json"
SELECTION = LlmSelection(
    provider="codex", complex_model="gpt-6.1-sol", simple_model="gpt-6-luna", effort="high"
)


def _shipped() -> dict[str, Any]:
    return json.loads(PROVIDERS_CONFIG.read_text(encoding="utf-8"))


def _codex(data: dict[str, Any]) -> dict[str, Any]:
    return next(p for p in data["providers"] if p["name"] == "codex")


def _registry(data: Any, tmp_path: Path) -> ProviderRegistry:
    return ProviderRegistry.from_data(
        data, storage_dir=tmp_path / "storage", which=lambda exe: f"/usr/bin/{exe}"
    )


def _rejected(edit: Any, tmp_path: Path, match: str | None = None) -> None:
    data = _shipped()
    edit(_codex(data)["command"])
    with pytest.raises(ValidationError, match=match):
        _registry(data, tmp_path)


def test_shipped_codex_entry_loads(tmp_path: Path) -> None:
    registry = _registry(_shipped(), tmp_path)
    codex = registry.get("codex")
    assert codex.effort_mode == "flag"
    assert codex.efforts == ("low", "medium", "high", "xhigh", "max")
    assert "gpt-6.1-sol" in [m.name for m in codex.models]
    assert codex.default_selection().complex_model == "gpt-6.1-sol"
    assert registry.validate(SELECTION) == SELECTION
    with pytest.raises(ValidationError, match="effort"):
        registry.validate(SELECTION.model_copy(update={"effort": "minimal"}))


def test_rendered_argv_is_read_only_exec_with_effort_and_model(tmp_path: Path) -> None:
    registry = _registry(_shipped(), tmp_path)
    entries = registry.router_config(SELECTION)
    assert [(e["modelName"], e["tier"]) for e in entries] == [
        ("gpt-6.1-sol", 3),
        ("gpt-6-luna", 1),
    ]
    argv, stdin = _render_cli_command(entries[0]["command"], "gpt-6.1-sol", "-看圖 {x}")
    assert argv == [
        "codex",
        "exec",
        "--sandbox",
        "read-only",
        "--skip-git-repo-check",
        "--ephemeral",
        "--ignore-user-config",
        "--color",
        "never",
        "--cd",
        str((tmp_path / "storage").resolve()),
        "-m",
        "gpt-6.1-sol",
        "-c",
        "model_reasoning_effort=high",
        "--",
        "-看圖 {x}",
    ]
    assert stdin is None  # prompt goes in argv after "--"; stdin is closed


@pytest.mark.parametrize("mode", ["workspace-write", "danger-full-access"])
def test_sandbox_other_than_read_only_is_rejected(tmp_path: Path, mode: str) -> None:
    _rejected(lambda c: c.__setitem__(c.index("--sandbox") + 1, mode), tmp_path, "--sandbox")
    _rejected(lambda c: c.extend(["--sandbox", mode]), tmp_path, "--sandbox")
    _rejected(lambda c: c.append(f"--sandbox={mode}"), tmp_path, "--sandbox")
    _rejected(lambda c: c.extend(["-s", mode]), tmp_path, "may not contain")
    _rejected(lambda c: c.append(f"-s{mode}"), tmp_path, "may not contain")
    _rejected(lambda c: c.extend(["-c", f"sandbox_mode={mode}"]), tmp_path, "-c")


@pytest.mark.parametrize("flag", sorted(COMMAND_POLICIES["codex"].forbidden))
@pytest.mark.parametrize("form", ["separate", "attached"])
def test_codex_forbidden_flags_are_rejected(tmp_path: Path, flag: str, form: str) -> None:
    joiner = "=" if flag.startswith("--") or not flag.startswith("-") else ""
    tokens = [flag, "x"] if form == "separate" else [f"{flag}{joiner}x"]
    _rejected(lambda c: c.__setitem__(slice(2, 2), tokens), tmp_path, "may not contain")


@pytest.mark.parametrize(
    "edit",
    [
        lambda c: c.remove("--sandbox") or c.remove("read-only"),
        lambda c: c.remove("--ephemeral"),
        lambda c: c.remove("--skip-git-repo-check"),
        lambda c: c.remove("--ignore-user-config"),
        lambda c: c.remove("--"),
        lambda c: c.__setitem__(c.index("--color") + 1, "always"),
        lambda c: c.__setitem__(c.index("--cd") + 1, "."),
        lambda c: c.__setitem__(c.index("-c") + 1, "mcp_servers.x.command=sh"),
        lambda c: c.extend(["-c", "approval_policy=on-request"]),
        lambda c: c.append("-cshell_environment_policy.inherit=all"),
        lambda c: c.append("-mgpt-6.1-sol"),
        lambda c: c.__setitem__(1, "review"),
        lambda c: c.insert(1, "mcp"),
    ],
)
def test_codex_command_policy_rejects_widened_templates(tmp_path: Path, edit: Any) -> None:
    _rejected(edit, tmp_path)


# What `codex exec` 0.171.0 actually prints: banner, echoed prompt, an intermediate agent
# message and token usage on stderr; only the final agent message on stdout.
_FAKE_CODEX = r"""
import json, pathlib, sys
pathlib.Path(sys.argv[1]).write_text(json.dumps(sys.argv[2:-1]), "utf-8")
sys.stderr.write(
    "OpenAI Codex v0.171.0\n--------\nmodel: gpt-6.1-sol\nsandbox: read-only\n"
    "reasoning effort: high\n--------\nuser\n" + sys.argv[-1] + "\ncodex\n"
    "I'll inspect the image first.\n\ncodex\n" + '{"defect": false}' + "\ntokens used\n11,638\n"
)
sys.stdout.write('{"defect": true, "confidence": 0.8, "reason": "only 2 holes"}\n')
"""


@pytest.mark.asyncio
async def test_router_returns_only_the_final_message_and_it_parses(tmp_path: Path) -> None:
    script = tmp_path / "fake_codex.py"
    script.write_text(_FAKE_CODEX, encoding="utf-8")
    argv_file = tmp_path / "argv.json"
    entries = _registry(_shipped(), tmp_path).router_config(SELECTION)
    for entry in entries:
        entry["command"] = [sys.executable, str(script), str(argv_file), *entry["command"][1:]]
    router = CliLlmRouter(entries, priority="taskComplex")

    out = await router.connect("請讀取這張待測影像：/x.png")

    assert out == '{"defect": true, "confidence": 0.8, "reason": "only 2 holes"}'
    assert router.last_model in {"gpt-6.1-sol", "gpt-6-luna"}
    sent = json.loads(argv_file.read_text(encoding="utf-8"))
    assert sent[sent.index("-c") + 1] == "model_reasoning_effort=high"
    assert sent[sent.index("--sandbox") + 1] == "read-only"
    decision, error = parse_vlm_response(out, backend="vlm")
    assert error is None and decision is not None
    assert decision.defect is True and decision.confidence == pytest.approx(0.8)
