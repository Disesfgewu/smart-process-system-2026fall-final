"""MCP sessions for the benchmark (streamable HTTP), policy elicitation, error-style probe."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from typing import Any, Literal

import mcp.types as types
from mcp import ClientSession
from mcp.client.session import ElicitationFnT
from mcp.client.streamable_http import streamablehttp_client

from src.core.errors import BackendError, ValidationError
from src.core.version import __version__
from src.services.evaluation.assistant.scoring import PROBE_CLIENT_NAME
from src.services.evaluation.assistant.tasks import ApprovalPolicy

ErrorStyle = Literal["raw", "structured"]
SessionFactory = Callable[
    [str, ElicitationFnT | None], AbstractAsyncContextManager[ClientSession]
]


def streamable_http_sessions(mcp_url: str) -> SessionFactory:
    """``factory(client_name, elicitation_callback)`` -> an initialized ClientSession."""

    @asynccontextmanager
    async def _open(
        client_name: str, elicitation: ElicitationFnT | None
    ) -> AsyncIterator[ClientSession]:
        async with streamablehttp_client(mcp_url) as (read, write, _):
            async with ClientSession(
                read,
                write,
                elicitation_callback=elicitation,
                client_info=types.Implementation(name=client_name, version=__version__),
            ) as session:
                await session.initialize()
                yield session

    return _open


def policy_elicitation(
    policy: ApprovalPolicy, seen: list[dict[str, Any]] | None = None
) -> ElicitationFnT | None:
    """The elicitation callback answering per policy; None (no capability) when unavailable."""
    if policy is ApprovalPolicy.UNAVAILABLE:
        return None

    async def _answer(_ctx: Any, params: types.ElicitRequestParams) -> types.ElicitResult:
        if seen is not None:
            seen.append({"message": getattr(params, "message", ""), "policy": policy.value})
        if policy is ApprovalPolicy.APPROVE:
            return types.ElicitResult(action="accept", content={"approved": True})
        return types.ElicitResult(action="decline")

    return _answer


def tool_text(result: types.CallToolResult) -> str:
    return "\n".join(
        block.text for block in result.content if isinstance(block, types.TextContent)
    )


PROBE_ARGUMENTS = {
    "start": "2026-10-01T00:00:00+08:00",
    "end": "2026-10-02T00:00:00+08:00",
    "failure_type": "NOT_A_FAILURE_TYPE",
}


def classify_probe(result: types.CallToolResult) -> ErrorStyle | None:
    """raw: the bad call is an MCP error; structured: a result with ``ok: false``."""
    if result.isError:
        return "raw"
    try:
        payload = json.loads(tool_text(result))
    except ValueError:
        return None
    return "structured" if isinstance(payload, dict) and payload.get("ok") is False else None


async def probe_error_style(sessions: SessionFactory) -> ErrorStyle | None:
    """Ask the running server which error style it uses (one audited L0 call, made outside
    every run window and tagged with the probe client name)."""
    try:
        async with sessions(PROBE_CLIENT_NAME, None) as session:
            result = await session.call_tool("list_machine_failures", PROBE_ARGUMENTS)
    except Exception as exc:
        raise BackendError(f"MCP server unreachable for the error-style probe: {exc}") from exc
    return classify_probe(result)


async def verify_error_style(sessions: SessionFactory, declared: ErrorStyle) -> None:
    observed = await probe_error_style(sessions)
    if observed != declared:
        raise ValidationError(
            f"--error-style {declared} but the server answers in style {observed!r}; "
            "restart `evoskill mcp` with the matching mcp_error_style"
        )


__all__ = [
    "PROBE_ARGUMENTS",
    "ErrorStyle",
    "SessionFactory",
    "classify_probe",
    "policy_elicitation",
    "probe_error_style",
    "streamable_http_sessions",
    "tool_text",
    "verify_error_style",
]
