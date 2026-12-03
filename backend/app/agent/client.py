"""disesfgewuAgent 對話助理整合：同程序 MCP 工具橋接、執行迴圈與即時事件推播。"""

from __future__ import annotations

import itertools
import json
import time
from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from disesfgewuAgent import AgentClient, IRREVERSIBLE, REVERSIBLE, Tool, ToolError

from app.agent.events import AppLlmAuditBridge, chat_event_bus
from app.agent.mcp_server import PartInspectorMCPServer, create_mcp_server
from app.agent.prompt import build_conversation_prompt, collect_turn_context
from app.applog import log_error, log_event, request_id_var
from app.config import PROJECT_ROOT
from app.db.models import Approval
from app.errors import (
    ERR_AGENT_EXCEPTION,
    ERR_AGENT_RUN_FAILED,
    ERR_TOOL_CALL_FAILED,
    ERR_TOOL_RPC_ERROR,
)
from app.services.chat import load_chat_system_prompt
from app.services.chat_helpers import build_approval_preview
from app.services.chat_inspections import create_assistant_message_service
from app.services.chat_models import resolve_active_chat_model
from app.services.tool_audit import ToolExecutionContext, use_tool_context
from app.services.tools_mgmt import ensure_embedding_env

_WRITE_TOOLS = frozenset({"propose_class", "add_sample"})


class InProcessMCPBridge:
    """同程序 JSON-RPC MCP 工具橋接，共用視覺模型權重與非同步核准等待事件。"""

    def __init__(self, server: PartInspectorMCPServer) -> None:
        self._server = server
        self._seq = itertools.count(1)

    async def build_agent_tools(self) -> list[Tool]:
        """透過 MCP initialize 與 tools/list 動態取得目前啟用的工具清單。"""
        await self._server.handle(
            {"jsonrpc": "2.0", "id": next(self._seq), "method": "initialize", "params": {"protocolVersion": "2025-06-18"}}
        )
        listed = await self._server.handle({"jsonrpc": "2.0", "id": next(self._seq), "method": "tools/list", "params": {}})
        specs = ((listed or {}).get("result") or {}).get("tools") or []
        tools: list[Tool] = []
        for spec in specs:
            name = str(spec["name"])
            is_write = name in _WRITE_TOOLS
            tools.append(
                Tool(
                    name=name,
                    func=self._make_caller(name),
                    description=str(spec.get("description") or ""),
                    input_schema=spec.get("inputSchema") or {"type": "object", "properties": {}},
                    effect=IRREVERSIBLE if is_write else REVERSIBLE,
                    timeout=660.0 if is_write else 180.0,
                )
            )
        return tools

    def _make_caller(self, tool_name: str):
        async def _call(**kwargs: Any) -> Any:
            resp = await self._server.handle(
                {
                    "jsonrpc": "2.0",
                    "id": next(self._seq),
                    "method": "tools/call",
                    "params": {"name": tool_name, "arguments": kwargs},
                }
            )
            if resp and "error" in resp:
                msg = (resp["error"] or {}).get("message") or ERR_TOOL_RPC_ERROR.message
                raise ToolError(str(msg))
            result = (resp or {}).get("result") or {}
            content_list = result.get("content") or []
            text = "\n".join(str(item.get("text") or "") for item in content_list if item.get("type") == "text").strip()
            if result.get("isError"):
                raise ToolError(text or ERR_TOOL_CALL_FAILED.message)
            if not text:
                return {}
            try:
                return json.loads(text)
            except json.JSONDecodeError:
                return {"text": text}

        return _call


async def run_agent_turn(
    session_factory: sessionmaker[Session],
    *,
    conversation_id: int,
    user_message_id: int,
    user_content: str,
    image_id: int | None,
    request_id: str,
    approval_timeout_seconds: float = 600.0,
    with_skills: bool = True,
) -> dict[str, Any]:
    """背景執行一輪對話助理（工具呼叫、即時 SSE 步驟與人工核准流程）。"""
    tok = request_id_var.set(request_id)
    t0 = time.perf_counter()
    skills_dir = PROJECT_ROOT / "backend" / "skills"
    skills_cfg = skills_dir / ("skills.json" if with_skills else "skills_empty.json")
    client: AgentClient | None = None

    try:
        with session_factory() as db:
            model_id, model_name, api_cfg = resolve_active_chat_model(db)
            eff_img_id, recent_turns, latest_insp_id, pending_cands = collect_turn_context(
                db, conversation_id, user_message_id, image_id
            )

        full_prompt = build_conversation_prompt(
            current_message=user_content,
            image_id=eff_img_id,
            recent_turns=recent_turns,
            latest_inspection_id=latest_insp_id,
            pending_candidate_ids=pending_cands,
        )

        def _on_approval_required(payload: dict[str, Any]) -> None:
            enriched = dict(payload)
            try:
                with session_factory() as pdb:
                    enriched.update(build_approval_preview(pdb, int(payload["approval_id"])))
            except Exception:
                pass
            chat_event_bus.publish(conversation_id, "approval_required", enriched)

        def _on_approval_resolved(payload: dict[str, Any]) -> None:
            enriched = dict(payload)
            try:
                with session_factory() as pdb:
                    row = pdb.get(Approval, int(payload["approval_id"]))
                    if row is not None:
                        enriched.update(build_approval_preview(pdb, int(row.approval_id)))
            except Exception:
                pass
            chat_event_bus.publish(conversation_id, "approval_resolved", enriched)

        ctx = ToolExecutionContext(
            message_id=user_message_id,
            approval_timeout_seconds=approval_timeout_seconds,
            on_step_started=lambda p: chat_event_bus.publish(conversation_id, "step_started", p),
            on_step_finished=lambda p: chat_event_bus.publish(conversation_id, "step_finished", p),
            on_approval_required=_on_approval_required,
            on_approval_resolved=_on_approval_resolved,
        )

        ensure_embedding_env()
        bridge = InProcessMCPBridge(create_mcp_server(session_factory=session_factory))
        agent_tools = await bridge.build_agent_tools()

        client = AgentClient(
            skillConfigPath=str(skills_cfg),
            skillFolderPath=str(skills_dir),
            apiConfig=[api_cfg],
            tools=agent_tools,
            toolProtocol="native",
            multimodal=False,
            onApprove=None,
            auditLog=AppLlmAuditBridge(),
            maxIterations=12,
            maxToolCalls=12,
            maxRetries=1,
            requestTimeout=180.0,
        )

        log_event(
            "agent.run.start",
            {"conversation_id": conversation_id, "message_id": user_message_id, "model": model_name, "with_skills": with_skills},
            {"tools_count": len(agent_tools)},
            0,
        )

        with use_tool_context(ctx):
            result = await client.ask(systemPrompt=load_chat_system_prompt(), userPrompt=full_prompt)

        elapsed_ms = (time.perf_counter() - t0) * 1000
        status = str(result.get("status") or "error")
        answer = str(result.get("answer") or "").strip()

        if status == "error" or not answer:
            log_event(
                "agent.run.finish",
                {"conversation_id": conversation_id, "message_id": user_message_id, "model": model_name},
                {"status": status, "error": str(result.get("error") or ERR_AGENT_RUN_FAILED.message)},
                elapsed_ms,
                level="ERROR",
            )
            chat_event_bus.publish(
                conversation_id,
                "run_failed",
                {
                    "message": ERR_AGENT_RUN_FAILED.message,
                    "hint": ERR_AGENT_RUN_FAILED.hint,
                    "message_id": user_message_id,
                },
            )
            return {"status": "error", "error": ERR_AGENT_RUN_FAILED.message}

        with session_factory() as db:
            saved = create_assistant_message_service(
                db,
                conversation_id=conversation_id,
                user_message_id=user_message_id,
                model_id=model_id,
                content=answer,
            )
            assistant_id = int(saved["message_id"])
            created_iso = str(saved["created_at"])
            turn_insp_id = saved["inspection_id"]

        log_event(
            "agent.run.finish",
            {"conversation_id": conversation_id, "message_id": user_message_id, "model": model_name},
            {
                "status": status,
                "assistant_message_id": assistant_id,
                "iterations": result.get("iterations"),
                "matched_skills": getattr(client, "_matchedSkillCount", 0),
                "usage": result.get("usage"),
            },
            elapsed_ms,
        )
        chat_event_bus.publish(
            conversation_id,
            "message",
            {
                "message_id": assistant_id,
                "reply_to_message_id": user_message_id,
                "role": "assistant",
                "content": answer,
                "created_at": created_iso,
                "inspection_id": int(turn_insp_id) if turn_insp_id is not None else None,
            },
        )
        return {"status": "done", "assistant_message_id": assistant_id, "answer": answer}

    except Exception as exc:
        elapsed_ms = (time.perf_counter() - t0) * 1000
        log_error("agent.run.exception", {"conversation_id": conversation_id, "message_id": user_message_id}, exc, elapsed_ms)
        chat_event_bus.publish(
            conversation_id,
            "run_failed",
            {
                "message": ERR_AGENT_EXCEPTION.message,
                "hint": ERR_AGENT_EXCEPTION.hint,
                "message_id": user_message_id,
            },
        )
        return {"status": "error"}
    finally:
        if client is not None:
            try:
                await client.aclose()
            except Exception:
                pass
        request_id_var.reset(tok)
