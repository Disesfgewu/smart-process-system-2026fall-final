"""工單管理服務：列出、建立、修改品項、刪除（工單管理頁使用；MCP 查詢工單仍走 expected_list）。"""

from __future__ import annotations

import time
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.applog import log_event
from app.db.models import Dataset, ExpectedItem, ExpectedList, Inspection, PartClass
from app.errors_catalog import (
    ERR_DATASET_NOT_FOUND,
    ERR_EXPECTED_LIST_CODE_TAKEN,
    ERR_EXPECTED_LIST_IN_USE,
    ERR_EXPECTED_LIST_INVALID,
    app_error,
)
from app.services.dataset_scope import dataset_name_map
from app.services.expected_list import get_expected_list_service
from app.services.inspection_classify import commit_and_log
from app.services.order_progress import order_progress_map

MAX_CODE_LENGTH = 40


def is_positive_int(value: Any) -> bool:
    """是否為正整數（排除布林與字串）。"""
    return type(value) is int and value > 0


def normalize_order_code(code: Any) -> str:
    """檢查工單編號：非空白、不超過 40 字；回傳去除前後空白的編號。"""
    text = code.strip() if isinstance(code, str) else ""
    if not text or len(text) > MAX_CODE_LENGTH:
        raise app_error(ERR_EXPECTED_LIST_INVALID, f"工單編號不可空白且不可超過 {MAX_CODE_LENGTH} 個字")
    return text


def find_order_by_code(db: Session, code: str) -> ExpectedList | None:
    """不分大小寫依編號找工單。"""
    needle = (code or "").strip().lower()
    return db.execute(select(ExpectedList).where(func.lower(ExpectedList.code) == needle)).scalars().first()


def require_dataset(db: Session, dataset_id: Any) -> Dataset:
    """確認資料集存在。"""
    ds = db.get(Dataset, dataset_id) if type(dataset_id) is int else None
    if ds is None:
        raise app_error(ERR_DATASET_NOT_FOUND)
    return ds


def active_class_ids_in_dataset(db: Session, dataset_id: int) -> set[int]:
    """資料集內使用中的類別編號。"""
    rows = db.execute(
        select(PartClass.class_id).where(PartClass.dataset_id == dataset_id, PartClass.status == "active")
    ).scalars().all()
    return {int(c) for c in rows}


def validate_order_items(db: Session, dataset_id: int, items: Any) -> list[tuple[int, int]]:
    """檢查品項：非空、數量為正整數、類別不重複且都是該資料集的使用中類別。"""
    if not isinstance(items, list) or not items:
        raise app_error(ERR_EXPECTED_LIST_INVALID, "工單至少要有 1 個品項")
    parsed: list[tuple[int, int]] = []
    for it in items:
        cid = it.get("class_id") if isinstance(it, dict) else None
        qty = it.get("quantity") if isinstance(it, dict) else None
        if type(cid) is not int or not is_positive_int(qty):
            raise app_error(ERR_EXPECTED_LIST_INVALID, "每個品項都要有類別編號 class_id 與正整數數量 quantity")
        parsed.append((cid, qty))
    ids = [cid for cid, _q in parsed]
    dups = sorted({cid for cid in ids if ids.count(cid) > 1})
    if dups:
        raise app_error(ERR_EXPECTED_LIST_INVALID, f"類別編號重複：{', '.join(map(str, dups))}")
    bad = sorted(set(ids) - active_class_ids_in_dataset(db, dataset_id))
    if bad:
        raise app_error(
            ERR_EXPECTED_LIST_INVALID, f"這些類別編號不是此資料集的使用中類別：{', '.join(map(str, bad))}"
        )
    return parsed


def serialize_orders(db: Session, lists: list[ExpectedList]) -> list[dict[str, Any]]:
    """組成工單管理頁的工單物件（品項、總數、資料集名稱、檢驗次數）。"""
    ids = [int(el.list_id) for el in lists]
    by_list: dict[int, list[dict[str, int]]] = {}
    insp_counts: dict[int, int] = {}
    if ids:
        for it in db.execute(
            select(ExpectedItem).where(ExpectedItem.list_id.in_(ids)).order_by(ExpectedItem.class_id.asc())
        ).scalars():
            by_list.setdefault(int(it.list_id), []).append({"class_id": int(it.class_id), "quantity": int(it.quantity)})
        insp_counts = {
            int(lid): int(n)
            for lid, n in db.execute(
                select(Inspection.list_id, func.count()).where(Inspection.list_id.in_(ids)).group_by(Inspection.list_id)
            ).all()
        }
    names = dataset_name_map(db)
    progress = order_progress_map(db, {lid: by_list.get(lid, []) for lid in ids})
    return [
        {
            "code": str(el.code),
            "dataset_id": int(el.dataset_id),
            "dataset_name": names.get(int(el.dataset_id), ""),
            "total_quantity": sum(i["quantity"] for i in by_list.get(int(el.list_id), [])),
            "items": by_list.get(int(el.list_id), []),
            "inspection_count": insp_counts.get(int(el.list_id), 0),
            "progress": progress[int(el.list_id)],
        }
        for el in lists
    ]


def list_work_orders_service(db: Session, dataset_id: int | None = None) -> dict[str, Any]:
    """列出工單（可依資料集篩選），依編號排序。"""
    t0 = time.perf_counter()
    stmt = select(ExpectedList).order_by(ExpectedList.code.asc())
    if dataset_id is not None:
        stmt = stmt.where(ExpectedList.dataset_id == int(dataset_id))
    items = serialize_orders(db, list(db.execute(stmt).scalars().all()))
    log_event("service.work_order.list", {"dataset_id": dataset_id}, {"count": len(items)}, (time.perf_counter() - t0) * 1000)
    return {"items": items}


def _load_order(db: Session, code: str) -> ExpectedList:
    el = find_order_by_code(db, code)
    if el is None:
        get_expected_list_service(db, code)  # 一律拋出 expected_list_not_found（含最接近的編號提示）
        raise AssertionError("unreachable")
    return el


def get_work_order_service(db: Session, code: str) -> dict[str, Any]:
    """依編號取得單一工單（管理頁格式）。"""
    t0 = time.perf_counter()
    payload = serialize_orders(db, [_load_order(db, code)])[0]
    log_event("service.work_order.get", {"code": code}, {"items": len(payload["items"])}, (time.perf_counter() - t0) * 1000)
    return payload


def create_work_order_service(db: Session, code: Any, dataset_id: Any, items: Any) -> dict[str, Any]:
    """建立工單：編號不分大小寫唯一、品項須為該資料集的使用中類別。"""
    t0 = time.perf_counter()
    norm = normalize_order_code(code)
    ds = require_dataset(db, dataset_id)
    if find_order_by_code(db, norm) is not None:
        raise app_error(ERR_EXPECTED_LIST_CODE_TAKEN)
    parsed = validate_order_items(db, int(ds.dataset_id), items)
    el = ExpectedList(code=norm, dataset_id=int(ds.dataset_id))
    db.add(el)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise app_error(ERR_EXPECTED_LIST_CODE_TAKEN) from exc
    logs: list[tuple[str, object, str]] = [("expected_list", int(el.list_id), "insert")]
    for cid, qty in parsed:
        db.add(ExpectedItem(list_id=int(el.list_id), class_id=cid, quantity=qty))
        logs.append(("expected_item", f"{el.list_id}:{cid}", "insert"))
    commit_and_log(db, logs)
    payload = serialize_orders(db, [el])[0]
    log_event("service.work_order.create", {"code": norm, "dataset_id": dataset_id}, {"list_id": int(el.list_id)}, (time.perf_counter() - t0) * 1000)
    return payload


def update_work_order_service(db: Session, code: str, items: Any) -> dict[str, Any]:
    """以新品項整批取代工單品項（資料集不變）。"""
    t0 = time.perf_counter()
    el = _load_order(db, code)
    parsed = validate_order_items(db, int(el.dataset_id), items)
    logs: list[tuple[str, object, str]] = []
    for old in db.execute(select(ExpectedItem).where(ExpectedItem.list_id == el.list_id)).scalars().all():
        db.delete(old)
        logs.append(("expected_item", f"{el.list_id}:{old.class_id}", "delete"))
    db.flush()
    for cid, qty in parsed:
        db.add(ExpectedItem(list_id=int(el.list_id), class_id=cid, quantity=qty))
        logs.append(("expected_item", f"{el.list_id}:{cid}", "insert"))
    commit_and_log(db, logs)
    payload = serialize_orders(db, [el])[0]
    log_event("service.work_order.update", {"code": code}, {"items": len(parsed)}, (time.perf_counter() - t0) * 1000)
    return payload


def delete_work_order_service(db: Session, code: str) -> dict[str, Any]:
    """刪除工單；已有檢驗引用時拒絕。"""
    t0 = time.perf_counter()
    el = _load_order(db, code)
    used = db.execute(select(func.count()).select_from(Inspection).where(Inspection.list_id == el.list_id)).scalar_one()
    if int(used) > 0:
        raise app_error(ERR_EXPECTED_LIST_IN_USE)
    real_code, list_id = str(el.code), int(el.list_id)
    db.delete(el)  # expected_item 以 ON DELETE CASCADE 一併刪除
    commit_and_log(db, [("expected_list", list_id, "delete")])
    log_event("service.work_order.delete", {"code": code}, {"list_id": list_id}, (time.perf_counter() - t0) * 1000)
    return {"deleted": True, "code": real_code}
