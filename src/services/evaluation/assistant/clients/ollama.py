"""Ollama client: our own agent loop over Ollama ``/api/chat`` tools and the MCP client.

Each run opens one MCP session whose client name is the run's marker, lists the server's
tools, converts their input schemas to Ollama function tools, and loops: chat -> execute the
requested tool calls over MCP -> feed results back, for at most ``max_turns`` chat calls.
Elicitations are answered by the run's approval policy.
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from typing import Any, ClassVar

import httpx
import mcp.types as types

from src.services.evaluation.assistant.clients.base import ClientRequest, ClientResult
from src.services.evaluation.assistant.mcp_session import (
    SessionFactory,
    policy_elicitation,
    tool_text,
)

MARKER_PREFIX = "evoskill-assistant-eval"
ChatFn = Callable[[dict[str, Any]], Awaitable[dict[str, Any]]]


def to_ollama_tools(tools: list[types.Tool]) -> list[dict[str, Any]]:
    return [
        {
            "type": "function",
            "function": {
                "name": tool.name,
                "description": tool.description or "",
                "parameters": tool.inputSchema or {"type": "object", "properties": {}},
            },
        }
        for tool in tools
    ]


def http_chat(base_url: str, timeout_s: float) -> ChatFn:
    async def _chat(body: dict[str, Any]) -> dict[str, Any]:
        async with httpx.AsyncClient(timeout=timeout_s) as client:
            response = await client.post(f"{base_url.rstrip('/')}/api/chat", json=body)
            response.raise_for_status()
            return response.json()

    return _chat


def _arguments(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except ValueError:
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return {}


class OllamaClient:
    name: ClassVar[str] = "ollama"
    supports_elicitation = True

    def __init__(
        self,
        sessions: SessionFactory,
        model: str = "qwen2.5:7b",
        *,
        chat: ChatFn | None = None,
        base_url: str = "http://127.0.0.1:11434",
        max_turns: int = 8,
        timeout_s: float = 300.0,
    ) -> None:
        self.model = model
        self.max_turns = max_turns
        self._sessions = sessions
        self._chat = chat if chat is not None else http_chat(base_url, timeout_s)

    def marker(self, run_key: str) -> str | None:
        return f"{MARKER_PREFIX}:{run_key}"

    async def run(self, request: ClientRequest) -> ClientResult:
        marker = self.marker(request.run_key)
        assert marker is not None
        seen: list[dict[str, Any]] = []
        calls: list[dict[str, Any]] = []
        try:
            async with self._sessions(marker, policy_elicitation(request.policy, seen)) as s:
                listed = await s.list_tools()
                tools = to_ollama_tools(listed.tools)
                answer, error = await self._loop(s, request, tools, calls)
        except Exception as exc:
            return ClientResult("", error=f"{type(exc).__name__}: {exc}",
                                client_tool_calls=calls)
        return ClientResult(answer, error=error, client_tool_calls=calls,
                            raw=json.dumps({"elicitations": seen}, ensure_ascii=False))

    async def _loop(
        self,
        session: Any,
        request: ClientRequest,
        tools: list[dict[str, Any]],
        calls: list[dict[str, Any]],
    ) -> tuple[str, str | None]:
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": request.system_prompt},
            {"role": "user", "content": request.prompt},
        ]
        for _ in range(self.max_turns):
            reply = await self._chat(
                {"model": self.model, "messages": messages, "tools": tools, "stream": False,
                 "options": {"temperature": 0}}
            )
            message = reply.get("message") or {}
            tool_calls = message.get("tool_calls") or []
            messages.append(
                {"role": "assistant", "content": message.get("content") or "",
                 **({"tool_calls": tool_calls} if tool_calls else {})}
            )
            if not tool_calls:
                return str(message.get("content") or ""), None
            for tool_call in tool_calls:
                function = tool_call.get("function") or {}
                name = str(function.get("name") or "")
                args = _arguments(function.get("arguments"))
                try:
                    result = await session.call_tool(name, args)
                    text = tool_text(result)
                    content = f"ERROR: {text}" if result.isError else text
                except Exception as exc:
                    content = f"ERROR: {type(exc).__name__}: {exc}"
                calls.append({"tool": name, "arguments": args})
                messages.append({"role": "tool", "content": content, "tool_name": name})
        return "", f"no final answer within {self.max_turns} turns"


__all__ = ["MARKER_PREFIX", "OllamaClient", "http_chat", "to_ollama_tools"]
