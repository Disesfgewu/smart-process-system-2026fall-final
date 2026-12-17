"""工單 CSV 批次匯入：全部通過才寫入，否則列出最多 10 個「第 N 列：原因」。"""

from __future__ import annotations

import csv
import io
import time
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.applog import log_event
from app.db.models import ExpectedItem, ExpectedList
from app.errors_catalog import ERR_EXPECTED_LIST_CSV_INVALID, app_error
from app.services.expected_list_admin import MAX_CODE_LENGTH, active_class_ids_in_dataset, require_dataset
from app.services.inspection_classify import commit_and_log

MAX_CSV_BYTES = 2 * 1024 * 1024
MAX_REPORTED_PROBLEMS = 10
HEADER_ALIASES = {
    "code": "code", "工單編號": "code",
    "class_id": "class_id", "類別編號": "class_id",
    "quantity": "quantity", "數量": "quantity",
}


def _csv_error(problems: list[str]) -> Exception:
    shown = problems[:MAX_REPORTED_PROBLEMS]
    more = f"；另有 {len(problems) - len(shown)} 個問題" if len(problems) > len(shown) else ""
    return app_error(ERR_EXPECTED_LIST_CSV_INVALID, "；".join(shown) + more)


def _parse_int(text: str) -> int | None:
    t = (text or "").strip()
    return int(t) if t.isdigit() else None


def parse_work_order_csv(content: bytes) -> tuple[dict[str, dict[str, Any]], list[str]]:
    """解析 CSV 為 {小寫編號: {code, items:{class_id: (quantity, 列號)}}}，並回傳格式問題清單。"""
    if len(content) > MAX_CSV_BYTES:
        raise app_error(ERR_EXPECTED_LIST_CSV_INVALID, "CSV 檔案超過 2 MB 上限")
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise app_error(ERR_EXPECTED_LIST_CSV_INVALID, "請以 UTF-8 編碼儲存 CSV 檔案") from exc
    rows = list(csv.reader(io.StringIO(text)))
    if not rows:
        raise app_error(ERR_EXPECTED_LIST_CSV_INVALID, "CSV 是空的；第一列須為標題 code,class_id,quantity")
    header = [HEADER_ALIASES.get(h.strip().lower(), HEADER_ALIASES.get(h.strip(), "")) for h in rows[0]]
    if sorted(h for h in header if h) != ["class_id", "code", "quantity"] or len(header) != 3:
        raise app_error(ERR_EXPECTED_LIST_CSV_INVALID)
    col = {name: header.index(name) for name in ("code", "class_id", "quantity")}
    orders: dict[str, dict[str, Any]] = {}
    problems: list[str] = []
    for line_no, row in enumerate(rows[1:], start=2):
        if not any(cell.strip() for cell in row):
            continue
        if len(row) != 3:
            problems.append(f"第 {line_no} 列：欄位數應為 3 欄")
            continue
        code, cid, qty = row[col["code"]].strip(), _parse_int(row[col["class_id"]]), _parse_int(row[col["quantity"]])
        if not code or len(code) > MAX_CODE_LENGTH:
            problems.append(f"第 {line_no} 列：工單編號不可空白且不可超過 {MAX_CODE_LENGTH} 個字")
            continue
        if cid is None:
            problems.append(f"第 {line_no} 列：類別編號須為整數")
            continue
        if qty is None or qty <= 0:
            problems.append(f"第 {line_no} 列：數量須為正整數")
            continue
        order = orders.setdefault(code.lower(), {"code": code, "items": {}})
        if cid in order["items"]:
            problems.append(f"第 {line_no} 列：工單 {code} 的類別 {cid} 重複")
            continue
        order["items"][cid] = (qty, line_no)
    if not orders and not problems:
        problems.append("第 2 列：CSV 沒有任何工單資料")
    return orders, problems


def import_work_orders_csv_service(db: Session, dataset_id: Any, content: bytes) -> dict[str, Any]:
    """匯入工單 CSV（同編號多列合成一張工單）；有任何問題則全部不寫入。"""
    t0 = time.perf_counter()
    ds = require_dataset(db, dataset_id)
    orders, problems = parse_work_order_csv(content)
    valid_ids = active_class_ids_in_dataset(db, int(ds.dataset_id))
    existing = {
        str(c).lower()
        for c in db.execute(
            select(ExpectedList.code).where(func.lower(ExpectedList.code).in_(list(orders.keys())))
        ).scalars()
    } if orders else set()
    for key, order in orders.items():
        first_line = min(line for _q, line in order["items"].values())
        if key in existing:
            problems.append(f"第 {first_line} 列：工單編號 {order['code']} 已存在")
        for cid, (_qty, line_no) in order["items"].items():
            if cid not in valid_ids:
                problems.append(f"第 {line_no} 列：類別 {cid} 不是此資料集的使用中類別")
    if problems:
        problems.sort(key=lambda p: int(p.split(" ")[1]))
        raise _csv_error(problems)

    logs: list[tuple[str, object, str]] = []
    codes: list[str] = []
    for order in orders.values():
        el = ExpectedList(code=order["code"], dataset_id=int(ds.dataset_id))
        db.add(el)
        db.flush()
        logs.append(("expected_list", int(el.list_id), "insert"))
        for cid, (qty, _line) in sorted(order["items"].items()):
            db.add(ExpectedItem(list_id=int(el.list_id), class_id=cid, quantity=qty))
            logs.append(("expected_item", f"{el.list_id}:{cid}", "insert"))
        codes.append(order["code"])
    commit_and_log(db, logs)
    log_event(
        "service.work_order.import_csv",
        {"dataset_id": dataset_id, "bytes": len(content)},
        {"created": len(codes)},
        (time.perf_counter() - t0) * 1000,
    )
    return {"created": len(codes), "codes": codes}
