"""Unified exception hierarchy for EvoSkill-MCP."""

from __future__ import annotations

from collections.abc import Sequence


class EvoSkillError(Exception):
    """Base error for all EvoSkill-MCP failures."""


class _ArgumentError(EvoSkillError):
    """Error about one argument: optionally names the ``field`` and its ``allowed`` values.

    Both are optional so every existing ``raise ValidationError("...")`` keeps working; the
    MCP tool boundary forwards them to callers in the ``structured`` error style.
    """

    def __init__(
        self,
        *args: object,
        field: str | None = None,
        allowed: Sequence[str] | None = None,
    ) -> None:
        super().__init__(*args)
        self.field = field
        self.allowed = list(allowed) if allowed is not None else None


class ValidationError(_ArgumentError):
    """Raised when user input, SKILL.md, URI, or domain data is invalid."""


class NotFoundError(_ArgumentError):
    """Raised when a requested resource or database record does not exist."""


class SafetyError(EvoSkillError):
    """Raised when an operation is blocked by the L0-L3 safety policy."""


class BackendError(EvoSkillError):
    """Raised when an external or infrastructure backend (DB/MCP/LLM/vision) fails."""
