"""辨識範圍（資料集）解析：決定一次辨識、查詢或核准應使用哪個資料集的類別。

規則：
- 檢驗有指定工單 → 使用該工單所屬資料集；否則使用目前「使用中」的資料集。
- 新類別候選的資料集＝其最相近已知類別（nearest_class_id）所屬資料集，
  因為候選歸群與最相近類別都是在當次辨識的資料集範圍內計算；無最相近類別時退回使用中資料集。
- 尚無任何資料集（舊資料庫未遷移前的過渡狀態）時回傳 None，代表不限制範圍。
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Candidate, Dataset, ExpectedList, Inspection, PartClass


def get_active_dataset(db: Session) -> Dataset | None:
    """回傳目前使用中的資料集（最多一筆）。"""
    return db.execute(select(Dataset).where(Dataset.is_active.is_(True))).scalars().first()


def get_active_dataset_id(db: Session) -> int | None:
    """回傳目前使用中的資料集編號；沒有時為 None。"""
    ds = get_active_dataset(db)
    return int(ds.dataset_id) if ds is not None else None


def get_active_dataset_brief(db: Session) -> dict[str, Any] | None:
    """回傳使用中資料集的 {dataset_id, name}，供健康檢查等摘要使用。"""
    ds = get_active_dataset(db)
    return {"dataset_id": int(ds.dataset_id), "name": str(ds.name)} if ds is not None else None


def resolve_dataset_id(db: Session, dataset_id: int | None) -> int | None:
    """明確給定時直接使用，否則使用目前使用中的資料集。"""
    return int(dataset_id) if dataset_id is not None else get_active_dataset_id(db)


def dataset_id_for_list(db: Session, list_id: int | None) -> int | None:
    """工單所屬資料集；未指定工單時回傳使用中資料集。"""
    if list_id is not None:
        el = db.get(ExpectedList, int(list_id))
        if el is not None:
            return int(el.dataset_id)
    return get_active_dataset_id(db)


def dataset_id_for_inspection(db: Session, inspection_id: int | None) -> int | None:
    """檢驗綁定工單時用工單的資料集，否則用使用中資料集。"""
    insp = db.get(Inspection, int(inspection_id)) if inspection_id is not None else None
    return dataset_id_for_list(db, insp.list_id if insp is not None else None)


def dataset_id_for_class(db: Session, class_id: int | None) -> int | None:
    """類別所屬資料集；找不到類別時回傳使用中資料集。"""
    pcls = db.get(PartClass, int(class_id)) if class_id is not None else None
    return int(pcls.dataset_id) if pcls is not None else get_active_dataset_id(db)


def dataset_id_for_candidate(db: Session, cand: Candidate) -> int | None:
    """候選所屬資料集＝最相近已知類別的資料集；沒有最相近類別時用使用中資料集。"""
    return dataset_id_for_class(db, cand.nearest_class_id)


def dataset_name_map(db: Session) -> dict[int, str]:
    """資料集編號對名稱。"""
    return {int(i): str(n) for i, n in db.execute(select(Dataset.dataset_id, Dataset.name)).all()}


def scope_to_dataset(stmt, dataset_id: int | None):
    """在已 join PartClass 的查詢上加上資料集條件（None 表示不限制）。"""
    return stmt if dataset_id is None else stmt.where(PartClass.dataset_id == int(dataset_id))
