"""資料集清單、切換使用中資料集與刪除服務。"""

from __future__ import annotations

import shutil
import time
from typing import Any

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.orm import Session

from app.applog import log_event
from app.config import get_settings
from app.db.models import (
    VECTOR_TABLES_BY_MODEL,
    Candidate,
    Dataset,
    Detection,
    ExpectedItem,
    ExpectedList,
    PartClass,
    SampleImage,
)
from app.errors_catalog import ERR_DATASET_IN_USE, ERR_DATASET_NOT_FOUND, ERR_DATASET_NOT_READY, app_error
from app.services.inspection_classify import commit_and_log


def _count_by_dataset(db: Session, stmt) -> dict[int, int]:
    return {int(k): int(v) for k, v in db.execute(stmt).all()}


def serialize_datasets(db: Session, rows: list[Dataset]) -> list[dict[str, Any]]:
    """組成資料集物件（含類別數、樣本數、工單數）。"""
    classes = _count_by_dataset(
        db, select(PartClass.dataset_id, func.count()).where(PartClass.status == "active").group_by(PartClass.dataset_id)
    )
    samples = _count_by_dataset(
        db,
        select(PartClass.dataset_id, func.count())
        .select_from(SampleImage)
        .join(PartClass, PartClass.class_id == SampleImage.class_id)
        .where(PartClass.status == "active")
        .group_by(PartClass.dataset_id),
    )
    orders = _count_by_dataset(db, select(ExpectedList.dataset_id, func.count()).group_by(ExpectedList.dataset_id))
    return [
        {
            "dataset_id": int(ds.dataset_id),
            "name": str(ds.name),
            "description": ds.description,
            "source": str(ds.source),
            "status": str(ds.status),
            "status_message": ds.status_message,
            "is_active": bool(ds.is_active),
            "class_count": classes.get(int(ds.dataset_id), 0),
            "sample_count": samples.get(int(ds.dataset_id), 0),
            "order_count": orders.get(int(ds.dataset_id), 0),
            "created_at": ds.created_at.isoformat() if ds.created_at is not None else None,
        }
        for ds in rows
    ]


def list_datasets_service(db: Session) -> dict[str, Any]:
    """依編號列出所有資料集。"""
    t0 = time.perf_counter()
    rows = list(db.execute(select(Dataset).order_by(Dataset.dataset_id.asc())).scalars().all())
    items = serialize_datasets(db, rows)
    log_event("service.dataset.list", None, {"count": len(items)}, (time.perf_counter() - t0) * 1000)
    return {"items": items}


def _require(db: Session, dataset_id: int, *, lock: bool = False) -> Dataset:
    ds = db.get(Dataset, int(dataset_id), with_for_update=lock)
    if ds is None:
        raise app_error(ERR_DATASET_NOT_FOUND)
    return ds


def activate_dataset_service(db: Session, dataset_id: int) -> dict[str, Any]:
    """將資料集設為使用中（同時只有一個）；尚未匯入完成者拒絕。"""
    t0 = time.perf_counter()
    ds = _require(db, dataset_id, lock=True)
    if ds.status != "ready":
        raise app_error(ERR_DATASET_NOT_READY)
    logs: list[tuple[str, object, str]] = []
    if not ds.is_active:
        prev = db.execute(select(Dataset.dataset_id).where(Dataset.is_active.is_(True))).scalars().all()
        db.execute(update(Dataset).where(Dataset.is_active.is_(True)).values(is_active=False))
        db.flush()
        ds.is_active = True
        logs = [("dataset", int(p), "update") for p in prev] + [("dataset", int(ds.dataset_id), "update")]
    commit_and_log(db, logs)
    db.refresh(ds)
    payload = serialize_datasets(db, [ds])[0]
    log_event("service.dataset.activate", {"dataset_id": dataset_id}, {"name": payload["name"]}, (time.perf_counter() - t0) * 1000)
    return payload


def _dataset_referenced(db: Session, dataset_id: int, class_ids: list[int]) -> bool:
    if db.execute(select(ExpectedList.list_id).where(ExpectedList.dataset_id == dataset_id).limit(1)).first():
        return True
    if not class_ids:
        return False
    checks = (
        select(Detection.detection_id).where(Detection.class_id.in_(class_ids)),
        select(ExpectedItem.list_id).where(ExpectedItem.class_id.in_(class_ids)),
        select(Candidate.candidate_id).where(
            or_(Candidate.nearest_class_id.in_(class_ids), Candidate.result_class_id.in_(class_ids))
        ),
        select(PartClass.class_id).where(PartClass.merged_into.in_(class_ids), PartClass.dataset_id != dataset_id),
    )
    return any(db.execute(stmt.limit(1)).first() is not None for stmt in checks)


def delete_dataset_service(db: Session, dataset_id: int) -> dict[str, Any]:
    """刪除資料集與其類別、樣本、特徵向量與樣本檔案；使用中、內建、匯入中或已被引用者拒絕。"""
    t0 = time.perf_counter()
    ds = _require(db, dataset_id, lock=True)
    class_ids = [int(c) for c in db.execute(select(PartClass.class_id).where(PartClass.dataset_id == ds.dataset_id)).scalars()]
    if ds.is_active or ds.source == "builtin" or ds.status == "importing" or _dataset_referenced(db, int(ds.dataset_id), class_ids):
        raise app_error(ERR_DATASET_IN_USE)
    sample_rows = db.execute(select(SampleImage.sample_id, SampleImage.file_path).where(SampleImage.class_id.in_(class_ids))).all()
    sample_ids = [int(sid) for sid, _f in sample_rows]
    for sample_tbl, proto_tbl, _det_tbl in VECTOR_TABLES_BY_MODEL.values():
        if sample_ids:
            db.execute(delete(sample_tbl).where(sample_tbl.sample_id.in_(sample_ids)))
        if class_ids:
            db.execute(delete(proto_tbl).where(proto_tbl.class_id.in_(class_ids)))
    if class_ids:
        db.execute(delete(SampleImage).where(SampleImage.class_id.in_(class_ids)))
        db.execute(update(PartClass).where(PartClass.class_id.in_(class_ids)).values(merged_into=None))
        db.execute(delete(PartClass).where(PartClass.class_id.in_(class_ids)))
    db.delete(ds)
    logs: list[tuple[str, object, str]] = [("sample_image", sid, "delete") for sid in sample_ids]
    logs += [("part_class", cid, "delete") for cid in class_ids] + [("dataset", int(dataset_id), "delete")]
    commit_and_log(db, logs)
    data_root = get_settings().data_path
    shutil.rmtree(data_root / "samples" / f"ds{int(dataset_id)}", ignore_errors=True)
    for _sid, rel in sample_rows:  # 樣本可能另存於其他位置（例如之後併入的使用者樣本）
        if str(rel).startswith("samples/"):
            (data_root / str(rel)).unlink(missing_ok=True)
    log_event(
        "service.dataset.delete",
        {"dataset_id": dataset_id},
        {"classes": len(class_ids), "samples": len(sample_ids)},
        (time.perf_counter() - t0) * 1000,
    )
    return {"deleted": True, "dataset_id": int(dataset_id)}
