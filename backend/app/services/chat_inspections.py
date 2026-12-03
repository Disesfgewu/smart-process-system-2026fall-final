"""檢驗詳情讀取與範例框同款零件比對服務（SPEC 7.2）。"""

from __future__ import annotations

import io
import time
from typing import Any
from uuid import uuid4

from PIL import Image, UnidentifiedImageError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.applog import log_event
from app.config import get_settings
from app.db.models import Detection, Inspection, Message, UploadedImage
from app.errors import ERR_EMPTY_IMAGE, ERR_INVALID_IMAGE, ERR_RECORD_NOT_FOUND, AppError
from app.services.chat_helpers import build_inspection_detail_payload
from app.services.inspection import locate_parts_service
from app.services.inspection_classify import commit_and_log

_ALLOWED_IMG_EXTS = {".png": ".png", ".jpg": ".jpg", ".jpeg": ".jpg", ".webp": ".webp", ".bmp": ".png"}


def save_uploaded_image_service(db: Session, filename: str | None, content_bytes: bytes) -> dict[str, Any]:
    """驗證上傳圖片格式並儲存至 data/uploads/，寫入 uploaded_image 資料表。"""
    t0 = time.perf_counter()
    if not content_bytes:
        raise AppError(
            ERR_EMPTY_IMAGE.code,
            ERR_EMPTY_IMAGE.message,
            ERR_EMPTY_IMAGE.hint,
            ERR_EMPTY_IMAGE.status_code,
        )

    try:
        with Image.open(io.BytesIO(content_bytes)) as im:
            im.load()
            width, height = im.size
            fmt = (im.format or "").lower()
    except (UnidentifiedImageError, OSError) as exc:
        raise AppError(
            ERR_INVALID_IMAGE.code,
            ERR_INVALID_IMAGE.message,
            ERR_INVALID_IMAGE.hint,
            ERR_INVALID_IMAGE.status_code,
        ) from exc

    raw_suffix = "." + filename.rsplit(".", 1)[-1].lower() if filename and "." in filename else ""
    ext = _ALLOWED_IMG_EXTS.get(raw_suffix) or (".png" if fmt == "png" else ".jpg")
    rel_path = f"uploads/u_{uuid4().hex[:12]}{ext}"

    target = get_settings().data_path / rel_path
    target.parent.mkdir(parents=True, exist_ok=True)
    if ext == ".png" and fmt != "png":
        with Image.open(io.BytesIO(content_bytes)) as im:
            im.convert("RGB").save(target, format="PNG")
    else:
        target.write_bytes(content_bytes)

    row = UploadedImage(file_path=rel_path, width=int(width), height=int(height))
    db.add(row)
    db.flush()
    image_id = int(row.image_id)
    commit_and_log(db, [("uploaded_image", image_id, "insert")])
    log_event(
        "service.chat.upload_image",
        {"image_id": image_id, "file_path": rel_path},
        {"width": int(width), "height": int(height)},
        (time.perf_counter() - t0) * 1000,
    )
    return {
        "image_id": image_id,
        "width": int(width),
        "height": int(height),
        "image_url": f"/api/files/{rel_path}",
    }


def create_assistant_message_service(
    db: Session,
    *,
    conversation_id: int,
    user_message_id: int,
    model_id: int,
    content: str,
) -> dict[str, Any]:
    """儲存助理回覆訊息並查詢該輪次關聯的檢驗編號。"""
    msg = Message(
        conversation_id=conversation_id,
        model_id=model_id,
        image_id=None,
        role="assistant",
        content=content,
    )
    db.add(msg)
    db.flush()
    assistant_id = int(msg.message_id)
    commit_and_log(db, [("message", assistant_id, "insert")])
    turn_insp_id = db.execute(
        select(Inspection.inspection_id)
        .where(Inspection.message_id == user_message_id)
        .order_by(Inspection.inspection_id.desc())
        .limit(1)
    ).scalar_one_or_none()
    log_event(
        "chat.assistant_message",
        {
            "conversation_id": int(conversation_id),
            "message_id": assistant_id,
            "model_id": int(model_id),
            "inspection_id": int(turn_insp_id) if turn_insp_id is not None else None,
        },
        {"content": content},
        0,
        keep_full=True,
    )
    return {
        "message_id": assistant_id,
        "created_at": msg.created_at.isoformat(),
        "inspection_id": int(turn_insp_id) if turn_insp_id is not None else None,
    }


def get_inspection_detail_service(db: Session, inspection_id: int) -> dict[str, Any]:
    """取得單次場景檢驗與人工確認之完整畫面資料。"""
    t0 = time.perf_counter()
    payload = build_inspection_detail_payload(db, inspection_id)
    log_event(
        "service.chat.get_inspection",
        {"inspection_id": inspection_id},
        {"detections": len(payload["detections"])},
        (time.perf_counter() - t0) * 1000,
    )
    return payload


def _bbox_iou(a: tuple[int, int, int, int], b: tuple[int, int, int, int]) -> float:
    ax1, ay1, aw, ah = a
    bx1, by1, bw, bh = b
    ax2, ay2 = ax1 + aw, ay1 + ah
    bx2, by2 = bx1 + bw, by1 + bh
    ix1, iy1 = max(ax1, bx1), max(ay1, by1)
    ix2, iy2 = min(ax2, bx2), min(ay2, by2)
    inter = max(0, ix2 - ix1) * max(0, iy2 - iy1)
    if inter <= 0:
        return 0.0
    union = aw * ah + bw * bh - inter
    return float(inter) / float(union) if union > 0 else 0.0


def find_same_in_inspection_service(db: Session, inspection_id: int, detection_id: int) -> dict[str, Any]:
    """依使用者選取的偵測框呼叫範例比對，回傳相同零件之框選清單與數量（SPEC 7.2）。"""
    t0 = time.perf_counter()
    insp = db.get(Inspection, inspection_id)
    if insp is None:
        raise AppError(ERR_RECORD_NOT_FOUND.code, ERR_RECORD_NOT_FOUND.message, ERR_RECORD_NOT_FOUND.hint, 404)
    det = db.get(Detection, detection_id)
    if det is None or int(det.inspection_id) != int(inspection_id):
        raise AppError(ERR_RECORD_NOT_FOUND.code, ERR_RECORD_NOT_FOUND.message, ERR_RECORD_NOT_FOUND.hint, 404)

    loc = locate_parts_service(
        db,
        image_id=int(insp.image_id),
        find_mode="example",
        example_bbox=(int(det.bbox_x), int(det.bbox_y), int(det.bbox_w), int(det.bbox_h)),
        allow_downscale=True,
    )
    existing_dets = (
        db.execute(
            select(Detection)
            .where(Detection.inspection_id == inspection_id)
            .order_by(Detection.detection_id.asc())
        )
        .scalars()
        .all()
    )
    matched_ids: set[int] = {int(det.detection_id)}
    matched_boxes = [d["bbox"] for d in loc["detections"]]
    extra_boxes: list[list[int]] = []
    for box in matched_boxes:
        bt = (int(box[0]), int(box[1]), int(box[2]), int(box[3]))
        overlapped = False
        for ed in existing_dets:
            eb = (int(ed.bbox_x), int(ed.bbox_y), int(ed.bbox_w), int(ed.bbox_h))
            if _bbox_iou(bt, eb) >= 0.35:
                matched_ids.add(int(ed.detection_id))
                overlapped = True
        if not overlapped:
            extra_boxes.append([bt[0], bt[1], bt[2], bt[3]])

    result = {
        "inspection_id": int(inspection_id),
        "example_detection_id": int(detection_id),
        "match_inspection_id": int(loc["inspection_id"]),
        "matched_detection_ids": sorted(matched_ids),
        "matched_boxes": matched_boxes,
        "extra_boxes": extra_boxes,
        "count": len(matched_ids) + len(extra_boxes),
    }
    log_event(
        "service.chat.find_same",
        {"inspection_id": inspection_id, "detection_id": detection_id},
        {"matched_count": result["count"]},
        (time.perf_counter() - t0) * 1000,
    )
    return result
