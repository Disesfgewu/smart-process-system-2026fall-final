"""Task-local fault injection; ContextVar tokens are always restored by fixtures."""
from contextvars import ContextVar
from typing import Any

fixture_state: ContextVar[dict[str, Any]] = ContextVar("eval_fixture_state", default={})


def check_fixture_tool(tool_name: str) -> None:
    from app.errors import AppError, ERR_TOOL_DISABLED, ERR_IMAGE_RECOMPUTE_IN_PROGRESS
    state = fixture_state.get()
    if tool_name in state.get("disabled", []):
        err = ERR_TOOL_DISABLED
    elif state.get("recompute") and tool_name == "classify_parts":
        err = ERR_IMAGE_RECOMPUTE_IN_PROGRESS
        raise AppError("recompute_in_progress", err.message, err.hint, err.status_code)
    elif state.get("locate_failures") and tool_name == "locate_parts":
        raise AppError("eval_locate_failure", "定位服務暫時失敗", "請重試，最多三次後停止", 503)
    else:
        return
    raise AppError(err.code, err.message, err.hint, err.status_code)
