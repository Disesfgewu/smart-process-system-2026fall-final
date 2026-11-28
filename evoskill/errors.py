"""Unified exception hierarchy for EvoSkill-MCP."""


class EvoSkillError(Exception):
    """Base error for all EvoSkill-MCP failures."""


class ValidationError(EvoSkillError):
    """Raised when user input, SKILL.md, URI, or domain data is invalid."""


class NotFoundError(EvoSkillError):
    """Raised when a requested resource or database record does not exist."""


class SafetyError(EvoSkillError):
    """Raised when an operation is blocked by the L0-L3 safety policy."""


class BackendError(EvoSkillError):
    """Raised when an external or infrastructure backend (DB/MCP/LLM/vision) fails."""
