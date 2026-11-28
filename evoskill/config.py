"""Application settings, unified logging setup, and storage URI helpers."""

from __future__ import annotations

import logging
import os
import sys
from functools import lru_cache
from pathlib import Path, PurePosixPath
from typing import Literal
from uuid import uuid4

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from evoskill.errors import BackendError, ValidationError

STORAGE_SCHEME = "storage://"
LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]
_MANAGED_HANDLER_ATTR = "_evoskill_managed_handler"
_UVICORN_LOGGERS: tuple[str, ...] = (
    "uvicorn",
    "uvicorn.error",
    "uvicorn.access",
    "uvicorn.asgi",
)


class Settings(BaseSettings):
    """Single source of configuration for EvoSkill-MCP."""

    model_config = SettingsConfigDict(
        env_prefix="EVOSKILL_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    database_url: str = "postgresql://evoskill:evoskill@localhost:5433/evoskill"
    storage_dir: Path = Path("storage")
    mcp_url: str = "http://127.0.0.1:8790/mcp"
    mcp_tool_timeout_s: float = Field(default=120.0, gt=0.0, allow_inf_nan=False)
    mcp_publish_timeout_s: float = Field(default=600.0, gt=0.0, allow_inf_nan=False)
    embedder: Literal["hash", "openai"] = "hash"
    embedding_api_key: str | None = None
    embedding_url: str = "https://api.openai.com/v1"
    embedding_model: str = "text-embedding-3-small"
    embedding_query_type: str | None = None
    embedding_document_type: str | None = None
    reasoner: Literal["rule", "llm"] = "rule"
    models_config: Path = Path("config/models.example.json")
    vision_backend: str = "template"
    vision_backend_by_process: dict[str, str] = Field(default_factory=dict)
    log_file: str = "app.log"
    log_level: LogLevel = "INFO"

    @field_validator(
        "embedding_api_key",
        "embedding_query_type",
        "embedding_document_type",
        mode="before",
    )
    @classmethod
    def _empty_str_to_none(cls, value: object) -> object:
        if isinstance(value, str):
            stripped = value.strip()
            return stripped if stripped else None
        return value

    @field_validator("log_file", mode="before")
    @classmethod
    def _normalize_log_file(cls, value: object) -> object:
        if isinstance(value, Path):
            return str(value)
        if isinstance(value, str):
            return value.strip()
        return value

    @field_validator("log_level", mode="before")
    @classmethod
    def _normalize_log_level(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip().upper()
        return value

    @field_validator("vision_backend_by_process")
    @classmethod
    def _validate_vision_backend_by_process(cls, value: dict[str, str]) -> dict[str, str]:
        cleaned: dict[str, str] = {}
        for process_type, backend_name in value.items():
            proc_key = process_type.strip()
            name_val = backend_name.strip()
            if not proc_key or not name_val:
                raise ValueError(
                    "vision_backend_by_process keys and values must be non-empty strings"
                )
            cleaned[proc_key] = name_val
        return cleaned


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the cached application Settings instance."""
    return Settings()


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


def _normalize_rel_path(rel: str | Path) -> str:
    raw = str(rel)
    if not raw or "\x00" in raw or "\\" in raw:
        raise ValidationError(f"Invalid storage relative path: {rel!r}")
    posix = PurePosixPath(raw)
    if posix.is_absolute():
        raise ValidationError(f"Storage path must be relative: {rel!r}")
    parts = [part for part in posix.parts if part != "."]
    if not parts or any(part == ".." for part in parts):
        raise ValidationError(f"Storage path must stay within storage_dir: {rel!r}")
    return "/".join(parts)


def storage_uri(rel: str | Path) -> str:
    """Build a canonical storage://<rel> URI from a relative path."""
    return f"{STORAGE_SCHEME}{_normalize_rel_path(rel)}"


def storage_path(uri: str, settings: Settings | None = None) -> Path:
    """Resolve a storage:// URI to an absolute Path inside Settings.storage_dir."""
    if not isinstance(uri, str) or not uri.startswith(STORAGE_SCHEME):
        raise ValidationError(f"Expected storage:// URI, got: {uri!r}")
    rel = _normalize_rel_path(uri[len(STORAGE_SCHEME) :])
    cfg = settings if settings is not None else get_settings()
    base = cfg.storage_dir.resolve()
    target = (base / rel).resolve()
    if target == base or not target.is_relative_to(base):
        raise ValidationError(f"Storage URI escapes storage_dir: {uri!r}")
    return target


def write_atomic(path: Path, data: bytes) -> None:
    """Atomically write raw bytes to path via a sibling temporary file and os.replace."""
    dest = Path(path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = dest.parent / f".{dest.name}.{uuid4().hex}.tmp"
    try:
        tmp_path.write_bytes(data)
        os.replace(tmp_path, dest)
    except OSError as exc:
        tmp_path.unlink(missing_ok=True)
        raise BackendError(f"Failed to write file {dest}: {exc}") from exc
