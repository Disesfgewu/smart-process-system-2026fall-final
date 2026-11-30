"""Command-template policy: allowed placeholders, absolute-path refusal, CommandPolicy checks.

A provider's command template comes only from config/providers.json; this module is the single
check every template passes before the registry accepts it.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import PurePosixPath, PureWindowsPath

from src.core.errors import ValidationError
from src.schemas.llm import ProviderSpec

# Placeholders a command template may use; the router fills the first two per call.
ROUTER_PLACEHOLDERS: frozenset[str] = frozenset({"prompt", "modelName"})
REGISTRY_PLACEHOLDERS: frozenset[str] = frozenset({"effort", "storageDir"})
ALLOWED_PLACEHOLDERS: frozenset[str] = ROUTER_PLACEHOLDERS | REGISTRY_PLACEHOLDERS
_PLACEHOLDER_RE = re.compile(r"\{([^{}]*)\}")


@dataclass(frozen=True)
class CommandPolicy:
    """What an executable's command template must and must not contain.

    ``prefix``: the tokens that must directly follow the executable (a subcommand).
    ``pinned``: each flag must appear, and every occurrence must be followed by that value.
    ``required``: flags that must appear. ``forbidden``: tokens that may not appear at all.
    Flags are also recognized in their attached forms (``--flag=value``, ``-xvalue``), which
    are refused for pinned and forbidden flags.
    """

    pinned: Mapping[str, str]
    required: frozenset[str]
    forbidden: frozenset[str]
    prefix: tuple[str, ...] = ()


# Claude Code may only read files: Read is the sole tool, no MCP, no session, no bypass.
# codex runs `codex exec` in the read-only sandbox, rooted at the storage dir, without the
# user's config.toml (no user MCP servers or hooks), no session files, and with -c allowed
# only for the reasoning effort; every option that writes files or widens access is refused.
COMMAND_POLICIES: dict[str, CommandPolicy] = {
    "claude": CommandPolicy(
        pinned={"--tools": "Read", "--allowedTools": "Read", "--add-dir": "{storageDir}"},
        required=frozenset({"--safe-mode", "--strict-mcp-config", "--no-session-persistence"}),
        forbidden=frozenset(
            {
                "--allowed-tools",
                "--disallowedTools",
                "--disallowed-tools",
                "--dangerously-skip-permissions",
                "--allow-dangerously-skip-permissions",
                "--permission-mode",
                "--mcp-config",
                "--plugin-dir",
                "--settings",
                "--agents",
                "Bash",
                "Write",
                "Edit",
                "MultiEdit",
                "NotebookEdit",
                "WebFetch",
                "WebSearch",
            }
        ),
    ),
    "codex": CommandPolicy(
        prefix=("exec",),
        pinned={
            "--sandbox": "read-only",
            "--color": "never",
            "--cd": "{storageDir}",
            "-m": "{modelName}",
            "-c": "model_reasoning_effort={effort}",
        },
        required=frozenset(
            {"--skip-git-repo-check", "--ephemeral", "--ignore-user-config", "--"}
        ),
        forbidden=frozenset(
            {
                "-s",
                "-C",
                "--config",
                "--model",
                "--add-dir",
                "--dangerously-bypass-approvals-and-sandbox",
                "--dangerously-bypass-hook-trust",
                "--full-auto",
                "--yolo",
                "--approve-for-me",
                "-a",
                "--ask-for-approval",
                "--trust",
                "--enable",
                "--disable",
                "-p",
                "--profile",
                "--remote",
                "--remote-auth-token-env",
                "--oss",
                "--local-provider",
                "--worktree",
                "--cyber-access-program",
                "-o",
                "--output-last-message",
                "--output-schema",
                "--json",
                "resume",
                "fork",
                "review",
            }
        ),
    ),
}


def _is_absolute_path(text: str) -> bool:
    return (
        text.startswith("~")
        or PurePosixPath(text).is_absolute()
        or PureWindowsPath(text).is_absolute()
    )


def _check_token(provider: str, token: str) -> None:
    """A token may hold only allowed placeholders and no absolute path (also after ``=``)."""
    for name in _PLACEHOLDER_RE.findall(token):
        if name not in ALLOWED_PLACEHOLDERS:
            raise ValidationError(
                f"Provider {provider!r}: unknown placeholder {{{name}}} in {token!r} "
                f"(allowed: {', '.join(sorted(ALLOWED_PLACEHOLDERS))})"
            )
    for piece in (token, *token.split("=")[1:]):
        if _is_absolute_path(piece):
            raise ValidationError(
                f"Provider {provider!r}: command may not hold an absolute path ({token!r}); "
                "use the {storageDir} placeholder"
            )


def _flag_name(token: str) -> str:
    """The flag a token names: ``--flag=value`` -> ``--flag``, ``-xvalue`` -> ``-x``."""
    if token.startswith("-") and not token.startswith("--") and len(token) > 2:
        return token[:2]
    return token.partition("=")[0]


def _pinned_broken(command: tuple[str, ...], flag: str, value: str) -> bool:
    """The flag is missing, followed by another value somewhere, or given attached."""
    positions = [i for i, token in enumerate(command) if token == flag]
    return (
        not positions
        or any(command[i + 1 : i + 2] != (value,) for i in positions)
        or any(token != flag and _flag_name(token) == flag for token in command)
    )


def _check_policy(
    provider: str, executable: str, command: tuple[str, ...], policy: CommandPolicy
) -> None:
    if command[1 : 1 + len(policy.prefix)] != policy.prefix:
        raise ValidationError(
            f"Provider {provider!r}: {executable} command must start with "
            f"{executable} {' '.join(policy.prefix)}"
        )
    for flag, value in policy.pinned.items():
        if _pinned_broken(command, flag, value):
            raise ValidationError(
                f"Provider {provider!r}: {executable} command must pass {flag} {value} "
                "(and nothing else for that flag)"
            )
    missing = sorted(policy.required.difference(command))
    if missing:
        raise ValidationError(
            f"Provider {provider!r}: {executable} command must contain {', '.join(missing)}"
        )
    # A forbidden flag is refused alone and in its attached forms ("--flag=v", "-xv").
    bad = sorted(
        token
        for token in command
        if token in policy.forbidden or _flag_name(token) in policy.forbidden
    )
    if bad:
        raise ValidationError(
            f"Provider {provider!r}: {executable} command may not contain {', '.join(bad)}"
        )


def validate_command_template(spec: ProviderSpec) -> None:
    """Reject unknown placeholders, absolute paths, and templates breaking a CommandPolicy."""
    command = spec.command
    executable = command[0]
    if "{" in executable or "/" in executable or "\\" in executable:
        raise ValidationError(
            f"Provider {spec.name!r}: command[0] must be a bare executable name, "
            f"got {executable!r}"
        )
    for token in command:
        _check_token(spec.name, token)
    policy = COMMAND_POLICIES.get(executable)
    if policy is not None:
        _check_policy(spec.name, executable, command, policy)


__all__ = [
    "ALLOWED_PLACEHOLDERS",
    "COMMAND_POLICIES",
    "REGISTRY_PLACEHOLDERS",
    "ROUTER_PLACEHOLDERS",
    "CommandPolicy",
    "validate_command_template",
]
