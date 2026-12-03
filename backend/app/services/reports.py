"""檢驗紀錄查詢、期間統計摘要、最常短少統計與 CSV 報表產生服務（SPEC 第 6.1、6.3、7.5 節）。"""

from __future__ import annotations

import csv
import time
from uuid import uuid4
from collections import Counter
from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.applog import log_event
from app.config import get_settings
from app.db.models import Inspection
from app.errors import ERR_NO_INSPECTIONS_IN_RANGE, AppError
from app.services.tool_audit import check_tool_enabled, tool_context_var
from app.services.reports_helpers import (
    RESULT_LABELS,
    confirmation_fields,
    build_inspection_breakdown,
    fetch_context_maps,
    format_csv_summary,
    resolve_period_bounds,
)


def list_inspections_service(
    db: Session,
    *,
    period: str = "today",
    start_date: str | None = None,
    end_date: str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> dict[str, Any]:
    """依期間分頁查詢檢驗紀錄（僅回傳代碼與結構化資料）。"""
    t0 = time.perf_counter()
    start_dt, end_dt, label = resolve_period_bounds(period, start_date, end_date)
    where_clause = (Inspection.created_at >= start_dt, Inspection.created_at <= end_dt)

    total = int(db.execute(select(func.count()).select_from(Inspection).where(*where_clause)).scalar_one())
    offset = (page - 1) * page_size
    rows = (
        db.execute(
            select(Inspection)
            .where(*where_clause)
            .order_by(Inspection.created_at.desc(), Inspection.inspection_id.desc())
            .offset(offset)
            .limit(page_size)
        )
        .scalars()
        .all()
    )
    list_codes, expected_by_list, dets_by_insp = fetch_context_maps(db, list(rows))
    items: list[dict[str, Any]] = []
    for insp in rows:
        exp_map = expected_by_list.get(int(insp.list_id)) if insp.list_id is not None else None
        dets = dets_by_insp.get(int(insp.inspection_id), [])
        details, _short, unseen_cnt = build_inspection_breakdown(exp_map, dets)
        items.append(
            {
                "inspection_id": int(insp.inspection_id),
                "created_at": insp.created_at.isoformat(),
                **confirmation_fields(insp),
                "list_id": int(insp.list_id) if insp.list_id is not None else None,
                "expected_code": list_codes.get(int(insp.list_id)) if insp.list_id is not None else None,
                "result": str(insp.result),
                "detection_count": len(dets),
                "unseen_count": unseen_cnt,
                "details": details,
            }
        )

    payload = {
        "period": label,
        "start_at": start_dt.isoformat(),
        "end_at": end_dt.isoformat(),
        "page": page,
        "page_size": page_size,
        "total": total,
        "items": items,
    }
    log_event(
        "service.reports.list_inspections",
        {"period": label, "page": page},
        {"total": total, "returned": len(items)},
        (time.perf_counter() - t0) * 1000,
    )
    return payload


def get_inspections_summary_service(
    db: Session,
    *,
    period: str = "today",
    start_date: str | None = None,
    end_date: str | None = None,
) -> dict[str, Any]:
    """依期間統計檢驗總數、相符、不符、發現新零件次數與最常短少的類別。"""
    t0 = time.perf_counter()
    start_dt, end_dt, label = resolve_period_bounds(period, start_date, end_date)
    rows = (
        db.execute(
            select(Inspection)
            .where(Inspection.created_at >= start_dt, Inspection.created_at <= end_dt)
            .order_by(Inspection.created_at.desc(), Inspection.inspection_id.desc())
        )
        .scalars()
        .all()
    )
    _list_codes, expected_by_list, dets_by_insp = fetch_context_maps(db, list(rows))

    result_counts: Counter[str] = Counter()
    shortage_events: Counter[int] = Counter()
    unseen_total = 0
    for insp in rows:
        result_counts[str(insp.result)] += 1
        exp_map = expected_by_list.get(int(insp.list_id)) if insp.list_id is not None else None
        dets = dets_by_insp.get(int(insp.inspection_id), [])
        _det, shortages, unseen_cnt = build_inspection_breakdown(exp_map, dets)
        unseen_total += unseen_cnt
        for cid, diff in shortages.items():
            if diff > 0:
                shortage_events[cid] += 1

    most_shortaged = [
        {"class_id": int(cid), "shortage_count": int(cnt)}
        for cid, cnt in shortage_events.most_common(5)
    ]
    payload = {
        "period": label,
        "start_at": start_dt.isoformat(),
        "end_at": end_dt.isoformat(),
        "total_inspections": len(rows),
        "match_count": int(result_counts.get("match", 0)),
        "mismatch_count": int(result_counts.get("mismatch", 0)),
        "undetermined_count": int(result_counts.get("undetermined", 0)),
        "unseen_detected_count": int(unseen_total),
        "most_shortaged_classes": most_shortaged,
    }
    log_event(
        "service.reports.summary",
        {"period": label},
        {"total_inspections": len(rows), "unseen": unseen_total},
        (time.perf_counter() - t0) * 1000,
    )
    return payload


def generate_report_service(
    db: Session,
    *,
    period: str = "today",
    start_date: str | None = None,
    end_date: str | None = None,
) -> dict[str, Any]:
    """依期間產生 UTF-8 BOM CSV 檢驗報表檔；若無紀錄回傳 ERR_NO_INSPECTIONS_IN_RANGE。"""
    t0 = time.perf_counter()
    start_dt, end_dt, label = resolve_period_bounds(period, start_date, end_date)
    rows = (
        db.execute(
            select(Inspection)
            .where(Inspection.created_at >= start_dt, Inspection.created_at <= end_dt)
            .order_by(Inspection.created_at.desc(), Inspection.inspection_id.desc())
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

    if any(row.list_id is not None for row in rows):
        check_tool_enabled(db, "get_expected_list")
    list_codes, expected_by_list, dets_by_insp = fetch_context_maps(db, list(rows))
    reports_dir = get_settings().data_path / "reports"
    reports_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    filename = f"inspection_report_{label}_{ts}_{uuid4().hex[:8]}.csv"
    out_file = reports_dir / filename

    ctx = tool_context_var.get()
    if ctx is not None:
        ctx.created_report_paths.append(f"reports/{filename}")
    with out_file.open("w", encoding="utf-8-sig", newline="") as fp:
        writer = csv.writer(fp)
        writer.writerow(["檢驗時間", "工單編號", "結果", "說明", "人工確認時間", "確認備註"])
        for insp in rows:
            exp_map = expected_by_list.get(int(insp.list_id)) if insp.list_id is not None else None
            dets = dets_by_insp.get(int(insp.inspection_id), [])
            details, _short, _unseen = build_inspection_breakdown(exp_map, dets)
            local_time = insp.created_at.astimezone().strftime("%Y-%m-%d %H:%M:%S")
            order_label = list_codes.get(int(insp.list_id), "未指定") if insp.list_id is not None else "未指定"
            result_label = RESULT_LABELS.get(str(insp.result), str(insp.result))
            writer.writerow([local_time, order_label, result_label, format_csv_summary(details),
                             confirmation_fields(insp)["confirmed_at"] or "", insp.confirmed_note or ""])

    rel_path = f"reports/{filename}"
    summary = get_inspections_summary_service(db, period=period, start_date=start_date, end_date=end_date)
    payload = {
        "file_path": rel_path,
        "download_url": f"/api/files/{rel_path}",
        "filename": filename,
        "total_rows": len(rows),
        "summary": summary,
    }
    log_event(
        "service.reports.generate",
        {"period": label},
        {"filename": filename, "total_rows": len(rows)},
        (time.perf_counter() - t0) * 1000,
    )
    return payload
