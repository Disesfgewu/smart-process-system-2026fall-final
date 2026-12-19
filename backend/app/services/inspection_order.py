"""把沒有指定工單的檢驗歸到既有工單，並依點交進度建議哪些工單還缺這張照片的零件。"""
from __future__ import annotations

import time
from collections import Counter
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.applog import log_event
from app.db.models import Detection, ExpectedItem, ExpectedList, Inspection, PartClass
from app.errors import ERR_EXPECTED_LIST_NOT_FOUND, ERR_RECORD_NOT_FOUND, AppError
from app.services.dataset_scope import get_active_dataset_id
from app.services.inspection_classify import commit_and_log
from app.services.order_progress import order_progress_map
from app.vision.classify import compare_with_expected


def _get_inspection(db: Session, inspection_id: int) -> Inspection:
    insp = db.get(Inspection, inspection_id)
    if insp is None:
        raise AppError(ERR_RECORD_NOT_FOUND.code, ERR_RECORD_NOT_FOUND.message, ERR_RECORD_NOT_FOUND.hint, 404)
    return insp


def _detections(db: Session, inspection_id: int) -> list[Detection]:
    stmt = select(Detection).where(Detection.inspection_id == inspection_id).order_by(Detection.detection_id)
    return list(db.execute(stmt).scalars().all())


def _photo_counts(insp: Inspection, dets: list[Detection]) -> dict[int, int]:
    """人工確認過就用確認數量，否則用系統判為已知的零件數。"""
    if insp.confirmed_counts is not None:
        return {int(k): int(v) for k, v in insp.confirmed_counts.items() if int(v) > 0}
    return dict(Counter(int(d.class_id) for d in dets if d.decision == "known" and d.class_id is not None))


def _class_datasets(db: Session, class_ids: set[int]) -> set[int]:
    if not class_ids:
        return set()
    rows = db.execute(select(PartClass.dataset_id).where(PartClass.class_id.in_(sorted(class_ids)))).scalars().all()
    return {int(r) for r in rows if r is not None}


def _items_by_list(db: Session, list_ids: list[int]) -> dict[int, list[dict[str, int]]]:
    by_list: dict[int, list[dict[str, int]]] = {lid: [] for lid in list_ids}
    if list_ids:
        stmt = select(ExpectedItem).where(ExpectedItem.list_id.in_(list_ids)).order_by(ExpectedItem.class_id)
        for it in db.execute(stmt).scalars().all():
            by_list[int(it.list_id)].append({"class_id": int(it.class_id), "quantity": int(it.quantity)})
    return by_list


def order_suggestions_service(db: Session, inspection_id: int) -> dict[str, Any]:
    """列出可歸入的工單：還缺這張照片零件的排前面，並標出這張可以補幾個。"""
    t0 = time.perf_counter()
    insp = _get_inspection(db, inspection_id)
    counts = _photo_counts(insp, _detections(db, inspection_id))
    datasets = _class_datasets(db, set(counts)) or {d for d in [get_active_dataset_id(db)] if d is not None}
    lists = db.execute(
        select(ExpectedList).where(ExpectedList.dataset_id.in_(sorted(datasets))).order_by(ExpectedList.code)
    ).scalars().all() if len(datasets) == 1 else []
    items = _items_by_list(db, [int(el.list_id) for el in lists])
    progress = order_progress_map(db, items)
    orders = []
    for el in lists:
        prog = progress[int(el.list_id)]
        missing = {ln["class_id"]: ln["missing"] for ln in prog["lines"] if ln["missing"] > 0}
        fills = [{"class_id": c, "count": min(n, missing[c])} for c, n in sorted(counts.items()) if c in missing]
        orders.append({
            "list_id": int(el.list_id), "code": str(el.code), "status": prog["status"],
            "missing_total": prog["missing_total"], "fills": fills,
        })
    orders.sort(key=lambda o: (-sum(f["count"] for f in o["fills"]), o["code"]))
    assigned = db.get(ExpectedList, int(insp.list_id)) if insp.list_id is not None else None
    payload = {
        "inspection_id": inspection_id,
        "assigned_code": str(assigned.code) if assigned is not None else None,
        "photo_counts": {str(k): v for k, v in sorted(counts.items())},
        "orders": orders,
    }
    log_event("service.inspection.order_suggestions", {"inspection_id": inspection_id},
              {"orders": len(orders)}, (time.perf_counter() - t0) * 1000)
    return payload


def assign_inspection_order_service(db: Session, inspection_id: int, list_id: int) -> dict[str, Any]:
    """把沒有指定工單的檢驗歸到工單，並以該工單重新比對整體結果；已歸過的不可改到別張。"""
    insp = _get_inspection(db, inspection_id)
    el = db.get(ExpectedList, int(list_id))
    if el is None:
        raise AppError(ERR_EXPECTED_LIST_NOT_FOUND.code, ERR_EXPECTED_LIST_NOT_FOUND.message,
                       "請從清單中選擇既有的工單", ERR_EXPECTED_LIST_NOT_FOUND.status_code)
    if insp.list_id is not None:
        if int(insp.list_id) == int(list_id):
            return {"inspection_id": inspection_id, "list_id": int(list_id), "code": str(el.code), "result": str(insp.result)}
        current = db.get(ExpectedList, int(insp.list_id))
        raise AppError("inspection_already_assigned",
                       f"這張照片已經歸在工單 {current.code if current else insp.list_id}，不能再改到其他工單。", status_code=409)
    dets = _detections(db, inspection_id)
    known = {int(d.class_id) for d in dets if d.decision == "known" and d.class_id is not None}
    known |= set(_photo_counts(insp, dets))
    if _class_datasets(db, known) - {int(el.dataset_id)}:
        raise AppError("order_dataset_mismatch", f"這張照片的零件類別不屬於工單 {el.code} 的資料集，不能歸入。")
    expected = {it["class_id"]: it["quantity"] for it in _items_by_list(db, [int(list_id)])[int(list_id)]}
    insp.list_id = int(list_id)
    insp.result = compare_with_expected([{"decision": d.decision, "class_id": d.class_id} for d in dets], expected)
    commit_and_log(db, [("inspection", inspection_id, "update")])
    payload = {"inspection_id": inspection_id, "list_id": int(list_id), "code": str(el.code), "result": str(insp.result)}
    log_event("service.inspection.assign_order", {"inspection_id": inspection_id, "list_id": int(list_id)}, payload, 0)
    return payload
