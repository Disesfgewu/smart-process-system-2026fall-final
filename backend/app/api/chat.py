"""問助理畫面路由：照片上傳、對話、即時 SSE 事件與人工核准（SPEC 7.2）。"""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, File, Request, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.agent.client import run_agent_turn
from app.agent.events import chat_event_bus, format_sse_frame
from app.applog import request_id_var
from app.db.session import get_db, get_session_factory
from app.services.approval import decide_approval_service
from app.services.chat import (
    create_conversation_service,
    create_user_message_service,
    delete_conversation_service,
    ensure_conversation_exists_service,
    get_conversation_detail_service,
)
from app.services.chat_helpers import build_approval_preview
from app.services.chat_inspections import save_uploaded_image_service

router = APIRouter(prefix="/api", tags=["chat"])

_background_tasks: set[asyncio.Task[Any]] = set()
# 每段對話目前執行中的助理回合；前端斷線重連或漏接事件時，據此判斷回合是否已結束
_running_turns: dict[int, asyncio.Task[Any]] = {}


def is_turn_running(conversation_id: int) -> bool:
    task = _running_turns.get(conversation_id)
    return task is not None and not task.done()


class SendMessageBody(BaseModel):
    content: str
    image_id: int | None = None


@router.post("/images")
async def upload_image(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
):
    raw = await file.read()
    return save_uploaded_image_service(db, file.filename, raw)


@router.post("/conversations")
def create_conversation(db: Session = Depends(get_db)):
    return create_conversation_service(db)


@router.get("/conversations/{conversation_id}")
def get_conversation(conversation_id: int, db: Session = Depends(get_db)):
    detail = get_conversation_detail_service(db, conversation_id)
    return {**detail, "turn_running": is_turn_running(conversation_id)}


@router.delete("/conversations/{conversation_id}")
def delete_conversation(conversation_id: int, db: Session = Depends(get_db)):
    return delete_conversation_service(db, conversation_id)


@router.post("/conversations/{conversation_id}/messages")
async def post_message(
    conversation_id: int,
    body: SendMessageBody,
    db: Session = Depends(get_db),
):
    user_msg = create_user_message_service(
        db,
        conversation_id,
        content=body.content,
        image_id=body.image_id,
    )
    req_id = request_id_var.get() or "chat-turn"
    task = asyncio.create_task(
        run_agent_turn(
            get_session_factory(),
            conversation_id=conversation_id,
            user_message_id=int(user_msg["message_id"]),
            user_content=str(user_msg["content"]),
            image_id=user_msg["image_id"],
            request_id=req_id,
        )
    )
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)
    _running_turns[conversation_id] = task
    task.add_done_callback(
        lambda t, cid=conversation_id: _running_turns.pop(cid, None) if _running_turns.get(cid) is t else None
    )
    return user_msg


@router.get("/conversations/{conversation_id}/events")
async def stream_conversation_events(
    conversation_id: int,
    request: Request,
):
    with get_session_factory()() as db:
        ensure_conversation_exists_service(db, conversation_id)

    async def _generator():
        sub = chat_event_bus.subscribe(conversation_id)
        _loop, queue = sub
        try:
            yield ": connected\n\n"
            while True:
                try:
                    item = await asyncio.wait_for(queue.get(), timeout=15.0)
                    yield format_sse_frame(item["event"], item["data"])
                except asyncio.TimeoutError:
                    if await request.is_disconnected():
                        break
                    yield ": keepalive\n\n"
        except asyncio.CancelledError:
            raise
        finally:
            chat_event_bus.unsubscribe(conversation_id, sub)

    return StreamingResponse(
        _generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/approvals/{approval_id}/approve")
def approve_pending_action(approval_id: int, db: Session = Depends(get_db)):
    res = decide_approval_service(db, approval_id, approved=True)
    if not res["has_waiter"]:
        res["preview"] = build_approval_preview(db, approval_id)
    return res


@router.post("/approvals/{approval_id}/reject")
def reject_pending_action(approval_id: int, db: Session = Depends(get_db)):
    res = decide_approval_service(db, approval_id, approved=False)
    if not res["has_waiter"]:
        res["preview"] = build_approval_preview(db, approval_id)
    return res
