"""ProviderRegistry: providers.json validation, placeholder rendering, selections, persistence."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest

from src.core.errors import ValidationError
from src.schemas.llm import LlmSelection
from src.services.llm.providers import (
    COMMAND_POLICIES,
    SELECTION_ENV,
    LlmSelectionStore,
    ProviderRegistry,
    ProviderUnavailableError,
    selection_env,
    startup_selection,
)
from tests.helpers import make_settings

REPO_ROOT = Path(__file__).resolve().parents[3]
PROVIDERS_CONFIG = REPO_ROOT / "config" / "providers.json"


def _shipped() -> dict[str, Any]:
    return json.loads(PROVIDERS_CONFIG.read_text(encoding="utf-8"))


def _claude(data: dict[str, Any]) -> dict[str, Any]:
    return next(p for p in data["providers"] if p["name"] == "claude")


def _registry(data: Any, tmp_path: Path, installed: set[str] | None = None) -> ProviderRegistry:
    present = installed if installed is not None else {"agy", "claude"}
    return ProviderRegistry.from_data(
        data,
        storage_dir=tmp_path / "storage",
        which=lambda exe: f"/usr/bin/{exe}" if exe in present else None,
    )


def test_shipped_config_loads_and_has_no_local_paths(tmp_path: Path) -> None:
    registry = ProviderRegistry.load(PROVIDERS_CONFIG, storage_dir=tmp_path)
    assert [p.name for p in registry.providers] == ["agy", "claude", "codex"]
    agy = registry.get("agy")
    assert [m.name for m in agy.models] == ["gemini-4-neon", "gemini-3.8-flash"]
    assert agy.effort_mode == "model_name"
    assert {m.name: agy.efforts_for(m) for m in agy.models} == {
        "gemini-4-neon": ("low", "medium", "high", "xhigh"),
        "gemini-3.8-flash": ("low", "medium", "high"),
    }
    claude = registry.get("claude")
    assert [m.name for m in claude.models] == ["fable", "opus", "sonnet", "haiku"]
    assert claude.effort_mode == "flag"
    assert claude.efforts == ("low", "medium", "high", "xhigh", "max")
    assert "/Users/" not in PROVIDERS_CONFIG.read_text(encoding="utf-8")
    assert registry.default_selection().provider == "agy"


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (lambda d: d["providers"][0].pop("command"), "command"),
        (lambda d: d["providers"][0].pop("models"), "models"),
        (lambda d: d["providers"][0]["default"].pop("effort"), "effort"),
        (lambda d: d.pop("default_provider"), "default_provider"),
        (lambda d: d["providers"][0].update(extra_field=1), "extra_field"),
        (
            lambda d: _claude(d)["command"].__setitem__(
                _claude(d)["command"].index("{storageDir}"), "/Users/someone/storage"
            ),
            "absolute path",
        ),
        (lambda d: d["providers"][0]["command"].append("--x=/etc/passwd"), "absolute path"),
        (lambda d: d["providers"][0]["command"].append("~/secrets"), "absolute path"),
        (lambda d: d["providers"][0]["command"].__setitem__(0, "/usr/bin/agy"), "bare executable"),
        (lambda d: d["providers"][0]["command"].append("{apiKey}"), "unknown placeholder"),
        (lambda d: d["providers"][0]["default"].update(effort="turbo"), "no effort"),
        (lambda d: d["providers"][0]["default"].update(complex_model="nope"), "no model"),
        (lambda d: d.update(default_provider="ghost"), "default_provider"),
        (lambda d: d["providers"].append(copy.deepcopy(d["providers"][0])), "twice"),
    ],
)
def test_invalid_providers_config_is_rejected(
    tmp_path: Path, mutate: Any, message: str
) -> None:
    data = _shipped()
    mutate(data)
    with pytest.raises(ValidationError, match=message):
        _registry(data, tmp_path)


def test_load_reports_missing_and_malformed_file(tmp_path: Path) -> None:
    with pytest.raises(ValidationError, match="not found"):
        ProviderRegistry.load(tmp_path / "missing.json", storage_dir=tmp_path)
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    with pytest.raises(ValidationError, match="Cannot read"):
        ProviderRegistry.load(bad, storage_dir=tmp_path)


def test_claude_command_only_allows_read_tool_and_restriction_flags(tmp_path: Path) -> None:
    registry = _registry(_shipped(), tmp_path)
    cmd = registry.get("claude").command
    assert cmd[0] == "claude"
    assert cmd[cmd.index("--tools") + 1] == "Read"
    assert cmd[cmd.index("--allowedTools") + 1] == "Read"
    assert cmd.count("--tools") == 1 and cmd.count("--allowedTools") == 1
    for flag in ("--safe-mode", "--strict-mcp-config", "--no-session-persistence"):
        assert flag in cmd
    for banned in ("Bash", "Write", "Edit", "--dangerously-skip-permissions"):
        assert banned not in cmd
    assert cmd[cmd.index("--add-dir") + 1] == "{storageDir}"


@pytest.mark.parametrize(
    "edit",
    [
        lambda c: c.__setitem__(c.index("--tools") + 1, "Read,Bash"),
        lambda c: c.__setitem__(c.index("--allowedTools") + 1, "Bash"),
        lambda c: c.extend(["--tools", "Write"]),
        lambda c: c.append("--tools=Bash"),
        lambda c: c.append("--dangerously-skip-permissions"),
        lambda c: c.extend(["--permission-mode", "bypassPermissions"]),
        lambda c: c.extend(["--mcp-config", "x.json"]),
        lambda c: c.remove("--safe-mode"),
        lambda c: c.remove("--strict-mcp-config"),
        lambda c: c.remove("--no-session-persistence"),
        lambda c: c.append("Edit"),
    ],
)
def test_claude_command_policy_rejects_widened_templates(tmp_path: Path, edit: Any) -> None:
    data = _shipped()
    edit(_claude(data)["command"])
    with pytest.raises(ValidationError):
        _registry(data, tmp_path)


@pytest.mark.parametrize("flag", sorted(COMMAND_POLICIES["claude"].forbidden))
@pytest.mark.parametrize("form", ["separate", "equals"])
def test_claude_forbidden_flags_are_rejected_in_both_forms(
    tmp_path: Path, flag: str, form: str
) -> None:
    data = _shipped()
    command = _claude(data)["command"]
    command.extend([flag, "extra.json"] if form == "separate" else [f"{flag}=extra.json"])
    with pytest.raises(ValidationError, match="may not contain"):
        _registry(data, tmp_path)


@pytest.mark.parametrize(
    "token", ["--mcp-config=x", "--settings=x", "--permission-mode=bypassPermissions"]
)
def test_claude_equals_form_of_widening_flags_is_rejected(tmp_path: Path, token: str) -> None:
    data = _shipped()
    _claude(data)["command"].append(token)
    with pytest.raises(ValidationError, match="may not contain"):
        _registry(data, tmp_path)


def test_render_and_router_config_substitute_effort_and_storage_dir(tmp_path: Path) -> None:
    registry = _registry(_shipped(), tmp_path)
    selection = LlmSelection(
        provider="claude", complex_model="sonnet", simple_model="haiku", effort="low"
    )
    entries = registry.router_config(selection)
    assert [(e["modelName"], e["tier"]) for e in entries] == [("sonnet", 3), ("haiku", 1)]
    storage = str((tmp_path / "storage").resolve())
    for entry in entries:
        cmd = entry["command"]
        assert entry["protocol"] == "cli" and entry["provider"] == "claude"
        assert cmd[cmd.index("--effort") + 1] == "low"
        assert cmd[cmd.index("--add-dir") + 1] == storage
        assert "{prompt}" in cmd and "{modelName}" in cmd  # left for CliLlmRouter
        assert not any("{effort}" in t or "{storageDir}" in t for t in cmd)

    same = registry.router_config(selection.model_copy(update={"simple_model": "sonnet"}))
    assert [(e["modelName"], e["tier"]) for e in same] == [("sonnet", 3)]


def test_router_config_drives_cli_router_argv(tmp_path: Path) -> None:
    from src.services.llm.router import CliLlmRouter, _render_cli_command

    registry = _registry(_shipped(), tmp_path)
    selection = registry.get("agy").default_selection().model_copy(update={"effort": "medium"})
    router = CliLlmRouter(registry.router_config(selection), priority="taskComplex")
    assert list(router._api["models"]) == ["gemini-4-neon-medium", "gemini-3.8-flash-medium"]
    api = router.getApi("gemini-4-neon-medium")
    argv, stdin = _render_cli_command(api["command"], api["modelName"], "hello")
    assert argv == ["agy", "--model", "gemini-4-neon-medium", "-p", "hello"]
    assert "--effort" not in argv and not any("effort" in t for t in api["command"])
    assert stdin is None

    claude = LlmSelection(
        provider="claude", complex_model="opus", simple_model="haiku", effort="max"
    )
    api = CliLlmRouter(registry.router_config(claude), priority="taskComplex").getApi("opus")
    argv, _ = _render_cli_command(api["command"], api["modelName"], "hello")
    assert argv[argv.index("--model") + 1] == "opus"
    assert argv[argv.index("--effort") + 1] == "max"


@pytest.mark.parametrize(
    ("complex_model", "simple_model", "effort"),
    [
        ("gemini-3.8-flash", "gemini-3.8-flash", "xhigh"),  # flash has no xhigh
        ("gemini-4-neon", "gemini-3.8-flash", "xhigh"),  # one effort serves both models
        ("gemini-4-neon", "gemini-4-neon", "max"),  # agy models list no max
    ],
)
def test_agy_rejects_effort_the_model_does_not_offer(
    tmp_path: Path, complex_model: str, simple_model: str, effort: str
) -> None:
    registry = _registry(_shipped(), tmp_path)
    with pytest.raises(ValidationError, match="no effort"):
        registry.validate(
            {"provider": "agy", "complex_model": complex_model,
             "simple_model": simple_model, "effort": effort}
        )


def test_legacy_agy_model_ids_map_to_model_names(tmp_path: Path) -> None:
    registry = _registry(_shipped(), tmp_path)
    legacy = {"provider": "agy", "complex_model": "gemini-4-neon-high",
              "simple_model": "gemini-3.8-flash-high", "effort": "medium"}
    selection = registry.validate(legacy)
    assert selection == LlmSelection(
        provider="agy", complex_model="gemini-4-neon", simple_model="gemini-3.8-flash",
        effort="medium",
    )
    assert registry.model_ids(selection) == {
        "complex": "gemini-4-neon-medium", "simple": "gemini-3.8-flash-medium"
    }
    options = registry.options("llm", selection)
    assert options.model_ids == {"complex": "gemini-4-neon-medium",
                                 "simple": "gemini-3.8-flash-medium"}
    agy = next(p for p in options.providers if p.name == "agy")
    assert [m.efforts for m in agy.models] == [
        ("low", "medium", "high", "xhigh"), ("low", "medium", "high")
    ]
    claude = next(p for p in options.providers if p.name == "claude")
    assert all(m.efforts == claude.efforts for m in claude.models)
    # Flag-mode providers never alias: "sonnet-low" is no Claude model.
    with pytest.raises(ValidationError, match="no model"):
        registry.validate({"provider": "claude", "complex_model": "sonnet-low",
                           "simple_model": "haiku", "effort": "low"})


def test_legacy_selection_file_and_env_overrides_load(tmp_path: Path) -> None:
    registry = _registry(_shipped(), tmp_path)
    sel_file = tmp_path / "llm_selection.json"
    sel_file.write_text(
        json.dumps({"provider": "agy", "complex_model": "gemini-4-neon-high",
                    "simple_model": "gemini-3.8-flash-high", "effort": "high"}),
        encoding="utf-8",
    )
    settings = make_settings(tmp_path, llm_selection_file=sel_file)
    assert startup_selection(settings, registry) == registry.get("agy").default_selection()

    env = make_settings(
        tmp_path, llm_selection_file=sel_file, llm_provider="agy",
        llm_complex_model="gemini-4-neon-high", llm_simple_model="gemini-4-neon-low",
        llm_effort="xhigh",
    )
    assert startup_selection(env, registry) == LlmSelection(
        provider="agy", complex_model="gemini-4-neon", simple_model="gemini-4-neon",
        effort="xhigh",
    )


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (lambda d: d["providers"][0]["command"].extend(["--effort", "{effort}"]), "effort_mode"),
        (lambda d: _claude(d).update(effort_mode="model_name"), "effort_mode"),
        (lambda d: d["providers"][0]["models"][0].update(efforts=["low", "max"]), "efforts"),
        (lambda d: d["providers"][0]["models"][0].update(efforts=["low", "low"]), "efforts"),
    ],
)
def test_effort_mode_and_model_efforts_are_validated(
    tmp_path: Path, mutate: Any, message: str
) -> None:
    data = _shipped()
    mutate(data)
    with pytest.raises(ValidationError, match=message):
        _registry(data, tmp_path)


@pytest.mark.parametrize(
    "body",
    [
        {"provider": "nope", "complex_model": "x", "simple_model": "x", "effort": "low"},
        {"provider": "claude", "complex_model": "gpt", "simple_model": "haiku", "effort": "low"},
        {"provider": "claude", "complex_model": "sonnet", "simple_model": "haiku", "effort": "x"},
        {"provider": "agy", "complex_model": "sonnet", "simple_model": "haiku", "effort": "low"},
        {"provider": "claude", "complex_model": "sonnet", "simple_model": "haiku"},
        {
            "provider": "claude",
            "complex_model": "sonnet",
            "simple_model": "haiku",
            "effort": "low",
            "command": ["sh"],
        },
        {"provider": "claude", "complex_model": "a b", "simple_model": "haiku", "effort": "low"},
    ],
)
def test_validate_rejects_names_outside_the_registry(
    tmp_path: Path, body: dict[str, Any]
) -> None:
    registry = _registry(_shipped(), tmp_path)
    with pytest.raises(ValidationError):
        registry.validate(body)


def test_role_restrictions_are_enforced(tmp_path: Path) -> None:
    data = _shipped()
    for model in _claude(data)["models"]:
        if model["name"] == "haiku":
            model["roles"] = ["simple"]
    registry = _registry(data, tmp_path)
    with pytest.raises(ValidationError, match="cannot serve complex"):
        registry.validate(
            {"provider": "claude", "complex_model": "haiku", "simple_model": "haiku",
             "effort": "low"}
        )


def test_availability_follows_which(tmp_path: Path) -> None:
    registry = _registry(_shipped(), tmp_path, installed={"claude"})
    assert registry.is_available("claude") is True
    assert registry.is_available("agy") is False
    with pytest.raises(ProviderUnavailableError, match="not installed"):
        registry.require_available("agy")
    options = registry.options("llm", registry.default_selection())
    assert {p.name: p.available for p in options.providers} == {
        "agy": False,
        "claude": True,
        "codex": False,
    }
    assert "command" not in options.model_dump()["providers"][0]


def test_selection_store_round_trip_and_atomic_write(tmp_path: Path) -> None:
    path = tmp_path / "cfg" / "llm_selection.json"
    store = LlmSelectionStore(path)
    assert store.load() is None
    selection = LlmSelection(
        provider="claude", complex_model="opus", simple_model="haiku", effort="xhigh"
    )
    store.save(selection)
    assert store.load() == selection
    assert [p.name for p in path.parent.iterdir()] == ["llm_selection.json"]  # no temp left
    path.write_text("{broken", encoding="utf-8")
    assert store.load() is None


def test_startup_selection_precedence(tmp_path: Path) -> None:
    registry = _registry(_shipped(), tmp_path)
    sel_file = tmp_path / "llm_selection.json"
    settings = make_settings(tmp_path, llm_selection_file=sel_file)
    assert startup_selection(settings, registry) == registry.default_selection()

    stored = LlmSelection(
        provider="claude", complex_model="opus", simple_model="sonnet", effort="high"
    )
    LlmSelectionStore(sel_file).save(stored)
    assert startup_selection(settings, registry) == stored

    # Effort override on top of the stored choice.
    over = make_settings(tmp_path, llm_selection_file=sel_file, llm_effort="max")
    assert startup_selection(over, registry) == stored.model_copy(update={"effort": "max"})

    # Switching provider starts from that provider's defaults.
    agy = make_settings(tmp_path, llm_selection_file=sel_file, llm_provider="agy")
    assert startup_selection(agy, registry) == registry.get("agy").default_selection()

    bad = make_settings(tmp_path, llm_selection_file=sel_file, llm_complex_model="gpt-9")
    with pytest.raises(ValidationError):
        startup_selection(bad, registry)

    # A stored selection the registry no longer accepts falls back to the default.
    sel_file.write_text(
        stored.model_copy(update={"complex_model": "retired-model"}).model_dump_json(),
        encoding="utf-8",
    )
    assert startup_selection(settings, registry) == registry.default_selection()


def test_selection_env_round_trips_through_settings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    registry = _registry(_shipped(), tmp_path)
    selection = LlmSelection(
        provider="claude", complex_model="sonnet", simple_model="haiku", effort="low"
    )
    env = selection_env(selection)
    assert set(env) == set(SELECTION_ENV.values())
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    settings = make_settings(tmp_path, llm_selection_file=tmp_path / "none.json")
    assert startup_selection(settings, registry) == selection
