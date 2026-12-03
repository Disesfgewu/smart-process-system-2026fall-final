"""雲端服務金鑰加密儲存、狀態查詢與安全移除服務（SPEC 4.8、7.7、7.9）。"""

from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import Any

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.applog import log_event
from app.config import get_settings
from app.db.models import EvalResult, EvalRun, Message, ModelEntry, ProviderCredential
from app.errors import (
    ERR_ACTIVE_MODEL_KEY_CANNOT_DELETE,
    ERR_EMPTY_PROVIDER_KEY,
    ERR_INVALID_PROVIDER,
    ERR_MISSING_ENCRYPTION_KEY,
    ERR_PROVIDER_KEY_MISSING,
    AppError,
)
from app.services.inspection_classify import commit_and_log
from app.services.provider_fetch import fetch_provider_models
from app.services.tools_mgmt import reset_skills_loader_cache

SUPPORTED_PROVIDERS: tuple[str, ...] = ("anthropic", "nvidia", "google")

PROVIDER_DISPLAY_NAMES: dict[str, str] = {
    "anthropic": "Anthropic",
    "nvidia": "NVIDIA",
    "google": "Google",
}


def validate_provider(provider: str) -> str:
    """檢查雲端服務代碼是否屬於 Anthropic / NVIDIA / Google。"""
    clean = provider.strip().lower()
    if clean not in SUPPORTED_PROVIDERS:
        raise AppError(
            ERR_INVALID_PROVIDER.code,
            ERR_INVALID_PROVIDER.message,
            ERR_INVALID_PROVIDER.hint,
            ERR_INVALID_PROVIDER.status_code,
        )
    return clean


def _get_fernet() -> Fernet:
    """由環境主密鑰建立 Fernet 加解密器；未設定主密鑰時立即失敗，絕不用明文儲存。"""
    key_raw = get_settings().app_encryption_key.strip()
    if not key_raw:
        raise AppError(
            ERR_MISSING_ENCRYPTION_KEY.code,
            ERR_MISSING_ENCRYPTION_KEY.message,
            ERR_MISSING_ENCRYPTION_KEY.hint,
            ERR_MISSING_ENCRYPTION_KEY.status_code,
        )
    try:
        return Fernet(key_raw.encode("utf-8"))
    except Exception as exc:
        raise AppError(
            ERR_MISSING_ENCRYPTION_KEY.code,
            ERR_MISSING_ENCRYPTION_KEY.message,
            ERR_MISSING_ENCRYPTION_KEY.hint,
            ERR_MISSING_ENCRYPTION_KEY.status_code,
        ) from exc


def decrypt_key_bytes(token: bytes) -> str:
    """解密既有金鑰密文；主密鑰遺失或無效時拋出明確錯誤。"""
    try:
        return _get_fernet().decrypt(token).decode("utf-8")
    except InvalidToken as exc:
        raise AppError(
            ERR_MISSING_ENCRYPTION_KEY.code,
            ERR_MISSING_ENCRYPTION_KEY.message,
            ERR_MISSING_ENCRYPTION_KEY.hint,
            ERR_MISSING_ENCRYPTION_KEY.status_code,
        ) from exc


def get_providers_status_service(db: Session) -> dict[str, Any]:
    """回傳三家雲端服務是否已儲存金鑰（僅布林狀態，絕不回傳金鑰內容）。"""
    t0 = time.perf_counter()
    creds = {str(r.provider): r for r in db.execute(select(ProviderCredential)).scalars().all()}
    active_providers = {
        str(p)
        for p in db.execute(select(ModelEntry.provider).where(ModelEntry.is_active.is_(True), ModelEntry.provider.is_not(None))).scalars().all()
    }
    items = []
    for prov in SUPPORTED_PROVIDERS:
        row = creds.get(prov)
        items.append(
            {
                "provider": prov,
                "display_name": PROVIDER_DISPLAY_NAMES[prov],
                "has_key": row is not None,
                "saved_at": row.saved_at.isoformat() if row is not None else None,
                "has_active_model": prov in active_providers,
            }
        )
    log_event(
        "service.provider.list",
        {},
        {"configured": [it["provider"] for it in items if it["has_key"]]},
        (time.perf_counter() - t0) * 1000,
    )
    return {"items": items}


def save_provider_key_service(db: Session, provider: str, api_key: str) -> dict[str, Any]:
    """使用環境主密鑰加密並寫入雲端服務金鑰；輸入與日誌絕不記錄金鑰原文。"""
    t0 = time.perf_counter()
    prov = validate_provider(provider)
    cleaned_key = (api_key or "").strip()
    if not cleaned_key:
        raise AppError(
            ERR_EMPTY_PROVIDER_KEY.code,
            ERR_EMPTY_PROVIDER_KEY.message,
            ERR_EMPTY_PROVIDER_KEY.hint,
            ERR_EMPTY_PROVIDER_KEY.status_code,
        )

    fernet = _get_fernet()
    fetch_provider_models(prov, cleaned_key)
    encrypted = fernet.encrypt(cleaned_key.encode("utf-8"))
    existing = db.get(ProviderCredential, prov)
    if existing is None:
        row = ProviderCredential(provider=prov, key_encrypted=encrypted)
        db.add(row)
        db.flush()
        pending = [("provider_credential", prov, "insert")]
    else:
        existing.key_encrypted = encrypted
        existing.saved_at = datetime.now(timezone.utc)
        row = existing
        pending = [("provider_credential", prov, "update")]

    commit_and_log(db, pending)
    reset_skills_loader_cache()
    log_event(
        "service.provider.save_key",
        {"provider": prov},
        {"has_key": True},
        (time.perf_counter() - t0) * 1000,
    )
    return {
        "provider": prov,
        "display_name": PROVIDER_DISPLAY_NAMES[prov],
        "has_key": True,
        "saved_at": row.saved_at.isoformat() if row.saved_at else None,
    }


def delete_provider_key_service(db: Session, provider: str) -> dict[str, Any]:
    """安全移除雲端服務金鑰；若目前使用中的模型屬於此服務則拒絕（SPEC 4.8、T21）。"""
    t0 = time.perf_counter()
    prov = validate_provider(provider)

    active_using = (
        db.execute(select(ModelEntry).where(ModelEntry.provider == prov, ModelEntry.is_active.is_(True)))
        .scalars()
        .first()
    )
    if active_using is not None:
        raise AppError(
            ERR_ACTIVE_MODEL_KEY_CANNOT_DELETE.code,
            ERR_ACTIVE_MODEL_KEY_CANNOT_DELETE.message,
            ERR_ACTIVE_MODEL_KEY_CANNOT_DELETE.hint,
            ERR_ACTIVE_MODEL_KEY_CANNOT_DELETE.status_code,
        )

    cred = db.get(ProviderCredential, prov)
    if cred is None:
        raise AppError(
            ERR_PROVIDER_KEY_MISSING.code,
            ERR_PROVIDER_KEY_MISSING.message,
            ERR_PROVIDER_KEY_MISSING.hint,
            ERR_PROVIDER_KEY_MISSING.status_code,
        )

    pending: list[tuple[str, object, str]] = []
    model_rows = db.execute(select(ModelEntry).where(ModelEntry.provider == prov)).scalars().all()
    model_ids = [int(m.model_id) for m in model_rows]
    if model_ids:
        runs = db.execute(select(EvalRun).where(EvalRun.model_id.in_(model_ids))).scalars().all()
        run_ids = [int(r.run_id) for r in runs]
        if run_ids:
            results = db.execute(select(EvalResult).where(EvalResult.run_id.in_(run_ids))).scalars().all()
            for res in results:
                pending.append(("eval_result", f"{res.run_id}:{res.task_id}", "delete"))
                db.delete(res)
            for run in runs:
                pending.append(("eval_run", int(run.run_id), "delete"))
                db.delete(run)
        for m in model_rows:
            pending.append(("model", int(m.model_id), "delete"))
            db.delete(m)
        for msg in db.execute(select(Message).where(Message.model_id.in_(model_ids))).scalars().all():
            msg.model_id = None
            pending.append(("message", int(msg.message_id), "update"))

    pending.append(("provider_credential", prov, "delete"))
    db.delete(cred)
    commit_and_log(db, pending)
    reset_skills_loader_cache()
    log_event(
        "service.provider.delete_key",
        {"provider": prov},
        {"deleted": True, "removed_models": len(model_ids)},
        (time.perf_counter() - t0) * 1000,
    )
    return {"provider": prov, "deleted": True, "has_key": False}
