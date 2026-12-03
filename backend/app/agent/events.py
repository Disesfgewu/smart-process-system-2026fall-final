"""對話即時事件匯流排（SSE 發布與日誌）及語言模型互動稽核橋接（SPEC 第 3.3 節）。"""

from __future__ import annotations

import asyncio
import json
import threading
from collections import defaultdict
from typing import Any

from app.applog import log_event, summarize_value


def _safe_sse_summary(event_type: str, data: dict[str, Any]) -> dict[str, Any]:
    if event_type in ("step_started", "step_finished"):
        return {
            "call_id": data.get("call_id"),
            "display_name": data.get("display_name"),
            "attempt_no": data.get("attempt_no"),
            "status": data.get("status"),
            "summary": data.get("summary"),
            "duration_ms": data.get("duration_ms"),
        }
    if event_type in ("approval_required", "approval_resolved"):
        return {
            "approval_id": data.get("approval_id"),
            "action": data.get("action"),
            "status": data.get("status"),
            "approved": data.get("approved"),
            "candidate_id": data.get("candidate_id"),
        }
    return {
        "message_id": data.get("message_id"),
        "inspection_id": data.get("inspection_id"),
        "message": data.get("message"),
    }


class ConversationEventBus:
    """以 conversation_id 分流的多訂閱者即時事件佇列，每筆發布均寫入日誌。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._subscribers: dict[
            int, list[tuple[asyncio.AbstractEventLoop, asyncio.Queue[dict[str, Any]]]]
        ] = defaultdict(list)

    def subscribe(
        self, conversation_id: int
    ) -> tuple[asyncio.AbstractEventLoop, asyncio.Queue[dict[str, Any]]]:
        """為單次 SSE 連線建立專屬佇列並註冊到指定對話。"""
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        with self._lock:
            self._subscribers[int(conversation_id)].append((loop, queue))
        return loop, queue

    def unsubscribe(
        self,
        conversation_id: int,
        subscriber: tuple[asyncio.AbstractEventLoop, asyncio.Queue[dict[str, Any]]],
    ) -> None:
        """移除已中斷或結束之 SSE 連線訂閱者。"""
        with self._lock:
            items = self._subscribers.get(int(conversation_id))
            if not items:
                return
            try:
                items.remove(subscriber)
            except ValueError:
                pass
            if not items:
                self._subscribers.pop(int(conversation_id), None)

    def publish(self, conversation_id: int | None, event_type: str, data: dict[str, Any]) -> None:
        """從任意執行緒推播 SSE 事件並於日誌完整記錄事件種類與摘要。"""
        if conversation_id is None:
            return
        with self._lock:
            targets = list(self._subscribers.get(int(conversation_id), ()))
        log_event(
            f"sse.{event_type}",
            {"conversation_id": int(conversation_id), "subscribers": len(targets)},
            _safe_sse_summary(event_type, data),
            0,
        )
        if not targets:
            return
        payload = {"event": str(event_type), "data": dict(data)}
        for loop, queue in targets:
            if loop.is_closed():
                continue
            try:
                loop.call_soon_threadsafe(queue.put_nowait, payload)
            except RuntimeError:
                pass


class AppLlmAuditBridge:
    """轉接 disesfgewuAgent AuditLog 介面，將每次 LLM 請求、回應與用量記進 app.log。"""

    def __init__(self) -> None:
        self._ctx: dict[str, Any] = {}

    def bind(self, **context: Any) -> None:
        for key, value in context.items():
            if value is None:
                self._ctx.pop(key, None)
            else:
                self._ctx[key] = value

    def record(self, event: dict[str, Any]) -> dict[str, Any]:
        kind = str(event.get("kind") or "")
        if kind == "model":
            req_raw = event.get("request") or {}
            resp_raw = event.get("response") or {}
            err = event.get("error")
            log_event(
                "llm.exchange",
                {
                    "session": self._ctx.get("session"),
                    "model": event.get("model"),
                    "protocol": event.get("protocol"),
                    "attempt": event.get("attempt"),
                    "messages_count": len(req_raw.get("messages") or []) if isinstance(req_raw, dict) else 0,
                    "tools_count": len(req_raw.get("tools") or []) if isinstance(req_raw, dict) else 0,
                },
                {
                    "stop_reason": resp_raw.get("stop_reason") if isinstance(resp_raw, dict) else None,
                    "tool_calls": [
                        f"{tc.get('name')}({summarize_value(tc.get('input') or {})})"
                        for tc in (resp_raw.get("tool_calls") or [])
                    ]
                    if isinstance(resp_raw, dict)
                    else [],
                    "text": resp_raw.get("text") if isinstance(resp_raw, dict) else "",
                    "usage": resp_raw.get("usage") if isinstance(resp_raw, dict) else None,
                    "error": str(err) if err else None,
                },
                float(event.get("duration_ms") or 0),
                level="WARNING" if err else "INFO",
                keep_full=True,
            )
        return dict(event)


def format_sse_frame(event_type: str, data: dict[str, Any]) -> str:
    """格式化標準 Server-Sent Events 訊框字串。"""
    body = json.dumps(data, ensure_ascii=False)
    return f"event: {event_type}\ndata: {body}\n\n"


chat_event_bus = ConversationEventBus()
