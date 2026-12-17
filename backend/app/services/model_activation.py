"""模型切換啟用與影像特徵模型重算背景工作服務（SPEC 4.5、7.7、8.9）。"""

from __future__ import annotations

import os
import threading
import time
from datetime import datetime, timezone
from typing import Any

from PIL import Image
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.applog import log_error, log_event
from app.config import get_settings
from app.db.models import ModelEntry, PartClass, SampleImage
from app.db.session import get_session_factory
from app.errors import (
    ERR_IMAGE_MODEL_CONFIRM_REQUIRED,
    ERR_IMAGE_RECOMPUTE_IN_PROGRESS,
    ERR_RECORD_NOT_FOUND,
    ERR_TEXT_EMBED_UNAVAILABLE,
    AppError,
)
from app.services.credentials import decrypt_key_bytes
from app.services.inspection_classify import commit_and_log
from app.services.sample_ops import recompute_class_prototype
from app.services.tools_mgmt import reset_skills_loader_cache
from app.services.vision_db import get_vector_models
from app.vision.embed import extract_embeddings, tight_crop_foreground

_recompute_lock = threading.Lock()
_recompute_state: dict[str, Any] = {
    "in_progress": False,
    "target_model_id": None,
    "target_model_name": None,
    "done": 0,
    "total": 0,
    "error_code": None,
    "started_at": None,
    "finished_at": None,
}


def is_image_recompute_in_progress() -> bool:
    """回傳目前是否正在補算影像特徵向量。"""
    with _recompute_lock:
        return bool(_recompute_state["in_progress"])


def get_recompute_status_service() -> dict[str, Any]:
    """取得影像特徵重算的即時進度快照。"""
    with _recompute_lock:
        return dict(_recompute_state)


def _switch_active_in_kind(db: Session, entry: ModelEntry) -> None:
    pending: list[tuple[str, object, str]] = []
    prev_rows = (
        db.execute(
            select(ModelEntry).where(
                ModelEntry.kind == entry.kind,
                ModelEntry.is_active.is_(True),
                ModelEntry.model_id != entry.model_id,
            )
        )
        .scalars()
        .all()
    )
    for prev in prev_rows:
        prev.is_active = False
        pending.append(("model", int(prev.model_id), "update"))
    db.flush()
    entry.is_active = True
    pending.append(("model", int(entry.model_id), "update"))
    commit_and_log(db, pending)


def _run_image_recompute_worker(
    session_factory: sessionmaker[Session],
    *,
    target_model_id: int,
    target_model_name: str,
) -> None:
    t0 = time.perf_counter()
    settings = get_settings()
    try:
        sample_tbl, _proto_tbl, _det_tbl = get_vector_models(target_model_name)
        with session_factory() as db:
            samples = db.execute(select(SampleImage).order_by(SampleImage.sample_id.asc())).scalars().all()
            existing_ids = set(db.execute(select(sample_tbl.sample_id)).scalars().all())
            missing = [s for s in samples if int(s.sample_id) not in existing_ids]

        with _recompute_lock:
            _recompute_state["total"] = len(samples)
            _recompute_state["done"] = len(samples) - len(missing)

        log_event(
            "model.image_recompute.start",
            {"model_id": target_model_id, "model_name": target_model_name},
            {"total": len(samples), "missing": len(missing)},
            0,
        )

        batch_size = 16
        for start in range(0, len(missing), batch_size):
            batch = missing[start : start + batch_size]
            imgs: list[Image.Image] = []
            valid_rows: list[SampleImage] = []
            for s in batch:
                p = settings.data_path / s.file_path
                if p.is_file():
                    with Image.open(p) as raw_im:
                        img = raw_im.convert("RGB")
                        imgs.append(tight_crop_foreground(img, thr=25, margin=0.05))
                    valid_rows.append(s)
            if not valid_rows:
                continue
            vecs = extract_embeddings(imgs, model_name=target_model_name)
            with session_factory() as db:
                pending: list[tuple[str, object, str]] = []
                for s, vec in zip(valid_rows, vecs):
                    sid = int(s.sample_id)
                    if db.get(sample_tbl, sid) is None:
                        db.add(sample_tbl(sample_id=sid, embedding=vec.tolist()))
                        pending.append((sample_tbl.__tablename__, sid, "insert"))
                if pending:
                    commit_and_log(db, pending)
            with _recompute_lock:
                _recompute_state["done"] = min(len(samples), int(_recompute_state["done"]) + len(valid_rows))

        with session_factory() as db:
            pending_proto: list[tuple[str, object, str]] = []
            active_cids = db.execute(select(PartClass.class_id).where(PartClass.status == "active")).scalars().all()
            for cid in active_cids:
                recompute_class_prototype(db, int(cid), target_model_name, pending_proto)
            if pending_proto:
                commit_and_log(db, pending_proto)

            target_entry = db.get(ModelEntry, target_model_id)
            if target_entry is not None:
                _switch_active_in_kind(db, target_entry)

        elapsed_ms = (time.perf_counter() - t0) * 1000
        with _recompute_lock:
            _recompute_state["in_progress"] = False
            _recompute_state["done"] = _recompute_state["total"]
            _recompute_state["finished_at"] = datetime.now(timezone.utc).isoformat()
        log_event(
            "model.image_recompute.finish",
            {"model_id": target_model_id, "model_name": target_model_name},
            {"status": "ok", "total": len(samples)},
            elapsed_ms,
        )
    except Exception as exc:
        elapsed_ms = (time.perf_counter() - t0) * 1000
        log_error("model.image_recompute.error", {"model_id": target_model_id, "model_name": target_model_name}, exc, elapsed_ms)
        with _recompute_lock:
            _recompute_state["in_progress"] = False
            _recompute_state["error_code"] = "recompute_failed"
            _recompute_state["finished_at"] = datetime.now(timezone.utc).isoformat()


def activate_model_service(
    db: Session,
    model_id: int,
    *,
    confirm_recompute: bool = False,
    session_factory: sessionmaker[Session] | None = None,
) -> dict[str, Any]:
    """將指定模型設為該種類使用中模型；影像特徵模型須經確認並於背景完成重算（SPEC 7.7、8.9）。"""
    t0 = time.perf_counter()
    entry = db.get(ModelEntry, model_id)
    if entry is None:
        raise AppError(ERR_RECORD_NOT_FOUND.code, ERR_RECORD_NOT_FOUND.message, ERR_RECORD_NOT_FOUND.hint, 404)

    kind = str(entry.kind)
    if kind == "chat":
        if entry.provider is not None:
            from app.db.models import ProviderCredential
            from app.errors import ERR_PROVIDER_KEY_MISSING

            if db.get(ProviderCredential, str(entry.provider)) is None:
                raise AppError(ERR_PROVIDER_KEY_MISSING.code, ERR_PROVIDER_KEY_MISSING.message, ERR_PROVIDER_KEY_MISSING.hint, 400)
        _switch_active_in_kind(db, entry)
        log_event("service.models.activate", {"model_id": model_id, "kind": kind, "name": entry.name}, {"is_active": True}, (time.perf_counter() - t0) * 1000)
        return {"model_id": int(entry.model_id), "kind": kind, "name": str(entry.name), "is_active": True, "recomputing": False}

    if kind == "text_embedding":
        if entry.provider == "google":
            raise AppError(
                ERR_TEXT_EMBED_UNAVAILABLE.code,
                ERR_TEXT_EMBED_UNAVAILABLE.message,
                ERR_TEXT_EMBED_UNAVAILABLE.hint,
                ERR_TEXT_EMBED_UNAVAILABLE.status_code,
            )
        _switch_active_in_kind(db, entry)
        settings = get_settings()
        os.environ["EMBEDDING_MODEL"] = str(entry.name)
        if entry.provider is None:
            os.environ["EMBEDDING_URL"] = f"{settings.ollama_base_url.rstrip('/')}/v1"
            os.environ["EMBEDDING_API"] = "ollama"
        else:
            from app.db.models import ProviderCredential

            cred = db.get(ProviderCredential, str(entry.provider))
            if cred is not None:
                os.environ["EMBEDDING_URL"] = settings.embedding_url
                os.environ["EMBEDDING_API"] = decrypt_key_bytes(bytes(cred.key_encrypted))
        reset_skills_loader_cache()
        log_event("service.models.activate", {"model_id": model_id, "kind": kind, "name": entry.name}, {"is_active": True}, (time.perf_counter() - t0) * 1000)
        return {"model_id": int(entry.model_id), "kind": kind, "name": str(entry.name), "is_active": True, "recomputing": False}

    if bool(entry.is_active):
        return {"model_id": int(entry.model_id), "kind": kind, "name": str(entry.name), "is_active": True, "recomputing": False}
    if not confirm_recompute:
        raise AppError(
            ERR_IMAGE_MODEL_CONFIRM_REQUIRED.code,
            ERR_IMAGE_MODEL_CONFIRM_REQUIRED.message,
            ERR_IMAGE_MODEL_CONFIRM_REQUIRED.hint,
            ERR_IMAGE_MODEL_CONFIRM_REQUIRED.status_code,
        )

    total_samples = int(db.execute(select(SampleImage.sample_id)).scalars().all().__len__())
    with _recompute_lock:
        if _recompute_state["in_progress"]:
            raise AppError(
                ERR_IMAGE_RECOMPUTE_IN_PROGRESS.code,
                ERR_IMAGE_RECOMPUTE_IN_PROGRESS.message,
                ERR_IMAGE_RECOMPUTE_IN_PROGRESS.hint,
                ERR_IMAGE_RECOMPUTE_IN_PROGRESS.status_code,
            )
        _recompute_state.update(
            {
                "in_progress": True,
                "target_model_id": int(entry.model_id),
                "target_model_name": str(entry.name),
                "done": 0,
                "total": total_samples,
                "error_code": None,
                "started_at": datetime.now(timezone.utc).isoformat(),
                "finished_at": None,
            }
        )

    sf = session_factory or get_session_factory()
    worker = threading.Thread(
        target=_run_image_recompute_worker,
        kwargs={"session_factory": sf, "target_model_id": int(entry.model_id), "target_model_name": str(entry.name)},
        daemon=True,
    )
    worker.start()
    return {
        "model_id": int(entry.model_id),
        "kind": kind,
        "name": str(entry.name),
        "is_active": False,
        "recomputing": True,
        "total": total_samples,
    }
