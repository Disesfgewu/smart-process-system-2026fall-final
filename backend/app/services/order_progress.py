"""工單點交進度：加總和此工單比對、且經人工確認的檢驗數量，算出每個類別還差幾個。"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Inspection


def _received_by_list(db: Session, list_ids: list[int]) -> dict[int, tuple[dict[int, int], int, int]]:
    """每張工單：(各類別已確認數量, 已確認照片數, 未確認照片數)。

    同一張照片和同一張工單比對多次時，只採最後一次人工確認的數量，避免重複加總。
    """
    rows = db.execute(
        select(Inspection)
        .where(Inspection.list_id.in_(list_ids))
        .order_by(Inspection.created_at.asc(), Inspection.inspection_id.asc())
    ).scalars().all()
    photos: dict[int, set[int]] = {}
    latest: dict[int, dict[int, Inspection]] = {}
    for insp in rows:
        lid, img = int(insp.list_id), int(insp.image_id)
        photos.setdefault(lid, set()).add(img)
        if insp.confirmed_at is not None:
            latest.setdefault(lid, {})[img] = insp  # later rows overwrite earlier ones

    out: dict[int, tuple[dict[int, int], int, int]] = {}
    for lid, imgs in photos.items():
        confirmed = latest.get(lid, {})
        totals: dict[int, int] = {}
        for insp in confirmed.values():
            for key, qty in (insp.confirmed_counts or {}).items():
                if int(qty) > 0:
                    totals[int(key)] = totals.get(int(key), 0) + int(qty)
        out[lid] = (totals, len(confirmed), len(imgs) - len(confirmed))
    return out


def order_progress_map(db: Session, items_by_list: dict[int, list[dict[str, int]]]) -> dict[int, dict[str, Any]]:
    """依工單品項與已確認的檢驗，回傳每張工單的點交進度。

    status：none＝還沒有任何人工確認；complete＝每個類別都已到齊；partial＝仍有短少。
    """
    received = _received_by_list(db, list(items_by_list)) if items_by_list else {}
    result: dict[int, dict[str, Any]] = {}
    for lid, items in items_by_list.items():
        totals, confirmed_photos, unconfirmed_photos = received.get(lid, ({}, 0, 0))
        lines = []
        for it in items:
            got = totals.get(it["class_id"], 0)
            lines.append({
                "class_id": it["class_id"],
                "quantity": it["quantity"],
                "received": got,
                "missing": max(0, it["quantity"] - got),
            })
        ordered = {it["class_id"]: it["quantity"] for it in items}
        extra = [
            {"class_id": cid, "quantity": qty - ordered.get(cid, 0)}
            for cid, qty in sorted(totals.items())
            if qty > ordered.get(cid, 0)
        ]
        missing_total = sum(line["missing"] for line in lines)
        status = "none" if confirmed_photos == 0 else ("complete" if missing_total == 0 else "partial")
        result[lid] = {
            "status": status,
            "missing_total": missing_total,
            "lines": lines,
            "extra": extra,
            "confirmed_photo_count": confirmed_photos,
            "unconfirmed_photo_count": unconfirmed_photos,
        }
    return result
