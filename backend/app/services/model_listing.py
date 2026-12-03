"""雲端與本機模型清單同步、過濾與統一列表查詢服務（SPEC 4.5、7.7、7.8）。"""

from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.applog import log_event
from app.config import get_settings
from app.db.models import EvalResult, EvalRun, EvalTask, ModelEntry, PartClass, ProviderCredential, SampleImage
from app.errors import ERR_PROVIDER_KEY_MISSING, AppError
from app.services.credentials import decrypt_key_bytes, validate_provider
from app.services.inspection_classify import commit_and_log
from app.services.provider_fetch import fetch_ollama_models, fetch_provider_models


def refresh_provider_models_service(db: Session, provider: str) -> dict[str, Any]:
    """驗證雲端金鑰並更新該服務之可用模型；驗證失敗時不覆寫既有清單（SPEC 7.8）。"""
    t0 = time.perf_counter()
    prov = validate_provider(provider)
    cred = db.get(ProviderCredential, prov)
    if cred is None:
        raise AppError(
            ERR_PROVIDER_KEY_MISSING.code,
            ERR_PROVIDER_KEY_MISSING.message,
            ERR_PROVIDER_KEY_MISSING.hint,
            ERR_PROVIDER_KEY_MISSING.status_code,
        )
    api_key = decrypt_key_bytes(bytes(cred.key_encrypted))
    fetched = fetch_provider_models(prov, api_key)
    now = datetime.now(timezone.utc)

    existing = {
        (str(r.name), str(r.kind)): r
        for r in db.execute(select(ModelEntry).where(ModelEntry.provider == prov)).scalars().all()
    }
    seen_keys: set[tuple[str, str]] = set()
    pending: list[tuple[str, object, str]] = []
    has_active_text_emb = (
        db.execute(select(ModelEntry).where(ModelEntry.kind == "text_embedding", ModelEntry.is_active.is_(True)))
        .scalars()
        .first()
        is not None
    )

    for item in fetched:
        key = (str(item["name"]), str(item["kind"]))
        if key in seen_keys:
            continue
        seen_keys.add(key)
        row = existing.get(key)
        if row is None:
            activate_default_emb = (
                prov == "nvidia"
                and not has_active_text_emb
                and key == (get_settings().embedding_model, "text_embedding")
            )
            row = ModelEntry(
                provider=prov,
                name=key[0],
                kind=key[1],
                dimension=item.get("dimension"),
                supports_tools=item.get("supports_tools"),
                is_active=activate_default_emb,
                listed_at=now,
            )
            db.add(row)
            db.flush()
            pending.append(("model", int(row.model_id), "insert"))
            if activate_default_emb:
                has_active_text_emb = True
        else:
            row.supports_tools = item.get("supports_tools")
            row.listed_at = now
            pending.append(("model", int(row.model_id), "update"))

    for key, row in existing.items():
        if key not in seen_keys and not bool(row.is_active):
            has_runs = db.execute(select(EvalRun.run_id).where(EvalRun.model_id == row.model_id).limit(1)).first()
            if has_runs is None:
                pending.append(("model", int(row.model_id), "delete"))
                db.delete(row)

    commit_and_log(db, pending)
    log_event(
        "service.models.refresh_provider",
        {"provider": prov},
        {"count": len(seen_keys)},
        (time.perf_counter() - t0) * 1000,
    )
    return list_models_service(db, provider=prov)


def refresh_local_models_service(db: Session) -> dict[str, Any]:
    """向本機 Ollama 查詢已安裝模型並更新本機清單；連線失敗時保留既有紀錄。"""
    t0 = time.perf_counter()
    settings = get_settings()
    fetched = fetch_ollama_models()
    now = datetime.now(timezone.utc)

    existing = {
        (str(r.name), str(r.kind)): r
        for r in db.execute(
            select(ModelEntry).where(ModelEntry.provider.is_(None), ModelEntry.kind.in_(["chat", "text_embedding"]))
        )
        .scalars()
        .all()
    }
    has_active_chat = (
        db.execute(select(ModelEntry).where(ModelEntry.kind == "chat", ModelEntry.is_active.is_(True)))
        .scalars()
        .first()
        is not None
    )

    pending: list[tuple[str, object, str]] = []
    for item in fetched:
        key = (str(item["name"]), str(item["kind"]))
        row = existing.get(key)
        if row is None:
            should_activate = key[1] == "chat" and not has_active_chat and key[0] == settings.ollama_default_model
            row = ModelEntry(
                provider=None,
                name=key[0],
                kind=key[1],
                supports_tools=item.get("supports_tools"),
                is_active=should_activate,
                listed_at=now,
            )
            db.add(row)
            db.flush()
            pending.append(("model", int(row.model_id), "insert"))
            if should_activate:
                has_active_chat = True
        else:
            row.supports_tools = item.get("supports_tools")
            row.listed_at = now
            pending.append(("model", int(row.model_id), "update"))

    if pending:
        commit_and_log(db, pending)
    log_event(
        "service.models.refresh_local",
        {},
        {"count": len(fetched)},
        (time.perf_counter() - t0) * 1000,
    )
    return list_models_service(db, provider="local")


def _load_image_benchmarks() -> dict[str, dict[str, float | None]]:
    eval_path = get_settings().data_path / "tless" / "eval_results.json"
    if not eval_path.is_file():
        return {}
    try:
        data = json.loads(eval_path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    sp = data.get("single_part_eval") or {}
    models_map = sp.get("models") or {}
    lat_map = sp.get("single_embed_latency") or {}
    out: dict[str, dict[str, float | None]] = {}
    for mname in ("dinov2_vits14", "dinov2_vitb14"):
        acc = (((models_map.get(mname) or {}).get("few_shot_accuracy") or {}).get("24_shot") or {}).get("accuracy")
        lat = (lat_map.get(mname) or {}).get("mean_ms")
        out[mname] = {
            "accuracy": round(float(acc), 4) if acc is not None else None,
            "latency_ms": round(float(lat), 2) if lat is not None else None,
        }
    return out


def list_models_service(
    db: Session,
    *,
    kind: str | None = None,
    provider: str | None = None,
    is_poll: bool = False,
) -> dict[str, Any]:
    """取得模型清單，附帶評測狀態、影像基準數據與文字比對來源可用狀態。"""
    t0 = time.perf_counter()
    stmt = select(ModelEntry)
    if kind:
        stmt = stmt.where(ModelEntry.kind == kind)
    if provider == "local":
        stmt = stmt.where(ModelEntry.provider.is_(None))
    elif provider:
        stmt = stmt.where(ModelEntry.provider == validate_provider(provider))
    rows = db.execute(stmt.order_by(ModelEntry.kind.asc(), ModelEntry.is_active.desc(), ModelEntry.model_id.asc())).scalars().all()

    total_tasks = int(db.execute(select(func.count()).select_from(EvalTask)).scalar_one()) or 5
    eval_done_ids = {
        int(mid)
        for mid in db.execute(
            select(EvalRun.model_id)
            .join(EvalResult, EvalResult.run_id == EvalRun.run_id)
            .where(EvalRun.finished_at.is_not(None))
            .group_by(EvalRun.run_id, EvalRun.model_id)
            .having(func.count(EvalResult.task_id) >= total_tasks)
        )
        .scalars()
        .all()
    }
    benchmarks = _load_image_benchmarks()
    items = []
    for r in rows:
        bm = benchmarks.get(str(r.name), {}) if r.kind == "image_feature" else {}
        prov_val = str(r.provider) if r.provider else None
        items.append(
            {
                "model_id": int(r.model_id),
                "provider": prov_val,
                "name": str(r.name),
                "kind": str(r.kind),
                "dimension": int(r.dimension) if r.dimension is not None else None,
                "supports_tools": r.supports_tools,
                "is_active": bool(r.is_active),
                "evaluated": int(r.model_id) in eval_done_ids,
                "benchmark_accuracy": bm.get("accuracy"),
                "benchmark_latency_ms": bm.get("latency_ms"),
                "listed_at": r.listed_at.isoformat() if r.listed_at else None,
            }
        )

    all_active = db.execute(select(ModelEntry).where(ModelEntry.is_active.is_(True))).scalars().all()
    active_by_kind = {str(a.kind): {"model_id": int(a.model_id), "name": str(a.name), "provider": a.provider} for a in all_active}
    sample_count = int(
        db.execute(
            select(func.count()).select_from(SampleImage).join(PartClass, PartClass.class_id == SampleImage.class_id).where(PartClass.status == "active")
        ).scalar_one()
    )
    nvidia_cred = db.get(ProviderCredential, "nvidia") is not None
    local_embs = db.execute(select(ModelEntry).where(ModelEntry.provider.is_(None), ModelEntry.kind == "text_embedding")).scalars().all()
    text_sources = [
        {"source": "nvidia", "available": nvidia_cred, "unavailable_code": None if nvidia_cred else "missing_key"},
        {"source": "google", "available": False, "unavailable_code": "incompatible_embedding_api"},
        {"source": "local", "available": len(local_embs) > 0, "unavailable_code": None if local_embs else "no_local_embedding_model"},
    ]

    if not is_poll:
        log_event("service.models.list", {"kind": kind, "provider": provider}, {"count": len(items)}, (time.perf_counter() - t0) * 1000)
    return {
        "items": items,
        "active_chat_model": active_by_kind.get("chat"),
        "active_image_model": active_by_kind.get("image_feature"),
        "active_text_embedding_model": active_by_kind.get("text_embedding"),
        "sample_count": sample_count,
        "text_embedding_sources": text_sources,
    }
