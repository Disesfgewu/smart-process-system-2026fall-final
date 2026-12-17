"""MCP 工具協調器：同一步驟連續失敗三次後阻斷下次呼叫，並記錄與等候核准。"""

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
    lock_approval_row,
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


from app.agent.mcp_runner_events import _emit, _format_err, _handle_failure, _precheck_tool


def execute_read_tool(
    session_factory: sessionmaker[Session],
    *,
    tool_name: str,
    arguments: dict[str, Any],
    fn: Callable[[Session], dict[str, Any]],
) -> dict[str, Any]:
    """同步執行唯讀型工具並自動記錄 tool_call（含失敗原因、修正提示與同步驟重試次數）。"""
    t0 = time.perf_counter()
    ctx = tool_context_var.get()
    step_key = build_step_key(tool_name, arguments)
    with session_factory() as db:
        display_name, attempt_no, msg_id = _precheck_tool(db, tool_name=tool_name, step_key=step_key, arguments=arguments, ctx=ctx)
        _emit(ctx.on_step_started if ctx else None, {"tool_name": tool_name, "display_name": display_name, "attempt_no": attempt_no})
        try:
            from app.services.eval_state import check_fixture_tool
            check_fixture_tool(tool_name)
            result = fn(db)
            elapsed_ms = max(0, int(round((time.perf_counter() - t0) * 1000)))
            if ctx is not None:
                ctx.consecutive_failures[step_key] = 0
            call_id = create_tool_call_record(
                db, tool_name=tool_name, attempt_no=attempt_no, arguments=arguments,
                status="ok", message_id=msg_id, duration_ms=elapsed_ms,
            )
            log_event(
                "tool.call",
                {"tool": tool_name, "step": step_key, "attempt": attempt_no, "args": sanitize_tool_arguments(arguments)},
                {"status": "ok", "call_id": call_id},
                elapsed_ms,
            )
            _emit(
                ctx.on_step_finished if ctx else None,
                {
                    "call_id": call_id,
                    "tool_name": tool_name,
                    "display_name": display_name,
                    "status": "ok",
                    "summary": summarize_tool_step(tool_name, result),
                    "args": sanitize_tool_arguments(arguments),
                    "result": sanitize_tool_arguments(result),
                    "duration_ms": elapsed_ms,
                },
            )
            return result
        except AppError as err:
            raise _handle_failure(
                db, tool_name=tool_name, step_key=step_key, display_name=display_name, attempt_no=attempt_no,
                arguments=arguments, ctx=ctx, t0=t0, code=err.code, reason=err.message, hint=err.hint,
            ) from err
        except Exception as exc:
            raise _handle_failure(
                db, tool_name=tool_name, step_key=step_key, display_name=display_name, attempt_no=attempt_no,
                arguments=arguments, ctx=ctx, t0=t0, code=ERR_INTERNAL.code, reason=ERR_INTERNAL.message, hint=ERR_INTERNAL.hint, exc=exc,
            ) from exc


async def execute_write_tool(
    session_factory: sessionmaker[Session],
    *,
    tool_name: str,
    action: str,
    arguments: dict[str, Any],
    candidate_id: int | None,
    validate_fn: Callable[[Session], Any],
    execute_fn: Callable[[Session], dict[str, Any]],
) -> dict[str, Any]:
    """執行寫入型工具：先驗條件 → 建立 pending approval + held tool_call → 等候核准 → 執行或拒絕。"""
    t0 = time.perf_counter()
    ctx = tool_context_var.get()
    step_key = build_step_key(tool_name, arguments)
    timeout_sec = ctx.approval_timeout_seconds if ctx else DEFAULT_APPROVAL_TIMEOUT_SECONDS

    with session_factory() as db:
        display_name, attempt_no, msg_id = _precheck_tool(db, tool_name=tool_name, step_key=step_key, arguments=arguments, ctx=ctx)
        _emit(ctx.on_step_started if ctx else None, {"tool_name": tool_name, "display_name": display_name, "attempt_no": attempt_no})
        try:
            check_tool_enabled(db, tool_name)
            validate_fn(db)
        except AppError as err:
            raise _handle_failure(
                db, tool_name=tool_name, step_key=step_key, display_name=display_name, attempt_no=attempt_no,
                arguments=arguments, ctx=ctx, t0=t0, code=err.code, reason=err.message, hint=err.hint,
            ) from err

        call_id = create_tool_call_record(
            db, tool_name=tool_name, attempt_no=attempt_no, arguments=arguments, status="held", message_id=msg_id,
        )
        approval_id = create_pending_approval_service(
            db, call_id=call_id, action=action, candidate_id=candidate_id, loop=asyncio.get_running_loop(),
        )

    _emit(
        ctx.on_approval_required if ctx else None,
        {"approval_id": approval_id, "call_id": call_id, "action": action, "candidate_id": candidate_id, "tool_name": tool_name, "display_name": display_name},
    )
    decision = await wait_for_approval(approval_id, timeout_seconds=timeout_sec)
    elapsed_ms = max(0, int(round((time.perf_counter() - t0) * 1000)))

    with session_factory() as db:
        current = lock_approval_row(db, approval_id)
        if current is not None and current.status != "pending":
            # 已在其他畫面（新類別核准頁）或逾時後的核准請求中決議並寫入：不可重複執行或覆寫結果
            decision = current.status == "approved"
            db.rollback()
            _emit(ctx.on_approval_resolved if ctx else None, {"approval_id": approval_id, "approved": decision})
            log_event("tool.approval_decided_elsewhere", {"tool": tool_name, "approval_id": approval_id}, {"status": current.status}, elapsed_ms)
            if decision:
                _emit(ctx.on_step_finished if ctx else None, {"call_id": call_id, "tool_name": tool_name, "display_name": display_name, "status": "ok", "args": sanitize_tool_arguments(arguments), "duration_ms": elapsed_ms})
                return {"approval_id": approval_id, "call_id": call_id, "status": "approved", "decided_outside_chat": True}
            err_spec = ERR_APPROVAL_DENIED
            _emit(ctx.on_step_finished if ctx else None, {"call_id": call_id, "tool_name": tool_name, "display_name": display_name, "status": "denied", "args": sanitize_tool_arguments(arguments), "error_code": err_spec.code, "summary": err_spec.message, "duration_ms": elapsed_ms})
            raise ToolError(_format_err(err_spec.code, err_spec.message, err_spec.hint))
        if decision is True:
            try:
                payload = execute_fn(db)
            except AppError as err:
                db.rollback()
                finalize_approval_service(db, approval_id=approval_id, call_id=call_id, approval_status="approved", call_status="error", duration_ms=elapsed_ms, error_reason=err.message, fix_hint=err.hint)
                _emit(ctx.on_step_finished if ctx else None, {"tool_name": tool_name, "status": "error", "args": sanitize_tool_arguments(arguments), "error_code": err.code, "summary": err.message})
                log_event("tool.call", {"tool": tool_name, "step": step_key, "approval_id": approval_id}, {"status": "error", "code": err.code, "reason": err.message, "hint": err.hint}, elapsed_ms, level="WARNING")
                raise ToolError(_format_err(err.code, err.message, err.hint)) from err
            except Exception as exc:
                db.rollback()
                finalize_approval_service(db, approval_id=approval_id, call_id=call_id, approval_status="approved", call_status="error", duration_ms=elapsed_ms, error_reason=ERR_INTERNAL.message, fix_hint=ERR_INTERNAL.hint)
                _emit(ctx.on_step_finished if ctx else None, {"tool_name": tool_name, "status": "error", "args": sanitize_tool_arguments(arguments), "error_code": ERR_INTERNAL.code, "summary": ERR_INTERNAL.message})
                log_error(f"tool.{tool_name}", {"args": sanitize_tool_arguments(arguments), "hint": ERR_INTERNAL.hint}, exc, elapsed_ms)
                raise ToolError(_format_err(ERR_INTERNAL.code, ERR_INTERNAL.message, ERR_INTERNAL.hint)) from exc

            finalize_approval_service(db, approval_id=approval_id, call_id=call_id, approval_status="approved", call_status="ok", duration_ms=elapsed_ms)
            if ctx is not None:
                ctx.consecutive_failures[step_key] = 0
            _emit(ctx.on_approval_resolved if ctx else None, {"approval_id": approval_id, "approved": True})
            _emit(
                ctx.on_step_finished if ctx else None,
                {
                    "call_id": call_id,
                    "tool_name": tool_name,
                    "display_name": display_name,
                    "status": "ok",
                    "summary": summarize_tool_step(tool_name, payload),
                    "args": sanitize_tool_arguments(arguments),
                    "result": sanitize_tool_arguments(payload),
                    "duration_ms": elapsed_ms,
                },
            )
            log_event("tool.call", {"tool": tool_name, "step": step_key, "approval_id": approval_id}, {"status": "ok", "call_id": call_id}, elapsed_ms)
            return {**payload, "approval_id": approval_id, "call_id": call_id}

        err_spec = ERR_APPROVAL_DENIED if decision is False else ERR_APPROVAL_TIMEOUT
        if ctx is not None:
            ctx.consecutive_failures[step_key] = attempt_no
        finalize_approval_service(db, approval_id=approval_id, call_id=call_id, approval_status="rejected", call_status="denied", duration_ms=elapsed_ms, error_reason=err_spec.message, fix_hint=err_spec.hint)
        _emit(ctx.on_approval_resolved if ctx else None, {"approval_id": approval_id, "approved": False})
        _emit(ctx.on_step_finished if ctx else None, {"call_id": call_id, "tool_name": tool_name, "display_name": display_name, "status": "denied", "args": sanitize_tool_arguments(arguments), "error_code": err_spec.code, "summary": err_spec.message, "error_reason": err_spec.message, "fix_hint": err_spec.hint, "duration_ms": elapsed_ms})
        log_event("tool.approval_denied", {"tool": tool_name, "step": step_key, "approval_id": approval_id, "timed_out": decision is None}, {"status": "denied", "reason": err_spec.message, "hint": err_spec.hint}, elapsed_ms, level="WARNING")
        raise ToolError(_format_err(err_spec.code, err_spec.message, err_spec.hint))
