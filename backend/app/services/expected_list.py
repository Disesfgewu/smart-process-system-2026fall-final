"""工單（預期清單）查詢與最接近編號建議服務（SPEC 第 6.1、6.3 節）。"""

from __future__ import annotations

import difflib
import time
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.applog import log_event
from app.db.models import ExpectedItem, ExpectedList, Inspection
from app.errors import ERR_EXPECTED_LIST_NOT_FOUND, AppError
from app.services.dataset_scope import dataset_name_map
from app.services.order_progress import order_progress_map
from app.services.tool_audit import check_tool_enabled


def resolve_classify_list_id(db: Session, inspection_id: int, expected_list_code: str | None) -> int | None:
    """MCP 分類讀取明示或既有工單前，強制檢查工單工具是否啟用。"""
    if expected_list_code is not None and str(expected_list_code).strip():
        check_tool_enabled(db, "get_expected_list")
        exp = get_expected_list_service(db, str(expected_list_code))
        return int(exp["list_id"])
    insp = db.get(Inspection, int(inspection_id))
    if insp is not None and insp.list_id is not None:
        check_tool_enabled(db, "get_expected_list")
        return int(insp.list_id)
    return None


def find_nearest_expected_codes(db: Session, code: str, limit: int = 3) -> list[str]:
    """依字串相似度從既有工單挑出最接近的前幾名編號。"""
    needle = (code or "").strip().lower()
    all_codes = list(db.execute(select(ExpectedList.code).order_by(ExpectedList.code.asc())).scalars().all())
    if not all_codes:
        return []
    scored = sorted(
        all_codes,
        key=lambda c: (-difflib.SequenceMatcher(None, needle, str(c).lower()).ratio(), str(c)),
    )
    return [str(c) for c in scored[:limit]]


def get_expected_list_service(db: Session, code: str) -> dict[str, Any]:
    """依工單編號查詢應有類別與數量；找不到時於 hint 回傳最接近的三個編號。"""
    t0 = time.perf_counter()
    normalized = (code or "").strip()
    if not normalized:
        nearest = find_nearest_expected_codes(db, "", limit=3)
        hint = (
            f"最接近的三個工單編號：{', '.join(nearest)}，請使用者確認"
            if nearest
            else "目前尚無任何工單資料，請先確認工單編號"
        )
        raise AppError(
            ERR_EXPECTED_LIST_NOT_FOUND.code,
            ERR_EXPECTED_LIST_NOT_FOUND.message,
            hint,
            ERR_EXPECTED_LIST_NOT_FOUND.status_code,
        )

    exp = (
        db.execute(select(ExpectedList).where(func.lower(ExpectedList.code) == normalized.lower()))
        .scalars()
        .first()
    )
    if exp is None:
        nearest = find_nearest_expected_codes(db, normalized, limit=3)
        hint = (
            f"最接近的三個工單編號：{', '.join(nearest)}，請使用者確認"
            if nearest
            else "目前尚無任何工單資料，請先確認工單編號"
        )
        raise AppError(
            ERR_EXPECTED_LIST_NOT_FOUND.code,
            ERR_EXPECTED_LIST_NOT_FOUND.message,
            hint,
            ERR_EXPECTED_LIST_NOT_FOUND.status_code,
        )

    rows = (
        db.execute(
            select(ExpectedItem)
            .where(ExpectedItem.list_id == int(exp.list_id))
            .order_by(ExpectedItem.class_id.asc())
        )
        .scalars()
        .all()
    )
    items = [{"class_id": int(r.class_id), "quantity": int(r.quantity)} for r in rows]
    payload = {
        "list_id": int(exp.list_id),
        "code": str(exp.code),
        "dataset_id": int(exp.dataset_id),
        "dataset": dataset_name_map(db).get(int(exp.dataset_id)),
        "total_quantity": sum(it["quantity"] for it in items),
        "items": items,
    }
    log_event(
        "service.expected_list.get",
        {"code": normalized},
        {"list_id": int(exp.list_id), "item_count": len(items)},
        (time.perf_counter() - t0) * 1000,
    )
    return payload


def list_expected_lists_service(db: Session, class_id: int | None = None) -> dict[str, Any]:
    """列出所有工單與其品項；帶 class_id 時只列出含有該類別的工單。"""
    t0 = time.perf_counter()
    lists = db.execute(select(ExpectedList).order_by(ExpectedList.code.asc())).scalars().all()
    items = db.execute(select(ExpectedItem).order_by(ExpectedItem.class_id.asc())).scalars().all()
    by_list: dict[int, list[dict[str, int]]] = {}
    for it in items:
        by_list.setdefault(int(it.list_id), []).append({"class_id": int(it.class_id), "quantity": int(it.quantity)})
    names = dataset_name_map(db)
    picked = [
        el for el in lists
        if class_id is None or any(i["class_id"] == int(class_id) for i in by_list.get(int(el.list_id), []))
    ]
    progress = order_progress_map(db, {int(el.list_id): by_list.get(int(el.list_id), []) for el in picked})
    orders = [
        {
            "code": str(el.code), "dataset": names.get(int(el.dataset_id)), "items": by_list.get(int(el.list_id), []),
            # 點交進度：已人工確認的照片加總後，各類別還差幾個（none＝尚未點交、partial＝還差、complete＝已到齊）
            "progress": {
                "status": progress[int(el.list_id)]["status"],
                "missing": [
                    {"class_id": ln["class_id"], "missing": ln["missing"]}
                    for ln in progress[int(el.list_id)]["lines"] if ln["missing"] > 0
                ],
            },
        }
        for el in picked
    ]
    payload: dict[str, Any] = {"order_count": len(orders), "orders": orders}
    if class_id is not None:
        payload["class_id"] = int(class_id)
    log_event(
        "service.expected_list.list",
        {"class_id": class_id},
        {"order_count": len(orders)},
        (time.perf_counter() - t0) * 1000,
    )
    return payload


def query_expected_lists_service(db: Session, code: str | None = None, class_id: int | None = None) -> dict[str, Any]:
    """工單工具入口：給工單編號時查單一工單，否則列出工單（可依類別篩選）。"""
    if code is not None:
        return get_expected_list_service(db, str(code))
    return list_expected_lists_service(db, class_id=class_id)

