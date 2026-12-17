"""問助理圖片上傳與對話資料管理服務（SPEC 第 4.8、7.2 節）。"""

from __future__ import annotations

import time
from collections import defaultdict
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agent.prompt import load_system_prompt
from app.applog import log_event
from app.db.models import (
    Approval,
    Conversation,
    Inspection,
    Message,
    ToolCall,
    ToolSetting,
    UploadedImage,
)
from app.errors import ERR_EMPTY_MESSAGE, ERR_RECORD_NOT_FOUND, AppError
from app.services.chat_helpers import (
    build_approval_preview,
    build_inspection_detail_payload,
    serialize_tool_call_step,
)
from app.services.inspection_classify import commit_and_log


def load_chat_system_prompt() -> str:
    """於每輪實際呼叫模型時重新載入共用系統規則。"""
    return load_system_prompt()


def create_conversation_service(db: Session) -> dict[str, Any]:
    """建立一段新的對話紀錄。"""
    t0 = time.perf_counter()
    conv = Conversation()
    db.add(conv)
    db.flush()
    cid = int(conv.conversation_id)
    commit_and_log(db, [("conversation", cid, "insert")])
    log_event("service.chat.create_conversation", None, {"conversation_id": cid}, (time.perf_counter() - t0) * 1000)
    return {"conversation_id": cid, "started_at": conv.started_at.isoformat()}


def ensure_conversation_exists_service(db: Session, conversation_id: int) -> None:
    """輕量檢查對話是否存在，供 SSE 連線驗證用。"""
    if db.get(Conversation, conversation_id) is None:
        raise AppError(ERR_RECORD_NOT_FOUND.code, ERR_RECORD_NOT_FOUND.message, ERR_RECORD_NOT_FOUND.hint, 404)


def delete_conversation_service(db: Session, conversation_id: int) -> dict[str, Any]:
    """刪除對話與訊息，並保留檢驗紀錄與工具執行紀錄（SPEC 4.8）。"""
    t0 = time.perf_counter()
    conv = db.get(Conversation, conversation_id)
    if conv is None:
        raise AppError(
            ERR_RECORD_NOT_FOUND.code,
            ERR_RECORD_NOT_FOUND.message,
            ERR_RECORD_NOT_FOUND.hint,
            ERR_RECORD_NOT_FOUND.status_code,
        )
    msg_ids = list(
        db.execute(
            select(Message.message_id)
            .where(Message.conversation_id == conversation_id)
            .order_by(Message.message_id.asc())
        )
        .scalars()
        .all()
    )
    insp_ids: list[int] = []
    call_ids: list[int] = []
    if msg_ids:
        insp_ids = [
            int(x)
            for x in db.execute(select(Inspection.inspection_id).where(Inspection.message_id.in_(msg_ids))).scalars().all()
        ]
        call_ids = [
            int(x)
            for x in db.execute(select(ToolCall.call_id).where(ToolCall.message_id.in_(msg_ids))).scalars().all()
        ]
    pending_logs: list[tuple[str, object, str]] = [
        *[("inspection", iid, "update") for iid in insp_ids],
        *[("tool_call", tc_id, "update") for tc_id in call_ids],
        *[("message", int(mid), "delete") for mid in msg_ids],
        ("conversation", int(conversation_id), "delete"),
    ]

    db.delete(conv)
    commit_and_log(db, pending_logs)
    log_event(
        "service.chat.delete_conversation",
        {"conversation_id": conversation_id},
        {"deleted_messages": len(msg_ids)},
        (time.perf_counter() - t0) * 1000,
    )
    return {"deleted": True, "conversation_id": int(conversation_id)}


def create_user_message_service(
    db: Session, conversation_id: int, *, content: str, image_id: int | None
) -> dict[str, Any]:
    """驗證並寫入使用者提問訊息（可附照片編號）。"""
    conv = db.get(Conversation, conversation_id)
    if conv is None:
        raise AppError(ERR_RECORD_NOT_FOUND.code, ERR_RECORD_NOT_FOUND.message, ERR_RECORD_NOT_FOUND.hint, 404)
    text_body = (content or "").strip()
    if not text_body:
        raise AppError(
            ERR_EMPTY_MESSAGE.code,
            ERR_EMPTY_MESSAGE.message,
            ERR_EMPTY_MESSAGE.hint,
            ERR_EMPTY_MESSAGE.status_code,
        )

    img_url: str | None = None
    if image_id is not None:
        img = db.get(UploadedImage, int(image_id))
        if img is None:
            raise AppError(ERR_RECORD_NOT_FOUND.code, ERR_RECORD_NOT_FOUND.message, ERR_RECORD_NOT_FOUND.hint, 404)
        img_url = f"/api/files/{img.file_path}"

    msg = Message(
        conversation_id=conversation_id,
        model_id=None,
        image_id=int(image_id) if image_id is not None else None,
        role="user",
        content=text_body,
    )
    db.add(msg)
    db.flush()
    mid = int(msg.message_id)
    commit_and_log(db, [("message", mid, "insert")])
    log_event(
        "chat.user_message",
        {"conversation_id": int(conversation_id), "message_id": mid, "image_id": image_id},
        {"content": text_body},
        0,
        keep_full=True,
    )
    return {
        "message_id": mid,
        "conversation_id": int(conversation_id),
        "role": "user",
        "content": text_body,
        "image_id": int(image_id) if image_id is not None else None,
        "image_url": img_url,
        "created_at": msg.created_at.isoformat(),
    }


def get_conversation_detail_service(db: Session, conversation_id: int) -> dict[str, Any]:
    """取得對話訊息、各訊息對應的工具步驟、最近一次檢驗結果與待處理核准。"""
    t0 = time.perf_counter()
    conv = db.get(Conversation, conversation_id)
    if conv is None:
        raise AppError(ERR_RECORD_NOT_FOUND.code, ERR_RECORD_NOT_FOUND.message, ERR_RECORD_NOT_FOUND.hint, 404)

    msgs = (
        db.execute(
            select(Message)
            .where(Message.conversation_id == conversation_id)
            .order_by(Message.message_id.asc())
        )
        .scalars()
        .all()
    )
    msg_ids = [int(m.message_id) for m in msgs]
    img_ids = sorted({int(m.image_id) for m in msgs if m.image_id is not None})
    img_urls: dict[int, str] = {}
    if img_ids:
        for img in db.execute(select(UploadedImage).where(UploadedImage.image_id.in_(img_ids))).scalars().all():
            img_urls[int(img.image_id)] = f"/api/files/{img.file_path}"

    steps_by_message: dict[str, list[dict[str, Any]]] = defaultdict(list)
    approvals: list[dict[str, Any]] = []
    insp_by_msg: dict[int, dict[str, Any]] = {}
    latest_insp: dict[str, Any] | None = None

    if msg_ids:
        tc_rows = db.execute(
            select(ToolCall, ToolSetting.display_name, ToolSetting.effect)
            .join(ToolSetting, ToolSetting.tool_name == ToolCall.tool_name)
            .where(ToolCall.message_id.in_(msg_ids))
            .order_by(ToolCall.call_id.asc())
        ).all()
        call_ids: list[int] = []
        for tc, dname, effect in tc_rows:
            call_ids.append(int(tc.call_id))
            if tc.message_id is not None:
                steps_by_message[str(int(tc.message_id))].append(serialize_tool_call_step(tc, dname, effect))

        if call_ids:
            app_rows = (
                db.execute(
                    select(Approval)
                    .where(Approval.call_id.in_(call_ids))
                    .order_by(Approval.approval_id.asc())
                )
                .scalars()
                .all()
            )
            approvals = [build_approval_preview(db, int(a.approval_id)) for a in app_rows]

        insps = (
            db.execute(
                select(Inspection)
                .where(Inspection.message_id.in_(msg_ids))
                .order_by(Inspection.inspection_id.asc())
            )
            .scalars()
            .all()
        )
        for insp in insps:
            detail = build_inspection_detail_payload(db, int(insp.inspection_id))
            if insp.message_id is not None:
                insp_by_msg[int(insp.message_id)] = detail
            latest_insp = detail

    last_user_insp_id: int | None = None
    serialized_msgs: list[dict[str, Any]] = []
    for m in msgs:
        mid = int(m.message_id)
        linked_insp = insp_by_msg.get(mid)
        if m.role == "user":
            last_user_insp_id = int(linked_insp["inspection_id"]) if linked_insp else None
        msg_insp_id = (
            last_user_insp_id
            if m.role == "assistant"
            else (int(linked_insp["inspection_id"]) if linked_insp else None)
        )
        serialized_msgs.append(
            {
                "message_id": mid,
                "role": str(m.role),
                "content": str(m.content),
                "image_id": int(m.image_id) if m.image_id is not None else None,
                "image_url": img_urls.get(int(m.image_id)) if m.image_id is not None else None,
                "inspection_id": msg_insp_id,
                "created_at": m.created_at.isoformat(),
            }
        )

    payload = {
        "conversation_id": int(conv.conversation_id),
        "started_at": conv.started_at.isoformat(),
        "messages": serialized_msgs,
        "steps_by_message": dict(steps_by_message),
        "latest_inspection": latest_insp,
        "inspections_by_id": {str(v["inspection_id"]): v for v in insp_by_msg.values()},
        "approvals": approvals,
    }
    log_event(
        "service.chat.get_conversation",
        {"conversation_id": conversation_id},
        {"messages": len(serialized_msgs), "approvals": len(approvals)},
        (time.perf_counter() - t0) * 1000,
    )
    return payload
