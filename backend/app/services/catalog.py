"""零件類別目錄、樣本、混淆組合與安全檔案讀取服務（SPEC 第 4.2、7.3 節）。"""

from __future__ import annotations

import time
from collections import defaultdict
from pathlib import Path
from typing import Any

import numpy as np
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.applog import log_event
from app.config import get_settings
from app.db.models import Candidate, PartClass, SampleImage
from app.errors import ERR_CLASS_NOT_FOUND, ERR_INVALID_FILE_PATH, ERR_RECORD_NOT_FOUND, AppError
from app.services.dataset_scope import resolve_dataset_id, scope_to_dataset
from app.services.vision_db import get_active_image_model_name, get_vector_models
from app.vision.embed import l2_normalize_rows

CONFUSION_PAIR_THRESHOLD = 0.85


def resolve_safe_data_file(rel_path: str) -> Path:
    """嚴格限制只能讀取 data/ 目錄底下之實體檔案（阻擋路徑穿越與符號連結逃逸）。"""
    raw = (rel_path or "").strip()
    if not raw or "\x00" in raw or "\\" in raw or raw.startswith("/"):
        raise AppError(
            ERR_INVALID_FILE_PATH.code,
            ERR_INVALID_FILE_PATH.message,
            ERR_INVALID_FILE_PATH.hint,
            ERR_INVALID_FILE_PATH.status_code,
        )
    parts = [p for p in raw.split("/") if p]
    if not parts or any(p in (".", "..") for p in parts):
        raise AppError(
            ERR_INVALID_FILE_PATH.code,
            ERR_INVALID_FILE_PATH.message,
            ERR_INVALID_FILE_PATH.hint,
            ERR_INVALID_FILE_PATH.status_code,
        )

    data_root = get_settings().data_path.resolve()
    candidate = (data_root / Path(*parts)).resolve()
    if candidate == data_root or not candidate.is_relative_to(data_root):
        raise AppError(
            ERR_INVALID_FILE_PATH.code,
            ERR_INVALID_FILE_PATH.message,
            ERR_INVALID_FILE_PATH.hint,
            ERR_INVALID_FILE_PATH.status_code,
        )
    if not candidate.is_file():
        raise AppError(
            ERR_RECORD_NOT_FOUND.code,
            ERR_RECORD_NOT_FOUND.message,
            ERR_RECORD_NOT_FOUND.hint,
            ERR_RECORD_NOT_FOUND.status_code,
        )
    return candidate


def _load_rep_images_and_counts(db: Session, class_ids: list[int]) -> tuple[dict[int, int], dict[int, str]]:
    if not class_ids:
        return {}, {}
    rows = db.execute(
        select(SampleImage.class_id, SampleImage.file_path)
        .where(SampleImage.class_id.in_(class_ids))
        .order_by(SampleImage.class_id, SampleImage.sample_id)
    ).all()
    counts: dict[int, int] = defaultdict(int)
    reps: dict[int, str] = {}
    for cid, fpath in rows:
        icid = int(cid)
        counts[icid] += 1
        if icid not in reps:
            reps[icid] = f"/api/files/{fpath}"
    return dict(counts), reps


def _load_proto_map(db: Session, model_name: str, dataset_id: int | None) -> dict[int, np.ndarray]:
    _s, proto_tbl, _d = get_vector_models(model_name)
    stmt = (
        select(proto_tbl.class_id, proto_tbl.embedding)
        .join(PartClass, PartClass.class_id == proto_tbl.class_id)
        .where(PartClass.status == "active")
        .order_by(proto_tbl.class_id)
    )
    rows = db.execute(scope_to_dataset(stmt, dataset_id)).all()
    return {int(cid): l2_normalize_rows(np.asarray(vec, dtype=np.float32)) for cid, vec in rows}


def list_classes_service(
    db: Session, page: int = 1, page_size: int = 50, dataset_id: int | None = None
) -> dict[str, Any]:
    """分頁取得資料集（預設使用中資料集）內使用中的零件類別、樣本數與代表照片網址。"""
    t0 = time.perf_counter()
    ds_id = resolve_dataset_id(db, dataset_id)
    total = int(
        db.execute(
            scope_to_dataset(select(func.count()).select_from(PartClass).where(PartClass.status == "active"), ds_id)
        ).scalar_one()
    )
    offset = (page - 1) * page_size
    classes = (
        db.execute(
            scope_to_dataset(select(PartClass).where(PartClass.status == "active"), ds_id)
            .order_by(PartClass.class_id.asc())
            .offset(offset)
            .limit(page_size)
        )
        .scalars()
        .all()
    )
    class_ids = [int(c.class_id) for c in classes]
    counts, reps = _load_rep_images_and_counts(db, class_ids)
    items = [
        {
            "class_id": int(c.class_id),
            "dataset_id": int(c.dataset_id),
            "source_label": c.source_label,
            "sample_count": counts.get(int(c.class_id), 0),
            "representative_image_url": reps.get(int(c.class_id)),
            "created_at": c.created_at.isoformat(),
        }
        for c in classes
    ]
    payload = {"page": page, "page_size": page_size, "total": total, "dataset_id": ds_id, "items": items}
    log_event("service.catalog.list_classes", {"page": page, "page_size": page_size, "dataset_id": ds_id}, {"total": total, "returned": len(items)}, (time.perf_counter() - t0) * 1000)
    return payload


def get_classes_summary_service(db: Session, dataset_id: int | None = None) -> dict[str, Any]:
    """計算資料集（預設使用中）的類別數、樣本總數、待核准數與容易混淆的組合數。"""
    t0 = time.perf_counter()
    ds_id = resolve_dataset_id(db, dataset_id)
    class_count = int(
        db.execute(
            scope_to_dataset(select(func.count()).select_from(PartClass).where(PartClass.status == "active"), ds_id)
        ).scalar_one()
    )
    sample_count = int(
        db.execute(
            scope_to_dataset(
                select(func.count())
                .select_from(SampleImage)
                .join(PartClass, PartClass.class_id == SampleImage.class_id)
                .where(PartClass.status == "active"),
                ds_id,
            )
        ).scalar_one()
    )
    pending_candidates = int(
        db.execute(select(func.count()).select_from(Candidate).where(Candidate.status == "pending")).scalar_one()
    )

    model_name = get_active_image_model_name(db)
    protos = _load_proto_map(db, model_name, ds_id)
    cids = sorted(protos.keys())
    confusing_pairs = 0
    if len(cids) >= 2:
        mat = np.vstack([protos[c] for c in cids])
        sim_mat = mat @ mat.T
        upper = np.triu(sim_mat, k=1)
        confusing_pairs = int(np.sum(upper >= CONFUSION_PAIR_THRESHOLD))

    payload = {
        "class_count": class_count,
        "sample_count": sample_count,
        "pending_candidates": pending_candidates,
        "confusing_pair_count": confusing_pairs,
        "confusion_threshold": CONFUSION_PAIR_THRESHOLD,
        "image_model": model_name,
        "dataset_id": ds_id,
    }
    log_event("service.catalog.summary", {"dataset_id": dataset_id}, payload, (time.perf_counter() - t0) * 1000)
    return payload


def get_class_detail_service(db: Session, class_id: int, top_confusing: int = 5) -> dict[str, Any]:
    """取得單一類別的所有樣本照片清單與最容易混淆的已知類別。"""
    t0 = time.perf_counter()
    pcls = db.get(PartClass, class_id)
    if pcls is None or pcls.status != "active":
        raise AppError(
            ERR_CLASS_NOT_FOUND.code,
            ERR_CLASS_NOT_FOUND.message,
            ERR_CLASS_NOT_FOUND.hint,
            ERR_CLASS_NOT_FOUND.status_code,
        )

    samples = (
        db.execute(
            select(SampleImage)
            .where(SampleImage.class_id == class_id)
            .order_by(SampleImage.sample_id.asc())
        )
        .scalars()
        .all()
    )
    sample_items = [
        {
            "sample_id": int(s.sample_id),
            "image_url": f"/api/files/{s.file_path}",
            "source": str(s.source),
            "created_at": s.created_at.isoformat(),
        }
        for s in samples
    ]

    model_name = get_active_image_model_name(db)
    protos = _load_proto_map(db, model_name, int(pcls.dataset_id))
    confusing: list[dict[str, Any]] = []
    target_vec = protos.get(int(class_id))
    if target_vec is not None:
        scored: list[tuple[float, int]] = []
        for other_cid, other_vec in protos.items():
            if other_cid == int(class_id):
                continue
            sim = max(0.0, min(1.0, float(np.dot(target_vec, other_vec))))
            if sim >= CONFUSION_PAIR_THRESHOLD:
                scored.append((sim, other_cid))
        scored.sort(key=lambda item: (-item[0], item[1]))
        top_scored = scored[:top_confusing]
        _cnts, reps = _load_rep_images_and_counts(db, [cid for _s, cid in top_scored])
        for sim, other_cid in top_scored:
            confusing.append(
                {
                    "class_id": other_cid,
                    "similarity": round(sim, 6),
                    "similarity_pct": int(round(sim * 100)),
                    "level": "very_similar" if sim >= 0.90 else "similar",
                    "representative_image_url": reps.get(other_cid),
                }
            )

    payload = {
        "class_id": int(pcls.class_id),
        "dataset_id": int(pcls.dataset_id),
        "source_label": pcls.source_label,
        "sample_count": len(sample_items),
        "representative_image_url": sample_items[0]["image_url"] if sample_items else None,
        "created_at": pcls.created_at.isoformat(),
        "samples": sample_items,
        "confusing_classes": confusing,
    }
    log_event(
        "service.catalog.detail",
        {"class_id": class_id},
        {"sample_count": len(sample_items), "confusing_count": len(confusing)},
        (time.perf_counter() - t0) * 1000,
    )
    return payload
