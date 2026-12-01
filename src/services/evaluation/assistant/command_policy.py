"""Allow-lists for the benchmark's own `claude -p` and `codex exec` invocations.

These are separate from ``src.services.llm.command_policy`` on purpose: the benchmark must
attach exactly one MCP server (evoskill), which the provider policy forbids, so it gets its
own, equally closed list instead of loosening the provider one. Every argv the CLI clients
build passes ``check_eval_command`` before it is executed.
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from src.core.errors import ValidationError

EVAL_SERVER_NAME = "evoskill"
CLAUDE_ALLOWED_TOOLS = f"mcp__{EVAL_SERVER_NAME}__*"
BUILTIN_TOOL_NAMES = frozenset(
    {"Bash", "Read", "Write", "Edit", "MultiEdit", "NotebookEdit", "WebFetch", "WebSearch",
     "Glob", "Grep", "Task", "Agent"}
)
# codex -c overrides the benchmark may pass: the evoskill server entry and the effort only.
_CODEX_CONFIG_RE = re.compile(
    rf"^(mcp_servers\.{EVAL_SERVER_NAME}\.(url|tool_timeout_sec|startup_timeout_sec)"
    r"|model_reasoning_effort)=\S+$"
)


@dataclass(frozen=True)
class EvalCommandPolicy:
    executable: str
    prefix: tuple[str, ...]
    pinned: dict[str, str]
    required: frozenset[str]
    # Flags that must be present and take a value (any value, checked elsewhere).
    valued: frozenset[str]
    forbidden: frozenset[str] = field(default_factory=frozenset)
    # The token right after the prefix is the prompt (claude -p <prompt>).
    prompt_after_prefix: bool = False
    # Flags whose value is free text (never scanned as options).
    free_text: frozenset[str] = field(default_factory=frozenset)


CLAUDE_EVAL_POLICY = EvalCommandPolicy(
    executable="claude",
    prefix=("-p",),
    pinned={
        "--tools": "",
        "--allowedTools": CLAUDE_ALLOWED_TOOLS,
        "--output-format": "json",
        "--setting-sources": "project",
        "--permission-prompts": "none",
    },
    required=frozenset({"--strict-mcp-config", "--no-session-persistence"}),
    prompt_after_prefix=True,
    free_text=frozenset({"--append-system-prompt"}),
    valued=frozenset({"--mcp-config", "--settings", "--model", "--max-turns",
                      "--append-system-prompt"}),
    forbidden=frozenset(
        {
            "--dangerously-skip-permissions",
            "--allow-dangerously-skip-permissions",
            "--permission-mode",
            "--allowed-tools",
            "--add-dir",
            "--plugin-dir",
            "--agents",
            "--resume",
            "--continue",
            "-c",
            "-r",
            "--bare",
            "--safe-mode",
            "--ide",
            "--chrome",
        }
        | BUILTIN_TOOL_NAMES
    ),
)

CODEX_EVAL_POLICY = EvalCommandPolicy(
    executable="codex",
    prefix=("exec",),
    pinned={"--sandbox": "read-only", "--color": "never"},
    required=frozenset({"--skip-git-repo-check", "--ephemeral", "--ignore-user-config", "--"}),
    valued=frozenset({"--cd", "-m", "-c"}),
    forbidden=frozenset(
        {
            "-s", "-C", "--config", "--model", "--add-dir",
            "--dangerously-bypass-approvals-and-sandbox", "--dangerously-bypass-hook-trust",
            "--full-auto", "--yolo", "--approve-for-me", "-a", "--ask-for-approval", "--trust",
            "--enable", "--disable", "-p", "--profile", "--remote", "--remote-auth-token-env",
            "--oss", "--local-provider", "--worktree", "--cyber-access-program", "-i",
            "--image", "-o", "--output-last-message", "--output-schema", "--json",
            "resume", "fork", "review",
        }
    ),
)


def _flag_name(token: str) -> str:
    if token.startswith("-") and not token.startswith("--") and len(token) > 2:
        return token[:2]
    return token.partition("=")[0]


def _options(argv: Sequence[str], policy: EvalCommandPolicy) -> list[str]:
    """The option tokens: no prompt (after the prefix, or after ``--``), no free-text values
    (each replaced by an empty placeholder so flag/value pairing is kept)."""
    tokens = list(argv[: argv.index("--")]) if "--" in argv else list(argv)
    if policy.prompt_after_prefix:
        del tokens[1 + len(policy.prefix) : 2 + len(policy.prefix)]
    return [
        "" if i > 0 and tokens[i - 1] in policy.free_text else t for i, t in enumerate(tokens)
    ]


def _values_of(options: Sequence[str], flag: str) -> list[str]:
    return [options[i + 1] for i, t in enumerate(options) if t == flag and i + 1 < len(options)]


def check_eval_command(argv: Sequence[str], policy: EvalCommandPolicy) -> None:
    """Raise unless ``argv`` follows ``policy`` exactly (prompt text is not inspected)."""
    if not argv or argv[0] != policy.executable:
        raise ValidationError(f"eval command must start with {policy.executable}")
    if tuple(argv[1 : 1 + len(policy.prefix)]) != policy.prefix:
        raise ValidationError(f"eval command must start with {policy.executable} "
                              f"{' '.join(policy.prefix)}")
    options = _options(argv, policy)
    for flag, value in policy.pinned.items():
        values = _values_of(options, flag)
        attached = [t for t in options if t != flag and _flag_name(t) == flag]
        if not values or any(v != value for v in values) or attached:
            raise ValidationError(f"eval command must pass {flag} {value!r} (only)")
    missing = sorted(
        f for f in policy.required if f not in (argv if f == "--" else options)
    )
    if missing:
        raise ValidationError(f"eval command must contain {', '.join(missing)}")
    for flag in policy.valued:
        if not _values_of(options, flag):
            raise ValidationError(f"eval command must pass {flag} <value>")
    bad = sorted(
        t for t in options
        if t in policy.forbidden or _flag_name(t) in policy.forbidden
    )
    if bad:
        raise ValidationError(f"eval command may not contain {', '.join(bad)}")
    if policy.executable == "codex":
        for value in _values_of(options, "-c"):
            if not _CODEX_CONFIG_RE.match(value):
                raise ValidationError(f"codex eval -c override not allowed: {value!r}")


def check_claude_mcp_config(config: dict[str, Any], mcp_url: str) -> None:
    """Exactly one server, ``evoskill``, over streamable HTTP at the configured URL."""
    servers = config.get("mcpServers")
    expected = {EVAL_SERVER_NAME: {"type": "http", "url": mcp_url}}
    if set(config) != {"mcpServers"} or servers != expected:
        raise ValidationError(f"eval MCP config must be exactly {json.dumps(expected)}")


def check_claude_settings(settings: dict[str, Any]) -> None:
    """Only an Elicitation hook for the evoskill server; no permissions or other hooks."""
    hooks = settings.get("hooks")
    if set(settings) != {"hooks"} or not isinstance(hooks, dict) or set(hooks) != {
        "Elicitation"
    }:
        raise ValidationError("eval settings may only hold hooks.Elicitation")
    for entry in hooks["Elicitation"]:
        if entry.get("matcher") != EVAL_SERVER_NAME:
            raise ValidationError("eval Elicitation hook must match the evoskill server only")
        for hook in entry.get("hooks", []):
            if hook.get("type") != "command":
                raise ValidationError("eval Elicitation hook must be a command hook")


__all__ = [
    "CLAUDE_ALLOWED_TOOLS",
    "CLAUDE_EVAL_POLICY",
    "CODEX_EVAL_POLICY",
    "EVAL_SERVER_NAME",
    "EvalCommandPolicy",
    "check_claude_mcp_config",
    "check_claude_settings",
    "check_eval_command",
]
