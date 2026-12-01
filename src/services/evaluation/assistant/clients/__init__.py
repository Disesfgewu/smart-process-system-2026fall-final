"""Model clients of the assistant benchmark, chosen by name."""

from __future__ import annotations

from src.services.evaluation.assistant.clients.base import (
    AssistantClient,
    ClientRequest,
    ClientResult,
    ProcessOutput,
    SubprocessRunner,
    run_subprocess,
)
from src.services.evaluation.assistant.clients.cli import ClaudeCliClient, CodexCliClient
from src.services.evaluation.assistant.clients.ollama import OllamaClient

CLIENT_NAMES = ("ollama", "claude", "codex")
DEFAULT_MODELS = {"ollama": "qwen2.5:7b", "claude": "sonnet", "codex": "gpt-6.1-sol"}


def build_client(
    name: str,
    *,
    mcp_url: str,
    model: str | None = None,
    ollama_url: str = "http://127.0.0.1:11434",
    max_turns: int = 8,
    effort: str | None = None,
) -> AssistantClient:
    from src.core.errors import ValidationError

    chosen = model or DEFAULT_MODELS.get(name, "")
    if name == "ollama":
        from src.services.evaluation.assistant.mcp_session import streamable_http_sessions

        return OllamaClient(
            streamable_http_sessions(mcp_url), chosen, base_url=ollama_url, max_turns=max_turns
        )
    if name == "claude":
        return ClaudeCliClient(mcp_url, chosen, max_turns=max_turns)
    if name == "codex":
        return CodexCliClient(mcp_url, chosen, effort=effort)
    raise ValidationError(f"Unknown client {name!r} (choose from {', '.join(CLIENT_NAMES)})")


__all__ = [
    "CLIENT_NAMES",
    "DEFAULT_MODELS",
    "AssistantClient",
    "ClaudeCliClient",
    "ClientRequest",
    "ClientResult",
    "CodexCliClient",
    "OllamaClient",
    "ProcessOutput",
    "SubprocessRunner",
    "build_client",
    "run_subprocess",
]
