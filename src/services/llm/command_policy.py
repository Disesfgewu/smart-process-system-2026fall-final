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

    ``pinned``: each flag must appear, and every occurrence must be followed by that value.
    ``required``: flags that must appear. ``forbidden``: tokens that may not appear at all,
    alone or as the name part of ``--flag=value``.
    """

    pinned: Mapping[str, str]
    required: frozenset[str]
    forbidden: frozenset[str]


# Claude Code may only read files: Read is the sole tool, no MCP, no session, no bypass.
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


def _pinned_broken(command: tuple[str, ...], flag: str, value: str) -> bool:
    """The flag is missing, followed by another value somewhere, or given as ``flag=...``."""
    positions = [i for i, token in enumerate(command) if token == flag]
    return (
        not positions
        or any(command[i + 1 : i + 2] != (value,) for i in positions)
        or any(token.startswith(flag + "=") for token in command)
    )


def _check_policy(
    provider: str, executable: str, command: tuple[str, ...], policy: CommandPolicy
) -> None:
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
    # A forbidden flag is refused both as "--flag value" and as "--flag=value".
    bad = sorted(
        token
        for token in command
        if token in policy.forbidden or token.partition("=")[0] in policy.forbidden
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
