"""全專案共用的日誌設定、資料摘要遮罩與函式呼叫裝飾器（依 SPEC 3.3）。"""

from __future__ import annotations

import asyncio
import functools
import logging
import re
import sys
import time
import traceback
from contextvars import ContextVar
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any, Callable

from app.config import get_settings

request_id_var: ContextVar[str] = ContextVar("request_id", default="-")

_SENSITIVE_KEY_TOKENS = (
    "key",
    "secret",
    "token",
    "password",
    "passwd",
    "authorization",
    "credential",
    "api_key",
    "key_encrypted",
)
_KEY_PATTERN = re.compile(
    r"(sk-[A-Za-z0-9_\-]{8,}|nvapi-[A-Za-z0-9_\-]{8,}|AIza[A-Za-z0-9_\-]{8,}|Bearer\s+[A-Za-z0-9._\-]{8,})"
)

_LOGGER_NAME = "part_inspector"
_CONFIGURED = False


class _MillisecondFormatter(logging.Formatter):
    def formatTime(self, record: logging.LogRecord, datefmt: str | None = None) -> str:
        ct = time.localtime(record.created)
        s = time.strftime("%Y-%m-%d %H:%M:%S", ct)
        return f"{s}.{int(record.msecs):03d}"

    def format(self, record: logging.LogRecord) -> str:
        ts = self.formatTime(record)
        rid = getattr(record, "request_id", None) or request_id_var.get() or "-"
        msg = record.getMessage()
        line = f"{ts} | {record.levelname} | {rid} | {msg}"
        if record.exc_info:
            tb = "".join(traceback.format_exception(*record.exc_info)).rstrip()
            if tb:
                line = f"{line}\n{tb}"
        return line


def _redact_text(text: str) -> str:
    redacted = _KEY_PATTERN.sub("[REDACTED]", text)
    try:
        secrets = get_settings().secret_values()
        for sec in secrets:
            if sec in redacted:
                redacted = redacted.replace(sec, "[REDACTED]")
    except Exception:
        pass
    return redacted


def _truncate_str(text: str, max_len: int = 300, keep_full: bool = False) -> str:
    cleaned = _redact_text(text).replace("\r", " ").replace("\n", "\\n")
    if keep_full or len(cleaned) <= max_len:
        return repr(cleaned)
    return repr(f"{cleaned[:max_len]}...(len={len(cleaned)})")


def _is_non_secret_field(lower_name: str, val: Any) -> bool:
    if (lower_name.endswith("_configured") or lower_name == "has_key") and isinstance(val, bool):
        return True
    if (lower_name == "tokens" or lower_name.endswith("_tokens")) and isinstance(val, (int, float)) and not isinstance(val, bool):
        return True
    return False


def summarize_value(val: Any, *, field_name: str = "", keep_full: bool = False, depth: int = 0) -> str:
    """將任意值轉換為安全的單行摘要（遮罩密鑰，張量/陣列只記形狀與型別）。"""
    lower_name = field_name.lower()
    if lower_name and not _is_non_secret_field(lower_name, val) and any(tok in lower_name for tok in _SENSITIVE_KEY_TOKENS):
        return "'[REDACTED]'"

    if val is None or isinstance(val, (bool, int, float)):
        return repr(val)

    if isinstance(val, (bytes, bytearray, memoryview)):
        return f"<bytes len={len(val)}>"

    if isinstance(val, str):
        return _truncate_str(val, keep_full=keep_full)

    if isinstance(val, Path):
        return repr(str(val))

    # numpy ndarray / torch Tensor / PIL Image（以鴨子型別判斷，避免強制匯入重套件）
    type_name = type(val).__name__
    module_name = getattr(type(val), "__module__", "")
    if "torch" in module_name and hasattr(val, "shape") and hasattr(val, "dtype"):
        return f"<Tensor shape={tuple(val.shape)} dtype={val.dtype} device={getattr(val, 'device', '?')}>"
    if "numpy" in module_name and hasattr(val, "shape") and hasattr(val, "dtype"):
        return f"<ndarray shape={val.shape} dtype={val.dtype}>"
    if "PIL" in module_name and hasattr(val, "size") and hasattr(val, "mode"):
        return f"<Image size={val.size} mode={val.mode}>"

    if depth >= 2:
        if isinstance(val, dict):
            return f"<dict len={len(val)}>"
        if isinstance(val, (list, tuple, set)):
            return f"<{type_name} len={len(val)}>"
        return f"<{type_name}>"

    if isinstance(val, dict):
        items = list(val.items())
        preview = ", ".join(
            f"{k}={summarize_value(v, field_name=str(k), keep_full=keep_full, depth=depth + 1)}"
            for k, v in items[:20]
        )
        if len(items) > 20:
            preview += f", ... (+{len(items) - 20} keys)"
        return "{" + preview + "}"

    if isinstance(val, (list, tuple)):
        if len(val) > 8:
            head = ", ".join(
                summarize_value(v, keep_full=keep_full, depth=depth + 1) for v in val[:4]
            )
            return f"[{head}, ... (total={len(val)})]"
        inner = ", ".join(
            summarize_value(v, keep_full=keep_full, depth=depth + 1) for v in val
        )
        return f"[{inner}]" if isinstance(val, list) else f"({inner})"

    # SQLAlchemy Session / FastAPI Request 等大型物件
    if "sqlalchemy" in module_name or "starlette" in module_name or "fastapi" in module_name:
        return f"<{type_name}>"

    return _truncate_str(str(val), keep_full=keep_full)


def setup_logging() -> logging.Logger:
    """初始化 logs/app.log（5MB x 3 輪替）與 stdout 同步輸出。"""
    global _CONFIGURED
    logger = logging.getLogger(_LOGGER_NAME)
    if _CONFIGURED:
        return logger

    settings = get_settings()
    log_dir = settings.log_path
    log_dir.mkdir(parents=True, exist_ok=True)
    log_file = log_dir / "app.log"

    logger.setLevel(logging.INFO)
    logger.propagate = False

    formatter = _MillisecondFormatter()

    file_handler = RotatingFileHandler(
        log_file,
        maxBytes=5 * 1024 * 1024,
        backupCount=3,
        encoding="utf-8",
    )
    file_handler.setFormatter(formatter)
    file_handler.setLevel(logging.INFO)

    stream_handler = logging.StreamHandler(sys.stdout)
    stream_handler.setFormatter(formatter)
    stream_handler.setLevel(logging.INFO)

    logger.handlers.clear()
    logger.addHandler(file_handler)
    logger.addHandler(stream_handler)

    _CONFIGURED = True
    return logger


def get_logger() -> logging.Logger:
    return setup_logging()


def log_event(
    stage: str,
    input_data: Any = None,
    output_data: Any = None,
    elapsed_ms: float | int | None = None,
    *,
    level: str = "INFO",
    keep_full: bool = False,
) -> None:
    logger = get_logger()
    in_str = summarize_value(input_data, keep_full=keep_full) if input_data is not None else "()"
    out_str = summarize_value(output_data, keep_full=keep_full) if output_data is not None else "None"
    ms_str = f"{elapsed_ms:.1f}ms" if isinstance(elapsed_ms, float) else (f"{elapsed_ms}ms" if elapsed_ms is not None else "0ms")
    msg = f"[{stage}]: input={in_str}, output={out_str}, elapsed={ms_str}"
    log_level = getattr(logging, level.upper(), logging.INFO)
    logger.log(log_level, msg, extra={"request_id": request_id_var.get() or "-"})


def log_error(
    stage: str,
    input_data: Any,
    exc: BaseException,
    elapsed_ms: float | int | None = None,
) -> None:
    logger = get_logger()
    in_str = summarize_value(input_data) if input_data is not None else "()"
    err_msg = _redact_text(str(exc))
    ms_str = f"{elapsed_ms:.1f}ms" if isinstance(elapsed_ms, float) else (f"{elapsed_ms}ms" if elapsed_ms is not None else "0ms")
    msg = f"[{stage}]: input={in_str}, error={type(exc).__name__}: {err_msg}, elapsed={ms_str}"
    logger.error(
        msg,
        exc_info=(type(exc), exc, exc.__traceback__),
        extra={"request_id": request_id_var.get() or "-"},
    )


def log_db_write(table: str, pk: Any, action: str) -> None:
    """記錄每一次資料庫新增、修改、刪除（不記錄敏感內容）。"""
    log_event(f"db {action} {table}", {"pk": pk}, {"status": "ok"}, 0)


def log_call(stage: str, *, keep_full: bool = False) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """統一記錄函式輸入、輸出或錯誤、耗時的裝飾器（支援同步與 async）。"""

    def decorator(func: Callable[..., Any]) -> Callable[..., Any]:
        if asyncio.iscoroutinefunction(func):

            @functools.wraps(func)
            async def async_wrapper(*args: Any, **kwargs: Any) -> Any:
                t0 = time.perf_counter()
                input_summary = {"args": args, "kwargs": kwargs}
                try:
                    result = await func(*args, **kwargs)
                    elapsed = (time.perf_counter() - t0) * 1000
                    log_event(stage, input_summary, result, elapsed, keep_full=keep_full)
                    return result
                except BaseException as exc:
                    elapsed = (time.perf_counter() - t0) * 1000
                    log_error(stage, input_summary, exc, elapsed)
                    raise

            return async_wrapper

        @functools.wraps(func)
        def sync_wrapper(*args: Any, **kwargs: Any) -> Any:
            t0 = time.perf_counter()
            input_summary = {"args": args, "kwargs": kwargs}
            try:
                result = func(*args, **kwargs)
                elapsed = (time.perf_counter() - t0) * 1000
                log_event(stage, input_summary, result, elapsed, keep_full=keep_full)
                return result
            except BaseException as exc:
                elapsed = (time.perf_counter() - t0) * 1000
                log_error(stage, input_summary, exc, elapsed)
                raise

        return sync_wrapper

    return decorator
