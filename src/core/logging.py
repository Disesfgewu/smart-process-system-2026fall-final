"""Unified logging configuration for EvoSkill-MCP processes."""

from __future__ import annotations

import logging
import sys
from pathlib import Path

from src.core.config import Settings
from src.core.errors import ValidationError

_MANAGED_HANDLER_ATTR = "_evoskill_managed_handler"
_UVICORN_LOGGERS: tuple[str, ...] = (
    "uvicorn",
    "uvicorn.error",
    "uvicorn.access",
    "uvicorn.asgi",
)


def setup_logging(settings: Settings, component: str) -> None:
    """Configure root logging to stderr and (optionally) Settings.log_file.

    This is the sole logging configuration entry point for the project. Calling it
    repeatedly replaces previously installed EvoSkill handlers without duplicating
    them. Uvicorn loggers are reset to propagate into the same handlers.
    """
    comp = component.strip()
    if not comp:
        raise ValidationError("Logging component name must not be empty")

    level = getattr(logging, settings.log_level)
    safe_comp = comp.replace("%", "%%")
    formatter = logging.Formatter(
        f"%(asctime)s %(levelname)s [{safe_comp} %(process)d] %(name)s: %(message)s"
    )

    new_handlers: list[logging.Handler] = []
    stderr_handler = logging.StreamHandler(sys.stderr)
    stderr_handler.setLevel(level)
    stderr_handler.setFormatter(formatter)
    setattr(stderr_handler, _MANAGED_HANDLER_ATTR, True)
    new_handlers.append(stderr_handler)

    if settings.log_file:
        log_path = Path(settings.log_file)
        log_path.parent.mkdir(parents=True, exist_ok=True)
        file_handler = logging.FileHandler(log_path, mode="a", encoding="utf-8")
        file_handler.setLevel(level)
        file_handler.setFormatter(formatter)
        setattr(file_handler, _MANAGED_HANDLER_ATTR, True)
        new_handlers.append(file_handler)

    root = logging.getLogger()
    for existing in list(root.handlers):
        if getattr(existing, _MANAGED_HANDLER_ATTR, False):
            root.removeHandler(existing)
            existing.close()

    root.setLevel(level)
    for handler in new_handlers:
        root.addHandler(handler)

    for name in _UVICORN_LOGGERS:
        uv_logger = logging.getLogger(name)
        for existing in list(uv_logger.handlers):
            uv_logger.removeHandler(existing)
            existing.close()
        uv_logger.propagate = True
        uv_logger.setLevel(logging.NOTSET)
