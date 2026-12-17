"""list_classes 唯讀工具：讓助理能回答「目前有哪些類別、各有什麼特徵」（計畫書八個工具之外的擴充）。

類別依計畫書研究範圍只以編號表示、不對應料號或名稱，因此本工具只提供系統內可查證的
數據：樣本數、判定門檻、容易混淆的類別與來源，不提供也不推測零件名稱或用途。
"""

from __future__ import annotations

import time
from typing import Any

import numpy as np
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.applog import log_event
from app.db.models import Dataset, PartClass, SampleImage
from app.errors import ERR_CLASS_NOT_FOUND, AppError
from app.services.catalog import CONFUSION_PAIR_THRESHOLD
from app.services.dataset_scope import dataset_id_for_class, get_active_dataset_id, scope_to_dataset
from app.services.vision_db import get_active_image_model_name, load_active_prototypes

MIN_RECOMMENDED_SAMPLES = 3


def _confusions(protos: dict[int, np.ndarray], cid: int, top: int) -> list[dict[str, Any]]:
    """依代表特徵餘弦相似度列出與 cid 容易混淆（≥ 門檻）的類別。"""
    vec = protos.get(cid)
    if vec is None:
        return []
    scored = sorted(
        ((float(np.dot(vec, other)), ocid) for ocid, other in protos.items() if ocid != cid),
        key=lambda item: (-item[0], item[1]),
    )
    return [
        {"class_id": ocid, "similarity_pct": int(round(max(0.0, min(1.0, sim)) * 100))}
        for sim, ocid in scored[:top]
        if sim >= CONFUSION_PAIR_THRESHOLD
    ]


def _from_dataset(pcls: PartClass) -> bool:
    """T-LESS 匯入（dataset_object_id）或資料集匯入（source_label）的類別視為資料集來源。"""
    return pcls.dataset_object_id is not None or pcls.source_label is not None


def list_classes_tool_service(db: Session, class_id: int | None = None) -> dict[str, Any]:
    """不帶 class_id 時回傳使用中資料集的類別摘要；帶 class_id 時回傳該類別（於其所屬資料集內）細節與最易混淆的類別。"""
    t0 = time.perf_counter()
    model_name = get_active_image_model_name(db)
    ds_id = dataset_id_for_class(db, class_id) if class_id is not None else get_active_dataset_id(db)
    ds_row = db.get(Dataset, ds_id) if ds_id is not None else None
    proto_rows = load_active_prototypes(db, model_name, ds_id)
    protos = {cid: vec for cid, vec, _thr in proto_rows}
    thresholds = {cid: thr for cid, _vec, thr in proto_rows}
    counts = dict(
        db.execute(
            select(SampleImage.class_id, func.count()).group_by(SampleImage.class_id)
        ).all()
    )
    classes = db.execute(
        scope_to_dataset(select(PartClass).where(PartClass.status == "active"), ds_id).order_by(PartClass.class_id.asc())
    ).scalars().all()
    by_id = {int(c.class_id): c for c in classes}

    def describe(cid: int, top: int) -> dict[str, Any]:
        n = int(counts.get(cid, 0))
        return {
            "class_id": cid,
            "sample_count": n,
            "needs_more_samples": n < MIN_RECOMMENDED_SAMPLES,
            "threshold_pct": int(round(thresholds.get(cid, 0.0) * 100)),
            "origin": "dataset" if _from_dataset(by_id[cid]) else "approved_new_class",
            "confusable_with": _confusions(protos, cid, top),
        }

    if class_id is not None:
        if int(class_id) not in by_id:
            raise AppError(
                ERR_CLASS_NOT_FOUND.code,
                ERR_CLASS_NOT_FOUND.message,
                ERR_CLASS_NOT_FOUND.hint,
                ERR_CLASS_NOT_FOUND.status_code,
            )
        payload: dict[str, Any] = {
            "image_model": model_name,
            "dataset": ds_row.name if ds_row is not None else None,
            "class": describe(int(class_id), 5),
        }
    else:
        items = [describe(cid, 2) for cid in sorted(by_id)]
        payload = {
            "image_model": model_name,
            "dataset": ds_row.name if ds_row is not None else None,
            "class_count": len(items),
            "sample_count": int(sum(it["sample_count"] for it in items)),
            "confusion_threshold_pct": int(round(CONFUSION_PAIR_THRESHOLD * 100)),
            "classes": items,
        }
    log_event(
        "service.catalog.list_classes_tool",
        {"class_id": class_id},
        {"class_count": len(by_id), "dataset_id": ds_id},
        (time.perf_counter() - t0) * 1000,
    )
    return payload
