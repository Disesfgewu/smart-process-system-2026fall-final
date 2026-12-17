"""對話模型解析、本機 Ollama 預設註冊與金鑰解密服務。"""

from __future__ import annotations

from typing import Any

import httpx
from cryptography.fernet import Fernet
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db.models import ModelEntry, ProviderCredential
from app.errors import (
    ERR_MISSING_ENCRYPTION_KEY,
    ERR_NO_LOCAL_MODEL,
    ERR_PROVIDER_KEY_MISSING,
    AppError,
)
from app.services.inspection_classify import commit_and_log


def _detect_ollama_tools_support(base_url: str, model_name: str, item: dict[str, Any]) -> bool | None:
    """檢查本機 Ollama 模型是否明確宣告 tools 能力；無法判斷時回傳 None（SPEC 7.8）。"""
    caps = item.get("capabilities")
    if isinstance(caps, list):
        return "tools" in [str(c) for c in caps]
    try:
        r = httpx.post(f"{base_url.rstrip('/')}/api/show", json={"name": model_name}, timeout=2.0)
        if r.status_code == 200:
            scaps = r.json().get("capabilities")
            if isinstance(scaps, list):
                return "tools" in [str(c) for c in scaps]
    except Exception:
        pass
    return None


def _ensure_local_ollama_model(db: Session) -> ModelEntry:
    settings = get_settings()
    existing_local = (
        db.execute(
            select(ModelEntry)
            .where(ModelEntry.provider.is_(None), ModelEntry.kind == "chat")
            .order_by(ModelEntry.model_id.asc())
        )
        .scalars()
        .all()
    )
    if existing_local:
        preferred = next((m for m in existing_local if m.name == settings.ollama_default_model), existing_local[0])
        preferred.is_active = True
        commit_and_log(db, [("model", int(preferred.model_id), "update")])
        return preferred

    url = f"{settings.ollama_base_url.rstrip('/')}/api/tags"
    resp = httpx.get(url, timeout=5.0)
    resp.raise_for_status()
    raw_items = [item for item in (resp.json().get("models") or []) if isinstance(item, dict) and item.get("name")]
    names = [str(item["name"]) for item in raw_items]
    if not names:
        raise AppError(
            ERR_NO_LOCAL_MODEL.code,
            ERR_NO_LOCAL_MODEL.message,
            ERR_NO_LOCAL_MODEL.hint,
            ERR_NO_LOCAL_MODEL.status_code,
        )

    target = settings.ollama_default_model if settings.ollama_default_model in names else names[0]
    pending: list[tuple[str, object, str]] = []
    chosen: ModelEntry | None = None
    for item in raw_items:
        mname = str(item["name"])
        row = ModelEntry(
            provider=None,
            name=mname,
            kind="chat",
            supports_tools=_detect_ollama_tools_support(settings.ollama_base_url, mname, item),
            is_active=(mname == target),
        )
        db.add(row)
        db.flush()
        pending.append(("model", int(row.model_id), "insert"))
        if mname == target:
            chosen = row
    commit_and_log(db, pending)
    assert chosen is not None
    return chosen


def decrypt_provider_key(db: Session, provider: str) -> str:
    """從環境主密鑰解密指定雲端服務金鑰。"""
    key_raw = get_settings().app_encryption_key.strip()
    if not key_raw:
        raise AppError(
            ERR_MISSING_ENCRYPTION_KEY.code,
            ERR_MISSING_ENCRYPTION_KEY.message,
            ERR_MISSING_ENCRYPTION_KEY.hint,
            ERR_MISSING_ENCRYPTION_KEY.status_code,
        )
    cred = db.get(ProviderCredential, provider)
    if cred is None:
        raise AppError(
            ERR_PROVIDER_KEY_MISSING.code,
            ERR_PROVIDER_KEY_MISSING.message,
            ERR_PROVIDER_KEY_MISSING.hint,
            ERR_PROVIDER_KEY_MISSING.status_code,
        )
    return Fernet(key_raw.encode("utf-8")).decrypt(bytes(cred.key_encrypted)).decode("utf-8")


def build_chat_api_config(db: Session, entry: ModelEntry) -> tuple[int, str, dict[str, Any]]:
    """將指定的 chat ModelEntry 轉換為 model_id、名稱與 disesfgewuAgent apiConfig。"""
    settings = get_settings()
    model_id = int(entry.model_id)
    model_name = str(entry.name)
    provider = str(entry.provider) if entry.provider else None
    if provider is None:
        return model_id, model_name, {
            "provider": "ollama",
            "protocol": "ollama",
            "endpointUrl": f"{settings.ollama_base_url.rstrip('/')}/api/chat",
            "modelName": model_name,
            "maxInputToken": 32768,
            "maxOutputToken": 2048,
        }

    api_key = decrypt_provider_key(db, provider)
    if provider == "anthropic":
        return model_id, model_name, {
            "provider": "anthropic",
            "protocol": "anthropic",
            "endpointUrl": "https://api.anthropic.com/v1/messages",
            "modelName": model_name,
            "maxInputToken": 128000,
            "maxOutputToken": 4096,
            "apiKey": api_key,
        }
    if provider == "google":
        return model_id, model_name, {
            "provider": "google",
            "protocol": "google",
            "endpointUrl": "https://generativelanguage.googleapis.com",
            "modelName": model_name,
            "maxInputToken": 128000,
            "maxOutputToken": 4096,
            "apiKey": api_key,
        }
    return model_id, model_name, {
        "provider": "nvidia",
        "protocol": "openai",
        "endpointUrl": "https://integrate.api.nvidia.com/v1/chat/completions",
        "modelName": model_name,
        "maxInputToken": 32768,
        "maxOutputToken": 2048,
        "apiKey": api_key,
    }


def resolve_active_chat_model(db: Session) -> tuple[int, str, dict[str, Any]]:
    """取得目前使用中對話模型的 model_id、名稱與 disesfgewuAgent apiConfig。"""
    entry = (
        db.execute(select(ModelEntry).where(ModelEntry.kind == "chat", ModelEntry.is_active.is_(True)))
        .scalars()
        .first()
    )
    if entry is None:
        entry = _ensure_local_ollama_model(db)
    return build_chat_api_config(db, entry)
