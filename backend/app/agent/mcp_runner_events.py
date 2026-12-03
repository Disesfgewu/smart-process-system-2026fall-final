"""MCP 工具執行協調器：停用檢查、同步驟重試上限、自動紀錄 tool_call 與寫入核准等待。"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Callable
from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from disesfgewuAgent import ToolError

from app.applog import log_error, log_event
from app.errors import (
    ERR_APPROVAL_DENIED,
    ERR_APPROVAL_TIMEOUT,
    ERR_INTERNAL,
    ERR_MAX_RETRIES_EXCEEDED,
    ERR_TOOL_DISABLED,
    AppError,
)
from app.services.approval import (
    DEFAULT_APPROVAL_TIMEOUT_SECONDS,
    create_pending_approval_service,
    finalize_approval_service,
    wait_for_approval,
)
from app.services.tool_audit import (
    MAX_STEP_RETRIES,
    ToolExecutionContext,
    build_step_key,
    check_tool_enabled,
    create_tool_call_record,
    get_tool_setting,
    sanitize_tool_arguments,
    summarize_tool_step,
    tool_context_var,
)


def _format_err(code: str, error_reason: str, fix_hint: str) -> str:
    return json.dumps(
        {"ok": False, "code": code, "error_reason": error_reason, "fix_hint": fix_hint},
        ensure_ascii=False,
    )


def _emit(cb: Callable[[dict[str, Any]], None] | None, payload: dict[str, Any]) -> None:
    if cb is not None:
        try:
            cb(payload)
        except Exception:
            pass


def _handle_failure(
    db: Session,
    *,
    tool_name: str,
    step_key: str,
    display_name: str,
    attempt_no: int,
    arguments: dict[str, Any],
    ctx: ToolExecutionContext | None,
    t0: float,
    code: str,
    reason: str,
    hint: str,
    exc: BaseException | None = None,
) -> ToolError:
    # Preserve this attempt's error; _precheck_tool blocks the next call after three failures.
    db.rollback()
    elapsed_ms = max(0, int(round((time.perf_counter() - t0) * 1000)))
    if ctx is not None:
        ctx.consecutive_failures[step_key] = attempt_no
    msg_id = ctx.message_id if ctx else None
    call_id = create_tool_call_record(
        db,
        tool_name=tool_name,
        attempt_no=attempt_no,
        arguments=arguments,
        status="error",
        message_id=msg_id,
        error_reason=reason,
        fix_hint=hint,
        duration_ms=elapsed_ms,
    )
    if exc is not None:
        log_error(f"tool.{tool_name}", {"args": sanitize_tool_arguments(arguments), "reason": reason, "hint": hint}, exc, elapsed_ms)
    else:
        log_event(
            "tool.call",
            {"tool": tool_name, "step": step_key, "attempt": attempt_no, "args": sanitize_tool_arguments(arguments)},
            {"status": "error", "code": code, "reason": reason, "hint": hint},
            elapsed_ms,
            level="WARNING",
        )
    _emit(
        ctx.on_step_finished if ctx else None,
        {
            "call_id": call_id,
            "tool_name": tool_name,
            "display_name": display_name,
            "status": "error",
            "args": sanitize_tool_arguments(arguments),
            "error_code": code,
            "summary": reason,
            "error_reason": reason,
            "fix_hint": hint,
            "duration_ms": elapsed_ms,
        },
    )
    return ToolError(_format_err(code, reason, hint))


def _precheck_tool(
    db: Session,
    *,
    tool_name: str,
    step_key: str,
    arguments: dict[str, Any],
    ctx: ToolExecutionContext | None,
) -> tuple[str, int, int | None]:
    prev_failures = ctx.consecutive_failures.get(step_key, 0) if ctx else 0
    attempt_no = prev_failures + 1
    msg_id = ctx.message_id if ctx else None
    setting = get_tool_setting(db, tool_name)
    display_name = str(setting.display_name) if setting is not None else tool_name

    from app.services.eval_state import fixture_state
    if setting is None or not bool(setting.enabled) or tool_name in fixture_state.get().get("disabled", []):
        create_tool_call_record(
            db, tool_name=tool_name, attempt_no=attempt_no, arguments=arguments, status="error",
            message_id=msg_id, error_reason=ERR_TOOL_DISABLED.message, fix_hint=ERR_TOOL_DISABLED.hint, duration_ms=0,
        )
        log_event(
            "tool.disabled",
            {"tool": tool_name, "step": step_key, "attempt": attempt_no},
            {"status": "error", "code": ERR_TOOL_DISABLED.code, "reason": ERR_TOOL_DISABLED.message, "hint": ERR_TOOL_DISABLED.hint},
            0,
            level="WARNING",
        )
        _emit(ctx.on_step_finished if ctx else None, {"tool_name": tool_name, "status": "error",
              "args": sanitize_tool_arguments(arguments), "error_code": ERR_TOOL_DISABLED.code,
              "summary": ERR_TOOL_DISABLED.message})
        raise ToolError(_format_err(ERR_TOOL_DISABLED.code, ERR_TOOL_DISABLED.message, ERR_TOOL_DISABLED.hint))

    if prev_failures >= MAX_STEP_RETRIES:
        create_tool_call_record(
            db, tool_name=tool_name, attempt_no=attempt_no, arguments=arguments, status="error",
            message_id=msg_id, error_reason=ERR_MAX_RETRIES_EXCEEDED.message, fix_hint=ERR_MAX_RETRIES_EXCEEDED.hint, duration_ms=0,
        )
        log_event(
            "tool.retry_limit",
            {"tool": tool_name, "step": step_key, "attempt": attempt_no},
            {"status": "error", "code": ERR_MAX_RETRIES_EXCEEDED.code, "reason": ERR_MAX_RETRIES_EXCEEDED.message, "hint": ERR_MAX_RETRIES_EXCEEDED.hint},
            0,
            level="WARNING",
        )
        _emit(ctx.on_step_finished if ctx else None, {"tool_name": tool_name, "status": "error",
              "args": sanitize_tool_arguments(arguments), "error_code": ERR_MAX_RETRIES_EXCEEDED.code,
              "summary": ERR_MAX_RETRIES_EXCEEDED.message})
        raise ToolError(_format_err(ERR_MAX_RETRIES_EXCEEDED.code, ERR_MAX_RETRIES_EXCEEDED.message, ERR_MAX_RETRIES_EXCEEDED.hint))

    return display_name, attempt_no, msg_id


