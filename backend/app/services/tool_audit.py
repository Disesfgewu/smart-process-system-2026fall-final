"""工具啟用檢查、執行紀錄（tool_call）寫入與查詢、重試次數追蹤服務（SPEC 第 6.1–6.3 節）。"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.applog import _SENSITIVE_KEY_TOKENS, _redact_text, log_event
from app.db.models import ToolCall, ToolSetting
from app.errors import ERR_RECORD_NOT_FOUND, ERR_TOOL_DISABLED, AppError
from app.services.inspection_classify import commit_and_log
from app.services.reports_helpers import resolve_period_bounds

MAX_STEP_RETRIES = 3


@dataclass
class ToolExecutionContext:
    """單次對話執行期間共用之工具呼叫追蹤與事件回呼上下文。"""

    message_id: int | None = None
    approval_timeout_seconds: float = 600.0
    auto_reject_write: bool = False
    consecutive_failures: dict[str, int] = field(default_factory=dict)
    created_inspection_ids: list[int] = field(default_factory=list)
    created_candidate_ids: list[int] = field(default_factory=list)
    created_report_paths: list[str] = field(default_factory=list)
    on_step_started: Callable[[dict[str, Any]], None] | None = None
    on_step_finished: Callable[[dict[str, Any]], None] | None = None
    on_approval_required: Callable[[dict[str, Any]], None] | None = None
    on_approval_resolved: Callable[[dict[str, Any]], None] | None = None


tool_context_var: ContextVar[ToolExecutionContext | None] = ContextVar("tool_context", default=None)


@contextmanager
def use_tool_context(ctx: ToolExecutionContext) -> Iterator[ToolExecutionContext]:
    """暫時設定目前執行緒／非同步任務之工具上下文。"""
    token = tool_context_var.set(ctx)
    try:
        yield ctx
    finally:
        tool_context_var.reset(token)


def sanitize_tool_arguments(value: Any, field_name: str = "") -> Any:
    """遞迴遮罩工具參數中的敏感欄位與密鑰樣式字串（SPEC 7.9）。"""
    lower_name = field_name.lower()
    is_config_bool = lower_name.endswith("_configured") and isinstance(value, bool)
    is_token_count = (lower_name == "tokens" or lower_name.endswith("_tokens")) and isinstance(value, (int, float)) and not isinstance(value, bool)
    if lower_name and not is_config_bool and not is_token_count and any(tok in lower_name for tok in _SENSITIVE_KEY_TOKENS):
        return "[REDACTED]"

    if isinstance(value, dict):
        return {str(k): sanitize_tool_arguments(v, str(k)) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [sanitize_tool_arguments(item) for item in value]
    if isinstance(value, str):
        return _redact_text(value)
    if isinstance(value, (bool, int, float)) or value is None:
        return value
    return _redact_text(str(value))


def build_step_key(tool_name: str, arguments: dict[str, Any] | None = None) -> str:
    """依工具名稱與主要目標參數產生『同一步驟』識別鍵，供 3 次重試上限判定。"""
    args = arguments or {}
    if tool_name == "locate_parts":
        key_parts: tuple[Any, ...] = (tool_name, args.get("image_id"), args.get("find_mode"), args.get("class_id"))
    elif tool_name == "classify_parts":
        key_parts = (tool_name, args.get("inspection_id"))
    elif tool_name == "find_similar":
        key_parts = (tool_name, args.get("detection_id"), args.get("sample_id"))
    elif tool_name == "get_expected_list":
        key_parts = (tool_name, str(args.get("code") or "").strip().lower())
    elif tool_name == "generate_report":
        key_parts = (tool_name, args.get("period"), args.get("start_date"), args.get("end_date"))
    elif tool_name == "query_tool_calls":
        key_parts = (tool_name, args.get("period"), args.get("status"), args.get("tool_name"))
    elif tool_name == "list_classes":
        key_parts = (tool_name, args.get("class_id"))
    elif tool_name == "propose_class":
        key_parts = (tool_name, args.get("candidate_id"))
    elif tool_name == "add_sample":
        key_parts = (tool_name, args.get("detection_id"), args.get("class_id"))
    else:
        key_parts = (tool_name,)
    return "|".join(str(p) for p in key_parts)


def get_enabled_tool_names(db: Session) -> set[str]:
    """取得目前已啟用之工具程式名稱集合。"""
    rows = db.execute(select(ToolSetting.tool_name).where(ToolSetting.enabled.is_(True))).scalars().all()
    from app.services.eval_state import fixture_state
    return {str(name) for name in rows} - set(fixture_state.get().get("disabled", []))


def get_tool_setting(db: Session, tool_name: str) -> ToolSetting | None:
    """依程式名稱查詢工具設定列。"""
    return db.get(ToolSetting, tool_name)


def check_tool_enabled(db: Session, tool_name: str) -> ToolSetting:
    """確認工具存在且為啟用狀態，否則拋出 ERR_TOOL_DISABLED。"""
    from app.services.eval_state import check_fixture_tool
    check_fixture_tool(tool_name)
    setting = db.get(ToolSetting, tool_name)
    if setting is None or not bool(setting.enabled):
        raise AppError(
            ERR_TOOL_DISABLED.code,
            ERR_TOOL_DISABLED.message,
            ERR_TOOL_DISABLED.hint,
            ERR_TOOL_DISABLED.status_code,
        )
    return setting


def set_tool_enabled_service(db: Session, tool_name: str, *, enabled: bool) -> dict[str, Any]:
    """切換工具啟用／停用狀態並於 commit 後寫入資料庫異動與服務日誌。"""
    t0 = time.perf_counter()
    setting = db.get(ToolSetting, tool_name)
    if setting is None:
        raise AppError(
            ERR_RECORD_NOT_FOUND.code,
            ERR_RECORD_NOT_FOUND.message,
            ERR_RECORD_NOT_FOUND.hint,
            ERR_RECORD_NOT_FOUND.status_code,
        )
    setting.enabled = bool(enabled)
    commit_and_log(db, [("tool_setting", tool_name, "update")])
    payload = {
        "tool_name": str(setting.tool_name),
        "display_name": str(setting.display_name),
        "effect": str(setting.effect),
        "enabled": bool(setting.enabled),
    }
    log_event(
        "service.tool_audit.set_enabled",
        {"tool_name": tool_name, "enabled": bool(enabled)},
        {"status": "ok"},
        (time.perf_counter() - t0) * 1000,
    )
    return payload


def create_tool_call_record(
    db: Session,
    *,
    tool_name: str,
    attempt_no: int,
    arguments: dict[str, Any],
    status: str,
    message_id: int | None = None,
    error_reason: str | None = None,
    fix_hint: str | None = None,
    duration_ms: int | None = None,
) -> int:
    """寫入一筆 tool_call 紀錄並於 commit 後記錄日誌。"""
    row = ToolCall(
        message_id=message_id,
        tool_name=tool_name,
        attempt_no=max(1, int(attempt_no)),
        arguments=sanitize_tool_arguments(arguments or {}),
        status=status,
        error_reason=error_reason,
        fix_hint=fix_hint,
        duration_ms=duration_ms,
    )
    db.add(row)
    db.flush()
    call_id = int(row.call_id)
    commit_and_log(db, [("tool_call", call_id, "insert")])
    return call_id


def update_tool_call_record(
    db: Session,
    call_id: int,
    *,
    status: str,
    duration_ms: int,
    error_reason: str | None = None,
    fix_hint: str | None = None,
) -> None:
    """更新既有 tool_call 狀態、原因與耗時並於 commit 後記錄日誌。"""
    row = db.get(ToolCall, call_id)
    if row is None:
        return
    row.status = status
    row.duration_ms = int(duration_ms)
    row.error_reason = error_reason
    row.fix_hint = fix_hint
    commit_and_log(db, [("tool_call", int(row.call_id), "update")])


def query_tool_calls_service(
    db: Session,
    *,
    period: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    status: str | None = None,
    tool_name: str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> dict[str, Any]:
    """依期間、狀態或工具名稱分頁查詢 tool_call 執行紀錄。"""
    t0 = time.perf_counter()
    stmt = select(ToolCall, ToolSetting.display_name, ToolSetting.effect).join(
        ToolSetting, ToolSetting.tool_name == ToolCall.tool_name
    )
    count_stmt = select(func.count()).select_from(ToolCall)

    if period or start_date or end_date:
        start_dt, end_dt, _label = resolve_period_bounds(period or "today", start_date, end_date)
        stmt = stmt.where(ToolCall.created_at >= start_dt, ToolCall.created_at <= end_dt)
        count_stmt = count_stmt.where(ToolCall.created_at >= start_dt, ToolCall.created_at <= end_dt)
    if status:
        stmt = stmt.where(ToolCall.status == status)
        count_stmt = count_stmt.where(ToolCall.status == status)
    if tool_name:
        stmt = stmt.where(ToolCall.tool_name == tool_name)
        count_stmt = count_stmt.where(ToolCall.tool_name == tool_name)

    total = int(db.execute(count_stmt).scalar_one())
    offset = max(0, (page - 1) * page_size)
    rows = db.execute(
        stmt.order_by(ToolCall.created_at.desc(), ToolCall.call_id.desc()).offset(offset).limit(page_size)
    ).all()

    items = [
        {
            "call_id": int(tc.call_id),
            "message_id": int(tc.message_id) if tc.message_id is not None else None,
            "tool_name": str(tc.tool_name),
            "display_name": str(display_name),
            "effect": str(effect),
            "attempt_no": int(tc.attempt_no),
            "arguments": tc.arguments,
            "status": str(tc.status),
            "error_reason": tc.error_reason,
            "fix_hint": tc.fix_hint,
            "duration_ms": tc.duration_ms,
            "created_at": tc.created_at.isoformat(),
        }
        for tc, display_name, effect in rows
    ]
    payload = {"page": page, "page_size": page_size, "total": total, "items": items}
    log_event(
        "service.tool_audit.query",
        {"period": period, "status": status, "tool_name": tool_name, "page": page},
        {"total": total, "returned": len(items)},
        (time.perf_counter() - t0) * 1000,
    )
    return payload


def summarize_tool_step(tool_name: str, result: dict[str, Any] | None) -> str:
    """將工具執行成功結果轉成給使用者看的繁體中文白話步驟說明。"""
    data = result or {}
    if tool_name == "locate_parts":
        return f"在照片中找到 {int(data.get('count', 0))} 個零件"
    if tool_name == "classify_parts":
        dets = data.get("detections") or []
        known_cnt = sum(1 for d in dets if isinstance(d, dict) and d.get("decision") == "known")
        unseen_cnt = sum(1 for d in dets if isinstance(d, dict) and d.get("decision") == "unseen")
        return f"已辨識 {len(dets)} 個零件（已知 {known_cnt}、沒看過 {unseen_cnt}）"
    if tool_name == "find_similar":
        return f"找到 {int(data.get('count', 0))} 張最相近的樣本照片"
    if tool_name == "get_expected_list" and "orders" in data:
        if data.get("class_id") is not None:
            return f"含類別 {data['class_id']} 的工單共 {int(data.get('order_count', 0))} 張"
        return f"列出工單共 {int(data.get('order_count', 0))} 張"
    if tool_name == "get_expected_list":
        return f"工單 {data.get('code', '')} 共需 {len(data.get('items') or [])} 種零件"
    if tool_name == "generate_report":
        return f"已完成期間檢驗摘要與報表產生（共 {int(data.get('total_inspections', 0))} 次檢驗）"
    if tool_name == "query_tool_calls":
        return f"已查詢執行紀錄，符合條件共 {int(data.get('total', 0))} 筆"
    if tool_name == "list_classes":
        if isinstance(data.get("class"), dict):
            return f"已查詢類別 {data['class'].get('class_id', '')} 的樣本數與容易混淆的類別"
        return f"已列出目前 {int(data.get('class_count', 0))} 個類別"
    if tool_name == "propose_class":
        return f"已核准建立「類別 {data.get('class_id', '')}」"
    if tool_name == "add_sample":
        return f"已將照片加入類別 {data.get('class_id', '')}（目前共 {int(data.get('sample_count', 0))} 張）"
    return "已完成"
