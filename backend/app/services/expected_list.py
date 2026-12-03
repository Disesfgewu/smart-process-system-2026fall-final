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
