"""The harness's MCP client boundary: sessions, risk-checked tool calls, L2 elicitation."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AsyncExitStack, asynccontextmanager
from datetime import timedelta
from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid4

import mcp.types as types
from mcp import ClientSession

from src.core.config import Settings
from src.core.errors import BackendError, EvoSkillError, SafetyError
from src.core.version import __version__
from src.schemas.common import RiskLevel, RunEventType
from src.schemas.inspection import ApprovalRequest
from src.services.inspection._mcp_client import (
    Connect,
    ElicitationFn,
    _default_connect,
    _error_from_tool_message,
    _extract_tool_text,
    _is_mcp_timeout,
)
from src.services.safety import requires_approval, risk_of

if TYPE_CHECKING:
    from src.services.llm.reasoner import Reasoner

logger = logging.getLogger(__name__)

Approve = Callable[[ApprovalRequest], Awaitable[bool]]
EmitEvent = Callable[[RunEventType, dict[str, Any]], Awaitable[None]]


class McpToolClient:
    """Opens MCP sessions and calls tools through the sole risk-checked client boundary."""

    def __init__(
        self,
        settings: Settings,
        connect: Connect | None,
        client_name_prefix: str,
    ) -> None:
        self._settings = settings
        self._connect: Connect = (
            connect
            if connect is not None
            else _default_connect(
                settings.mcp_url,
                tool_timeout_s=settings.mcp_tool_timeout_s,
                publish_timeout_s=settings.mcp_publish_timeout_s,
            )
        )
        self._client_name_prefix = client_name_prefix

    def _tool_timeout_s(self, risk: RiskLevel) -> float:
        """Select per-call MCP timeout: approval-gated publish tools use the longer window."""
        if requires_approval(risk):
            return self._settings.mcp_publish_timeout_s
        return self._settings.mcp_tool_timeout_s

    def client_name(self, reasoner: Reasoner) -> str:
        return f"{self._client_name_prefix}:{reasoner.backend}"

    @asynccontextmanager
    async def open_session(
        self,
        elicitation_callback: ElicitationFn | None,
        reasoner: Reasoner,
    ) -> AsyncIterator[ClientSession]:
        client_info = types.Implementation(name=self.client_name(reasoner), version=__version__)
        stack = AsyncExitStack()
        try:
            mcp_session = await stack.enter_async_context(
                self._connect(elicitation_callback, client_info)
            )
        except EvoSkillError:
            await stack.aclose()
            raise
        except BaseException as exc:
            await stack.aclose()
            if isinstance(exc, (asyncio.CancelledError, KeyboardInterrupt, SystemExit)):
                raise
            detail = str(exc) or type(exc).__name__
            logger.error("MCP connection failed: %s", detail)
            raise BackendError(f"MCP connection failed: {detail}") from exc

        try:
            yield mcp_session
        finally:
            try:
                await stack.aclose()
            except Exception as exc:
                logger.warning("Error closing MCP session: %s", exc)

    async def call_tool(
        self,
        mcp_session: ClientSession,
        tool_name: str,
        arguments: dict[str, Any],
        *,
        emit_event: EmitEvent,
    ) -> dict[str, Any]:
        """Invoke an MCP tool through the sole risk-checked client boundary."""
        risk = risk_of(tool_name)
        if risk == RiskLevel.L3:
            raise SafetyError(
                f"Tool {tool_name!r} is classified as L3 and blocked by safety policy"
            )

        await emit_event(
            RunEventType.TOOL_CALL,
            {"tool": tool_name, "risk_level": risk.value, "arguments": arguments},
        )

        async def _emit_error(err_text: str) -> None:
            await emit_event(
                RunEventType.TOOL_RESULT,
                {"tool": tool_name, "ok": False, "error": err_text},
            )

        timeout_s = self._tool_timeout_s(risk)
        try:
            if isinstance(mcp_session, ClientSession):
                call = mcp_session.call_tool(
                    tool_name,
                    arguments,
                    read_timeout_seconds=timedelta(seconds=timeout_s),
                )
            else:
                call = mcp_session.call_tool(tool_name, arguments)
            raw_result = await asyncio.wait_for(call, timeout=timeout_s)
        except asyncio.CancelledError as exc:
            await _emit_error(str(exc) or type(exc).__name__)
            raise
        except Exception as exc:
            if _is_mcp_timeout(exc):
                err_text = f"MCP tool {tool_name!r} timed out after {timeout_s}s"
                await _emit_error(err_text)
                logger.error("MCP tool %s timed out after %ss", tool_name, timeout_s)
                raise BackendError(err_text) from exc
            if isinstance(exc, EvoSkillError):
                await _emit_error(str(exc) or type(exc).__name__)
                raise
            detail = str(exc) or type(exc).__name__
            err_text = f"MCP tool {tool_name!r} failed: {detail}"
            await _emit_error(err_text)
            logger.error("MCP tool %s raised transport error: %s", tool_name, detail)
            raise BackendError(err_text) from exc

        text = _extract_tool_text(raw_result)
        if raw_result.isError:
            err = _error_from_tool_message(tool_name, text)
            await _emit_error(text or str(err))
            raise err

        try:
            payload = json.loads(text)
        except ValueError as exc:
            err_text = f"Invalid JSON payload from MCP tool {tool_name!r}: {exc}"
            await _emit_error(err_text)
            raise BackendError(err_text) from exc

        if not isinstance(payload, dict):
            err_text = f"Expected JSON object from MCP tool {tool_name!r}, got {type(payload)}"
            await _emit_error(err_text)
            raise BackendError(err_text)

        await emit_event(
            RunEventType.TOOL_RESULT,
            {"tool": tool_name, "ok": True, "result": payload},
        )
        return payload


def make_elicitation_callback(
    *,
    emit_event: EmitEvent,
    approve: Approve,
    build_request: Callable[[UUID, types.ElicitRequestParams], ApprovalRequest],
) -> ElicitationFn:
    """Build the unified MCP elicitation callback shared by all L2 approval flows."""

    async def _elicitation_cb(
        _ctx: Any,
        params: types.ElicitRequestParams,
    ) -> types.ElicitResult:
        approval_id = uuid4()
        request = build_request(approval_id, params)
        await emit_event(RunEventType.APPROVAL_REQUIRED, request.model_dump(mode="json"))
        approved = bool(await approve(request))
        await emit_event(
            RunEventType.APPROVAL_RESOLVED,
            {"approval_id": str(approval_id), "approved": approved},
        )
        if approved:
            return types.ElicitResult(action="accept", content={"approved": True})
        return types.ElicitResult(action="decline")

    return _elicitation_cb
