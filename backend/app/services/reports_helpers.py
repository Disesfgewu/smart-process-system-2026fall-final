"""檢驗紀錄查詢與報表輔助函式：期間解析、脈絡批次載入與結構化明細。"""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date, datetime, time as dt_time, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Detection, ExpectedItem, ExpectedList, Inspection
from app.services.inspection_confirm import confirmation_fields
from app.errors import ERR_INVALID_PERIOD, AppError

RESULT_LABELS = {
    "match": "相符",
    "mismatch": "不符",
    "undetermined": "不確定",
}


def resolve_period_bounds(
    period: str = "today",
    start_date: str | None = None,
    end_date: str | None = None,
) -> tuple[datetime, datetime, str]:
    """將期間代號或起訖日期解析為含時區之時間範圍 (start_dt, end_dt, label)。"""
    now = datetime.now().astimezone()
    tz = now.tzinfo
    if start_date or end_date:
        try:
            sd = date.fromisoformat(start_date) if start_date else date(1970, 1, 1)
            ed = date.fromisoformat(end_date) if end_date else now.date()
        except ValueError as exc:
            raise AppError(
                ERR_INVALID_PERIOD.code,
                ERR_INVALID_PERIOD.message,
                ERR_INVALID_PERIOD.hint,
                ERR_INVALID_PERIOD.status_code,
            ) from exc
        start_dt = datetime.combine(sd, dt_time.min, tzinfo=tz)
        end_dt = datetime.combine(ed, dt_time.max, tzinfo=tz)
        if start_dt > end_dt:
            raise AppError(
                ERR_INVALID_PERIOD.code,
                ERR_INVALID_PERIOD.message,
                ERR_INVALID_PERIOD.hint,
                ERR_INVALID_PERIOD.status_code,
            )
        return start_dt, end_dt, f"{sd.isoformat()}_{ed.isoformat()}"

    today_start = datetime.combine(now.date(), dt_time.min, tzinfo=tz)
    if period == "today":
        return today_start, now, "today"
    if period == "week":
        return today_start - timedelta(days=6), now, "week"
    if period == "month":
        return today_start - timedelta(days=29), now, "month"

    raise AppError(
        ERR_INVALID_PERIOD.code,
        ERR_INVALID_PERIOD.message,
        ERR_INVALID_PERIOD.hint,
        ERR_INVALID_PERIOD.status_code,
    )


def fetch_context_maps(
    db: Session,
    inspections: list[Inspection],
) -> tuple[dict[int, str], dict[int, dict[int, int]], dict[int, list[Detection]]]:
    list_ids = sorted({int(i.list_id) for i in inspections if i.list_id is not None})
    insp_ids = [int(i.inspection_id) for i in inspections]

    list_codes: dict[int, str] = {}
    expected_by_list: dict[int, dict[int, int]] = defaultdict(dict)
    if list_ids:
        for el in db.execute(select(ExpectedList).where(ExpectedList.list_id.in_(list_ids))).scalars().all():
            list_codes[int(el.list_id)] = str(el.code)
        for item in db.execute(select(ExpectedItem).where(ExpectedItem.list_id.in_(list_ids))).scalars().all():
            expected_by_list[int(item.list_id)][int(item.class_id)] = int(item.quantity)

    dets_by_insp: dict[int, list[Detection]] = defaultdict(list)
    if insp_ids:
        dets = (
            db.execute(
                select(Detection)
                .where(Detection.inspection_id.in_(insp_ids))
                .order_by(Detection.detection_id.asc())
            )
            .scalars()
            .all()
        )
        for d in dets:
            dets_by_insp[int(d.inspection_id)].append(d)

    return list_codes, expected_by_list, dets_by_insp


def build_inspection_breakdown(
    expected_counts: dict[int, int] | None,
    dets: list[Detection],
) -> tuple[dict[str, Any], dict[int, int], int]:
    """回傳純結構化比對明細（不含畫面展示字串），並回傳各類短少數與未見數量。"""
    known_counts: Counter[int] = Counter()
    unseen_count = 0
    uncertain_count = 0
    for d in dets:
        if d.decision == "known" and d.class_id is not None:
            known_counts[int(d.class_id)] += 1
        elif d.decision == "unseen":
            unseen_count += 1
        elif d.decision == "uncertain":
            uncertain_count += 1

    shortages: dict[int, int] = {}
    extras: dict[int, int] = {}
    if expected_counts is not None:
        for cid in sorted(expected_counts.keys()):
            diff = expected_counts[cid] - known_counts.get(cid, 0)
            if diff > 0:
                shortages[cid] = diff
        for cid in sorted(known_counts.keys()):
            extra = known_counts[cid] - expected_counts.get(cid, 0)
            if extra > 0:
                extras[cid] = extra
        matched_ids = (
            sorted(expected_counts.keys())
            if not shortages and not extras and unseen_count == 0 and uncertain_count == 0
            else []
        )
    else:
        matched_ids = []

    details = {
        "has_expected_list": expected_counts is not None,
        "matched_class_ids": matched_ids,
        "shortages": [{"class_id": cid, "count": cnt} for cid, cnt in sorted(shortages.items())],
        "extras": [{"class_id": cid, "count": cnt} for cid, cnt in sorted(extras.items())],
        "unseen_count": unseen_count,
        "uncertain_count": uncertain_count,
        "total_detections": len(dets),
    }
    return details, shortages, unseen_count


def format_csv_summary(details: dict[str, Any]) -> str:
    """僅供匯出 CSV 報表檔案使用的繁體中文摘要格式。"""
    if not details["has_expected_list"]:
        base = f"未指定工單，共找到 {details['total_detections']} 個零件"
        if details["unseen_count"] > 0:
            return base + f"（含 {details['unseen_count']} 個沒看過的零件）"
        if details["uncertain_count"] > 0:
            return base + f"（含 {details['uncertain_count']} 個不確定零件）"
        return base

    parts = [f"類別 {s['class_id']} 少 {s['count']} 個" for s in details["shortages"]]
    parts.extend(f"類別 {e['class_id']} 多 {e['count']} 個" for e in details["extras"])
    if details["unseen_count"] > 0:
        parts.append(f"多出 {details['unseen_count']} 個沒看過的零件")
    if details["uncertain_count"] > 0:
        parts.append(f"有 {details['uncertain_count']} 個零件不確定")
    if not parts:
        cids = "、".join(str(cid) for cid in details["matched_class_ids"])
        return f"類別 {cids} 數量都正確" if cids else "檢驗結果與工單相符"
    return "；".join(parts)
