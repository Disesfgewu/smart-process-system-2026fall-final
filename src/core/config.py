"""Application settings, storage URI helpers, and atomic file writes."""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path, PurePosixPath
from typing import Literal
from uuid import uuid4

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from src.core.errors import BackendError, ValidationError

STORAGE_SCHEME = "storage://"
LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]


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
    dataset_splits_dir: Path = Path("results/splits")
    batches_dir: Path = Path("results/batches")
    trainings_dir: Path = Path("results/trainings")
    calibrations_dir: Path = Path("results/calibrations")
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
    providers_config: Path = Path("config/providers.json")
    llm_selection_file: Path = Path("config/llm_selection.json")
    # Built-in generic VLM checklist (no skill, no exemplar): batch/calibration source "generic".
    generic_checklist_file: Path = Path("config/generic_checklist.txt")
    # process_type <-> dataset category (imports name sessions by it; locate finds the pool).
    process_datasets_file: Path = Path("config/process_datasets.json")
    # Optional startup overrides of the stored/default LLM selection (also how batch
    # subprocesses receive the API's current selection).
    llm_provider: str | None = None
    llm_complex_model: str | None = None
    llm_simple_model: str | None = None
    llm_effort: str | None = None
    vision_backend: str = "template"
    vision_backend_by_process: dict[str, str] = Field(default_factory=dict)
    vlm_recheck: Literal["off", "on_miss", "always"] = "on_miss"
    vlm_min_confidence: float = Field(default=0.6, ge=0.0, le=1.0, allow_inf_nan=False)
    # How MCP tools report bad arguments (research variable): "raw" raises an MCP tool error
    # (the original behaviour); "structured" returns {"ok": false, "error", "field", ...}.
    mcp_error_style: Literal["raw", "structured"] = "raw"
    # Project-authored SOP markdown files ingested by `seed` (doc titles start with "SOP-").
    sop_dir: Path = Path("docs/sop")
    log_file: str = "logs/app.log"
    log_level: LogLevel = "INFO"

    @field_validator(
        "embedding_api_key",
        "embedding_query_type",
        "embedding_document_type",
        "llm_provider",
        "llm_complex_model",
        "llm_simple_model",
        "llm_effort",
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
