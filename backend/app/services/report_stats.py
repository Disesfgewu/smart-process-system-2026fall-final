"""PDF 報表用的統計：結果分布、時間趨勢、類別分布、短少與人工更正。"""

from __future__ import annotations

import time
from collections import Counter
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.applog import log_event
from app.db.models import Inspection
from app.errors import ERR_NO_INSPECTIONS_IN_RANGE, AppError
from app.services.reports_helpers import (
    RESULT_LABELS,
    build_inspection_breakdown,
    fetch_context_maps,
    format_csv_summary,
    resolve_period_bounds,
)
from app.services.tool_audit import check_tool_enabled

PERIOD_LABELS = {"today": "今日", "week": "最近 7 天", "month": "最近 30 天"}

NO_ORDER_LABEL = "未指定工單"
RESULT_ORDER = ("相符", "不符", "不確定", NO_ORDER_LABEL)


def _system_counts(dets: list[Any]) -> dict[str, int]:
    counts: Counter[str] = Counter()
    for d in dets:
        if d.decision == "known" and d.class_id is not None:
            counts[str(int(d.class_id))] += 1
    return dict(counts)


def _timeline(rows: list[Inspection], start: datetime, end: datetime) -> tuple[str, list[tuple[str, int]]]:
    """一天內依小時、超過一天依日期統計檢驗次數。"""
    local = [r.created_at.astimezone(start.tzinfo) for r in rows]
    if end - start <= timedelta(days=1):
        counts = Counter(t.hour for t in local)
        return "hour", [(f"{h:02d}", counts.get(h, 0)) for h in range(24)]
    counts = Counter(t.date() for t in local)
    days = (end.date() - start.date()).days + 1
    series = [start.date() + timedelta(days=i) for i in range(days)]
    return "day", [(d.strftime("%m/%d"), counts.get(d, 0)) for d in series]


def collect_report_stats(
    db: Session,
    *,
    period: str = "today",
    start_date: str | None = None,
    end_date: str | None = None,
) -> dict[str, Any]:
    """彙整期間內的檢驗資料；沒有紀錄時回傳 ERR_NO_INSPECTIONS_IN_RANGE。"""
    t0 = time.perf_counter()
    start_dt, end_dt, label = resolve_period_bounds(period, start_date, end_date)
    rows = list(
        db.execute(
            select(Inspection)
            .where(Inspection.created_at >= start_dt, Inspection.created_at <= end_dt)
            .order_by(Inspection.created_at.asc(), Inspection.inspection_id.asc())
        )
        .scalars()
        .all()
    )
    if not rows:
        raise AppError(
            ERR_NO_INSPECTIONS_IN_RANGE.code,
            ERR_NO_INSPECTIONS_IN_RANGE.message,
            ERR_NO_INSPECTIONS_IN_RANGE.hint,
            ERR_NO_INSPECTIONS_IN_RANGE.status_code,
        )
    if any(r.list_id is not None for r in rows):
        check_tool_enabled(db, "get_expected_list")
    list_codes, expected_by_list, dets_by_insp = fetch_context_maps(db, rows)

    results: Counter[str] = Counter()
    decisions: Counter[str] = Counter()
    class_counts: Counter[int] = Counter()
    shortage_events: Counter[int] = Counter()
    similarities: list[float] = []
    confirmed = corrected = 0
    details_rows: list[dict[str, Any]] = []
    for insp in rows:
        dets = dets_by_insp.get(int(insp.inspection_id), [])
        exp_map = expected_by_list.get(int(insp.list_id)) if insp.list_id is not None else None
        details, shortages, _unseen = build_inspection_breakdown(exp_map, dets)
        # 沒有工單時系統一律記為 undetermined，但那只代表「沒有可比對的工單」，報表另列一類。
        result_label = NO_ORDER_LABEL if insp.list_id is None else RESULT_LABELS.get(str(insp.result), str(insp.result))
        results[result_label] += 1
        for d in dets:
            decisions[str(d.decision)] += 1
            if d.decision == "known" and d.class_id is not None:
                class_counts[int(d.class_id)] += 1
                similarities.append(float(d.similarity))
        for cid, diff in shortages.items():
            if diff > 0:
                shortage_events[cid] += 1
        if insp.confirmed_at is not None:
            confirmed += 1
            if (insp.confirmed_counts or {}) != _system_counts(dets):
                corrected += 1
        details_rows.append(
            {
                "time": insp.created_at.astimezone(start_dt.tzinfo).strftime("%m/%d %H:%M"),
                "order": list_codes.get(int(insp.list_id), "—") if insp.list_id is not None else "—",
                "result": result_label,
                "summary": format_csv_summary(details),
                "confirmed": "已確認" if insp.confirmed_at is not None else "待確認",
            }
        )

    granularity, timeline = _timeline(rows, start_dt, end_dt)
    total = len(rows)
    stats = {
        "period_label": PERIOD_LABELS.get(label, label.replace("_", " 至 ")),
        "start": start_dt.strftime("%Y-%m-%d %H:%M"),
        "end": end_dt.strftime("%Y-%m-%d %H:%M"),
        "total_inspections": total,
        "with_work_order": sum(1 for r in rows if r.list_id is not None),
        "results": {k: results[k] for k in RESULT_ORDER if results.get(k)},
        "detections": {
            "已知": decisions.get("known", 0),
            "不確定": decisions.get("uncertain", 0),
            "沒看過": decisions.get("unseen", 0),
        },
        "average_similarity_pct": round(sum(similarities) / len(similarities) * 100, 1) if similarities else None,
        "top_classes": [{"class_id": c, "count": n} for c, n in class_counts.most_common(8)],
        "most_shortaged": [{"class_id": c, "times": n} for c, n in shortage_events.most_common(5)],
        "confirmed": confirmed,
        "corrected": corrected,
        "confirm_rate_pct": round(confirmed / total * 100, 1),
        "timeline_granularity": granularity,
        "timeline": timeline,
        "rows": details_rows,
    }
    log_event(
        "service.reports.collect_stats",
        {"period": label},
        {"total_inspections": total, "confirmed": confirmed, "corrected": corrected},
        (time.perf_counter() - t0) * 1000,
    )
    return stats
