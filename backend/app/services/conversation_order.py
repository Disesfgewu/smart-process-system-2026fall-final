"""由一段對話中已人工確認的檢驗結果，彙整出工單草稿（使用者確認後再以建立工單 API 送出）。"""

from __future__ import annotations

import time
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.applog import log_event
from app.db.models import Conversation, Inspection, Message, PartClass
from app.errors import AppError
from app.services.dataset_scope import dataset_name_map, get_active_dataset_id


def draft_order_from_conversation_service(db: Session, conversation_id: int) -> dict[str, Any]:
    """加總此對話中每張照片「最後一次人工確認」的各類別數量；未確認的照片只計數不列入。"""
    t0 = time.perf_counter()
    if db.get(Conversation, conversation_id) is None:
        raise AppError("conversation_not_found", "找不到這段對話", "請重新整理頁面後再試", 404)
    rows = db.execute(
        select(Inspection)
        .join(Message, Message.message_id == Inspection.message_id)
        .where(Message.conversation_id == conversation_id)
        .order_by(Inspection.created_at.asc(), Inspection.inspection_id.asc())
    ).scalars().all()

    latest_confirmed: dict[int, Inspection] = {}
    photos: set[int] = set()
    for insp in rows:
        photos.add(int(insp.image_id))
        if insp.confirmed_at is not None:
            latest_confirmed[int(insp.image_id)] = insp  # later rows overwrite earlier ones

    totals: dict[int, int] = {}
    for insp in latest_confirmed.values():
        for key, qty in (insp.confirmed_counts or {}).items():
            if int(qty) > 0:
                totals[int(key)] = totals.get(int(key), 0) + int(qty)

    dataset_ids = {
        int(c.dataset_id)
        for c in db.execute(select(PartClass).where(PartClass.class_id.in_(list(totals) or [-1]))).scalars()
    }
    dataset_id = next(iter(dataset_ids)) if len(dataset_ids) == 1 else get_active_dataset_id(db)
    payload = {
        "conversation_id": conversation_id,
        "dataset_id": dataset_id,
        "dataset_name": dataset_name_map(db).get(dataset_id) if dataset_id is not None else None,
        "mixed_datasets": len(dataset_ids) > 1,
        "items": [{"class_id": cid, "quantity": totals[cid]} for cid in sorted(totals)],
        "confirmed_photo_count": len(latest_confirmed),
        "unconfirmed_photo_count": len(photos) - len(latest_confirmed),
    }
    log_event(
        "service.conversation_order.draft",
        {"conversation_id": conversation_id},
        {"items": len(payload["items"]), "confirmed": payload["confirmed_photo_count"],
         "unconfirmed": payload["unconfirmed_photo_count"]},
        (time.perf_counter() - t0) * 1000,
    )
    return payload
