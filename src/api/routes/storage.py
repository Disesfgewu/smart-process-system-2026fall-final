"""Safe file serving route for the local storage directory."""

from __future__ import annotations

from pathlib import Path
from urllib.parse import unquote

from fastapi import APIRouter
from fastapi.responses import FileResponse

from src.api.deps import SettingsDep
from src.core.config import Settings, storage_path, storage_uri
from src.core.errors import NotFoundError, ValidationError

router = APIRouter()


def _resolve_safe_storage_file(raw_path: str, settings: Settings) -> Path:
    decoded = unquote(raw_path)
    if ".." in decoded.split("/") or "\\" in decoded or "\x00" in decoded:
        raise ValidationError(f"Invalid storage path: {raw_path!r}")
    uri = storage_uri(raw_path)
    target = storage_path(uri, settings)
    if not target.is_file():
        raise NotFoundError(f"Storage file not found: {raw_path}")
    return target


@router.get("/storage/{path:path}", include_in_schema=False)
def serve_storage(path: str, settings: SettingsDep) -> FileResponse:
    target = _resolve_safe_storage_file(path, settings)
    return FileResponse(target)
