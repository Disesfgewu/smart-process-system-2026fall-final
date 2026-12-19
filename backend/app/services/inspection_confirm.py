"""人工確認點交結果，保留原始辨識結果供追溯。"""
from collections import Counter
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.applog import log_event
from app.db.models import Detection, Inspection
from app.errors import AppError, ERR_RECORD_NOT_FOUND
from app.services.inspection_classify import commit_and_log
from app.services.inspection_order import assign_inspection_order_service


def confirmation_fields(insp: Inspection) -> dict:
    return {
        "confirmed_at": insp.confirmed_at.isoformat() if insp.confirmed_at else None,
        "confirmed_counts": insp.confirmed_counts,
        "confirmed_note": insp.confirmed_note,
    }


def confirm_inspection_service(
    db: Session, inspection_id: int,
    confirmed_counts: dict[str, int] | None = None, confirmed_note: str | None = None,
    list_id: int | None = None,
) -> dict:
    insp = db.get(Inspection, inspection_id)
    if insp is None:
        raise AppError(ERR_RECORD_NOT_FOUND.code, ERR_RECORD_NOT_FOUND.message, ERR_RECORD_NOT_FOUND.hint, 404)
    counts: dict[str, int] = {}
    if confirmed_counts is not None:
        if not isinstance(confirmed_counts, dict):
            raise AppError("invalid_confirmed_counts", "請提供各類別的確認數量。")
        for key, value in confirmed_counts.items():
            try:
                cid = int(key) if isinstance(key, str) else 0
            except ValueError:
                cid = 0
            if cid <= 0 or type(value) is not int or value < 0 or str(cid) in counts:
                raise AppError("invalid_confirmed_counts", "類別編號須為不重複的正整數，數量須為零或正整數。")
            counts[str(cid)] = value
    else:
        dets = db.execute(select(Detection).where(Detection.inspection_id == inspection_id)).scalars().all()
        counts = dict(Counter(str(d.class_id) for d in dets if d.decision == "known" and d.class_id is not None))
    if confirmed_note is not None and not isinstance(confirmed_note, str):
        raise AppError("invalid_confirmed_note", "確認備註請填寫文字。")
    if list_id is not None:
        # 欄位都檢查過後才歸入工單（會檢查工單存在與資料集）；歸入失敗就不寫入確認
        assign_inspection_order_service(db, inspection_id, list_id)
    insp.confirmed_at = datetime.now(timezone.utc)
    insp.confirmed_counts = counts
    insp.confirmed_note = (confirmed_note or "").strip() or None
    commit_and_log(db, [("inspection", inspection_id, "update")])
    payload = {"inspection_id": inspection_id, "result": str(insp.result), **confirmation_fields(insp)}
    log_event("service.inspection.confirm", {"inspection_id": inspection_id}, payload, 0)
    return payload
