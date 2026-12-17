"""寫入型工具人工核准建立、非同步等待、決議與逾時處理服務（SPEC 第 6.2 節）。"""

from __future__ import annotations

import asyncio
import threading
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.applog import log_error, log_event
from app.db.models import Approval, ToolCall
from app.errors import (
    ERR_APPROVAL_ALREADY_DECIDED,
    ERR_APPROVAL_DENIED,
    ERR_INTERNAL,
    ERR_RECORD_NOT_FOUND,
    AppError,
)
from app.services.inspection_classify import commit_and_log

DEFAULT_APPROVAL_TIMEOUT_SECONDS = 600.0

_waiters_lock = threading.Lock()
_waiters: dict[int, tuple[asyncio.AbstractEventLoop | None, asyncio.Event | None, threading.Event, dict[str, bool]]] = {}


def register_waiter(
    approval_id: int,
    loop: asyncio.AbstractEventLoop | None = None,
) -> None:
    """為待核准動作建立非同步／執行緒同步事件，避免長期佔用執行緒池。"""
    target_loop = loop
    if target_loop is None:
        try:
            target_loop = asyncio.get_running_loop()
        except RuntimeError:
            target_loop = None
    async_ev = asyncio.Event() if target_loop is not None else None
    with _waiters_lock:
        if approval_id not in _waiters:
            _waiters[approval_id] = (target_loop, async_ev, threading.Event(), {})


def lock_approval_row(db: Session, approval_id: int) -> Approval | None:
    """以 SELECT ... FOR UPDATE 讀取 approval 最新狀態，序列化核准、拒絕與逾時的寫入。"""
    stmt = select(Approval).where(Approval.approval_id == approval_id).with_for_update()
    return db.execute(stmt.execution_options(populate_existing=True)).scalar_one_or_none()


def notify_external_decision(approval_ids: list[int], *, approved: bool) -> None:
    """其他畫面（例如新類別核准頁）已決議並提交後，喚醒對話中等待同一筆核准的工具。"""
    with _waiters_lock:
        for approval_id in approval_ids:
            waiter = _waiters.get(approval_id)
            if waiter is None:
                continue
            target_loop, async_ev, thread_ev, holder = waiter
            holder["approved"] = bool(approved)
            thread_ev.set()
            if target_loop is not None and async_ev is not None and not target_loop.is_closed():
                target_loop.call_soon_threadsafe(async_ev.set)


def create_pending_approval_service(
    db: Session,
    *,
    call_id: int,
    action: str,
    candidate_id: int | None = None,
    loop: asyncio.AbstractEventLoop | None = None,
) -> int:
    """建立 status='pending' 之 approval 紀錄並註冊等待者。"""
    row = Approval(
        call_id=call_id,
        candidate_id=candidate_id,
        action=action,
        status="pending",
    )
    db.add(row)
    db.flush()
    approval_id = int(row.approval_id)
    register_waiter(approval_id, loop=loop)
    commit_and_log(db, [("approval", approval_id, "insert")])
    log_event(
        "approval.created",
        {"approval_id": approval_id, "call_id": call_id, "action": action, "candidate_id": candidate_id},
        {"status": "pending"},
        0,
    )
    return approval_id


def decide_approval_service(db: Session, approval_id: int, *, approved: bool) -> dict[str, Any]:
    """記錄使用者核准或拒絕決定並即時喚醒等待中的非同步工作。"""
    row = lock_approval_row(db, approval_id)
    if row is None:
        raise AppError(ERR_RECORD_NOT_FOUND.code, ERR_RECORD_NOT_FOUND.message, ERR_RECORD_NOT_FOUND.hint, 404)
    if row.status != "pending":
        raise AppError(
            ERR_APPROVAL_ALREADY_DECIDED.code,
            ERR_APPROVAL_ALREADY_DECIDED.message,
            ERR_APPROVAL_ALREADY_DECIDED.hint,
            ERR_APPROVAL_ALREADY_DECIDED.status_code,
        )

    with _waiters_lock:
        has_waiter = approval_id in _waiters
    if has_waiter:
        # 先結束交易釋放列鎖再喚醒：被喚醒的工具會在事件迴圈執行緒上重新鎖定同一列，
        # 若此處仍持有鎖（要到請求結束才釋放），事件迴圈會被卡住而整個服務停止回應。
        db.rollback()

    with _waiters_lock:
        waiter = _waiters.get(approval_id)
        if waiter is not None:
            target_loop, async_ev, thread_ev, holder = waiter
            if "approved" in holder:
                raise AppError(
                    ERR_APPROVAL_ALREADY_DECIDED.code,
                    ERR_APPROVAL_ALREADY_DECIDED.message,
                    ERR_APPROVAL_ALREADY_DECIDED.hint,
                    ERR_APPROVAL_ALREADY_DECIDED.status_code,
                )
            holder["approved"] = bool(approved)
            thread_ev.set()
            if target_loop is not None and async_ev is not None and not target_loop.is_closed():
                target_loop.call_soon_threadsafe(async_ev.set)
        elif has_waiter:
            has_waiter = False  # 等待者在釋放鎖後已逾時離開：改走下方離線流程，需重新鎖列
    if not has_waiter and not db.in_transaction():
        row = lock_approval_row(db, approval_id)
        if row is None or row.status != "pending":
            raise AppError(
                ERR_APPROVAL_ALREADY_DECIDED.code,
                ERR_APPROVAL_ALREADY_DECIDED.message,
                ERR_APPROVAL_ALREADY_DECIDED.hint,
                ERR_APPROVAL_ALREADY_DECIDED.status_code,
            )

    if not has_waiter:
        # 無即時等待者（例如跨程序或服務重啟後）：若是核准，必須實際執行寫入動作再更新狀態
        tc = db.get(ToolCall, int(row.call_id))
        if not approved:
            finalize_approval_service(
                db,
                approval_id=int(row.approval_id),
                call_id=int(row.call_id),
                approval_status="rejected",
                call_status="denied",
                duration_ms=0,
                error_reason=ERR_APPROVAL_DENIED.message,
                fix_hint=ERR_APPROVAL_DENIED.hint,
            )
        else:
            from app.services.candidate import approve_candidate_service
            from app.services.sample_ops import add_detection_sample_service

            args = (tc.arguments if tc and isinstance(tc.arguments, dict) else {})
            try:
                if row.action == "create_class":
                    cand_id = row.candidate_id if row.candidate_id is not None else args.get("candidate_id")
                    if cand_id is None:
                        raise AppError(ERR_RECORD_NOT_FOUND.code, ERR_RECORD_NOT_FOUND.message, ERR_RECORD_NOT_FOUND.hint, 404)
                    approve_candidate_service(db, int(cand_id))
                elif row.action == "add_sample":
                    det_id, cls_id = args.get("detection_id"), args.get("class_id")
                    if det_id is None or cls_id is None:
                        raise AppError(ERR_RECORD_NOT_FOUND.code, ERR_RECORD_NOT_FOUND.message, ERR_RECORD_NOT_FOUND.hint, 404)
                    add_detection_sample_service(db, int(det_id), int(cls_id))
                finalize_approval_service(
                    db,
                    approval_id=int(row.approval_id),
                    call_id=int(row.call_id),
                    approval_status="approved",
                    call_status="ok",
                    duration_ms=0,
                )
            except AppError as err:
                db.rollback()
                finalize_approval_service(
                    db,
                    approval_id=int(row.approval_id),
                    call_id=int(row.call_id),
                    approval_status="approved",
                    call_status="error",
                    duration_ms=0,
                    error_reason=err.message,
                    fix_hint=err.hint,
                )
                raise
            except Exception as exc:
                db.rollback()
                log_error("approval.offline_execute", {"approval_id": approval_id, "action": row.action}, exc, 0)
                finalize_approval_service(
                    db,
                    approval_id=int(row.approval_id),
                    call_id=int(row.call_id),
                    approval_status="approved",
                    call_status="error",
                    duration_ms=0,
                    error_reason=ERR_INTERNAL.message,
                    fix_hint=ERR_INTERNAL.hint,
                )
                raise

    log_event(
        "approval.decision_received",
        {"approval_id": approval_id, "approved": approved},
        {"has_waiter": has_waiter},
        0,
    )
    return {"approval_id": int(approval_id), "approved": bool(approved), "has_waiter": has_waiter}


async def wait_for_approval(
    approval_id: int,
    timeout_seconds: float = DEFAULT_APPROVAL_TIMEOUT_SECONDS,
) -> bool | None:
    """非同步等待核准決定（可即時取消）；回傳 True=核准、False=拒絕、None=逾時。"""
    from app.services.tool_audit import tool_context_var

    ctx = tool_context_var.get()
    if ctx is not None and ctx.auto_reject_write:
        with _waiters_lock:
            _waiters.pop(approval_id, None)
        return False

    running_loop = asyncio.get_running_loop()
    with _waiters_lock:
        waiter = _waiters.get(approval_id)
        if waiter is None:
            async_ev = asyncio.Event()
            thread_ev = threading.Event()
            holder: dict[str, bool] = {}
            _waiters[approval_id] = (running_loop, async_ev, thread_ev, holder)
        else:
            target_loop, async_ev, thread_ev, holder = waiter
            if target_loop is not running_loop or async_ev is None:
                async_ev = asyncio.Event()
                if thread_ev.is_set():
                    async_ev.set()
                _waiters[approval_id] = (running_loop, async_ev, thread_ev, holder)

    try:
        try:
            await asyncio.wait_for(async_ev.wait(), timeout=max(0.01, float(timeout_seconds)))
            return bool(holder.get("approved", False))
        except asyncio.TimeoutError:
            return None
    finally:
        with _waiters_lock:
            _waiters.pop(approval_id, None)


def finalize_approval_service(
    db: Session,
    *,
    approval_id: int,
    call_id: int,
    approval_status: str,
    call_status: str,
    duration_ms: int,
    error_reason: str | None = None,
    fix_hint: str | None = None,
) -> None:
    """更新 approval 與 tool_call 最終狀態並於 commit 後記錄日誌。"""
    row = db.get(Approval, approval_id)
    tc = db.get(ToolCall, call_id)
    pending_logs: list[tuple[str, object, str]] = []
    if row is not None:
        row.status = approval_status
        row.decided_at = datetime.now(timezone.utc)
        pending_logs.append(("approval", int(row.approval_id), "update"))
    if tc is not None:
        tc.status = call_status
        tc.duration_ms = int(duration_ms)
        tc.error_reason = error_reason
        tc.fix_hint = fix_hint
        pending_logs.append(("tool_call", int(tc.call_id), "update"))
    if pending_logs:
        commit_and_log(db, pending_logs)
