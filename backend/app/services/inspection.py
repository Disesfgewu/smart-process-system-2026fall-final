"""場景檢驗、零件定位與完整檢驗流程服務（SPEC 第 5、6、7 節）。"""

from __future__ import annotations

import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any
from uuid import uuid4

import numpy as np
from PIL import Image
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.applog import log_event
from app.config import get_settings
from app.db.models import Detection, Inspection, UploadedImage
from app.errors import ERR_IMAGE_RECOMPUTE_IN_PROGRESS, ERR_NO_PARTS_FOUND, ERR_RECORD_NOT_FOUND, AppError
from app.services.expected_list import get_expected_list_service
from app.services.inspection_classify import (
    classify_parts_service,
    commit_and_log,
    find_similar_service,
)
from app.services.vision_confirm import resolve_confirm_ref
from app.services.vision_db import get_active_image_model_name, get_vector_models
from app.vision.classify import DEFAULT_GRACE_MARGIN, confirm_by_reference
from app.vision.embed import crop_masked_part, extract_embeddings, tight_crop_foreground
from app.vision.locate import (
    DEFAULT_EXAMPLE_SCORE_THRESHOLD,
    DEFAULT_NMS_IOU,
    DEFAULT_SCORE_THRESHOLD,
    DEFAULT_TEXT_PROMPTS,
    LocatedBox,
    locate_all,
    locate_by_examples,
)
from app.vision.segment import segment_boxes

__all__ = [
    "classify_parts_service",
    "find_similar_service",
    "inspect_scene_service",
    "locate_parts_service",
    "register_uploaded_image",
]


def register_uploaded_image(db: Session, rel_file_path: str) -> UploadedImage:
    """以 data_path 相對路徑登記 UploadedImage，已存在則直接回傳。"""
    norm_rel = Path(rel_file_path).as_posix()
    existing = (
        db.execute(select(UploadedImage).where(UploadedImage.file_path == norm_rel))
        .scalars()
        .first()
    )
    if existing is not None:
        return existing

    full_path = get_settings().data_path / norm_rel
    if not full_path.is_file():
        raise AppError(
            ERR_RECORD_NOT_FOUND.code,
            ERR_RECORD_NOT_FOUND.message,
            ERR_RECORD_NOT_FOUND.hint,
            ERR_RECORD_NOT_FOUND.status_code,
        )
    with Image.open(full_path) as im:
        width, height = im.size

    row = UploadedImage(file_path=norm_rel, width=int(width), height=int(height))
    db.add(row)
    db.flush()
    commit_and_log(db, [("uploaded_image", int(row.image_id), "insert")])
    log_event(
        "service.inspection.register_image",
        {"file_path": norm_rel},
        {"image_id": int(row.image_id), "width": int(width), "height": int(height)},
        0,
    )
    return row


def locate_parts_service(
    db: Session,
    image_id: int,
    find_mode: str = "all",
    class_id: int | None = None,
    example_bbox: tuple[int, int, int, int] | None = None,
    allow_downscale: bool = False,
    expected_list_id: int | None = None,
    message_id: int | None = None,
    prompts: Sequence[str] = DEFAULT_TEXT_PROMPTS,
    score_threshold: float | None = None,
    confirm_threshold: float | None = None,
) -> dict[str, Any]:
    """定位照片中的零件、MobileSAM 分割遮罩、擷取 DINOv2 特徵並寫入資料庫。"""
    from app.services.model_activation import is_image_recompute_in_progress

    if is_image_recompute_in_progress():
        raise AppError(
            ERR_IMAGE_RECOMPUTE_IN_PROGRESS.code,
            ERR_IMAGE_RECOMPUTE_IN_PROGRESS.message,
            ERR_IMAGE_RECOMPUTE_IN_PROGRESS.hint,
            ERR_IMAGE_RECOMPUTE_IN_PROGRESS.status_code,
        )
    t0 = time.perf_counter()
    if find_mode not in ("all", "class", "example"):
        raise ValueError(f"不支援的 find_mode: {find_mode}")
    img_row = db.get(UploadedImage, image_id)
    if img_row is None:
        raise AppError(ERR_RECORD_NOT_FOUND.code, ERR_RECORD_NOT_FOUND.message, ERR_RECORD_NOT_FOUND.hint, 404)

    settings = get_settings()
    img_path = settings.data_path / img_row.file_path
    if not img_path.is_file():
        raise AppError(ERR_RECORD_NOT_FOUND.code, ERR_RECORD_NOT_FOUND.message, ERR_RECORD_NOT_FOUND.hint, 404)

    model_name = get_active_image_model_name(db)
    _s, _p, det_emb_tbl = get_vector_models(model_name)
    with Image.open(img_path) as raw_im:
        src_img = raw_im.convert("RGB")

    ref_vec: np.ndarray | None = None
    confirm_thr = 0.0
    if find_mode == "all":
        boxes, proc_img = locate_all(
            src_img,
            prompts=prompts,
            threshold=score_threshold if score_threshold is not None else DEFAULT_SCORE_THRESHOLD,
            nms_iou=DEFAULT_NMS_IOU,
            allow_downscale=allow_downscale,
        )
    else:
        q_imgs, ref_vec, confirm_thr = resolve_confirm_ref(
            db, find_mode, src_img, class_id, example_bbox, model_name, allow_downscale, confirm_threshold
        )
        boxes, proc_img = locate_by_examples(
            src_img,
            q_imgs,
            threshold=score_threshold if score_threshold is not None else DEFAULT_EXAMPLE_SCORE_THRESHOLD,
            allow_downscale=allow_downscale,
        )

    seg_results = segment_boxes(
        proc_img, boxes, save_dir=settings.data_path / "masks", file_prefix=f"m_{uuid4().hex[:10]}", data_root=settings.data_path
    )
    crops = [crop_masked_part(proc_img, (b.bbox_x, b.bbox_y, b.bbox_w, b.bbox_h), m) for b, (m, _p) in zip(boxes, seg_results)]
    crops = [tight_crop_foreground(c, thr=25, margin=0.05) for c in crops]
    embeddings = extract_embeddings(crops, model_name=model_name)

    kept_indices = list(range(len(boxes)))
    confirm_scores: dict[int, float] = {}
    if ref_vec is not None:
        kept_pairs = confirm_by_reference(embeddings, ref_vec, confirm_thr)
        confirm_scores = {idx: float(sim) for idx, sim in kept_pairs}
        kept_indices = [idx for idx, _sim in kept_pairs]
        raw_scores = [round(float(np.dot(e, ref_vec)), 6) for e in embeddings]
        log_event(
            "vision.locate.confirm",
            {"image_id": image_id, "find_mode": find_mode, "class_id": class_id, "confirm_threshold": round(float(confirm_thr), 6), "candidate_count": len(boxes)},
            {"scores": raw_scores, "kept_count": len(kept_pairs), "kept_scores": [round(float(s), 6) for _i, s in kept_pairs]},
            0,
        )
        kept_set = set(kept_indices)
        for idx, (_m, rel_p) in enumerate(seg_results):
            if idx not in kept_set and rel_p:
                (settings.data_path / rel_p).unlink(missing_ok=True)
        if not kept_indices:
            raise AppError(ERR_NO_PARTS_FOUND.code, ERR_NO_PARTS_FOUND.message, ERR_NO_PARTS_FOUND.hint, 400)

    pending_logs: list[tuple[str, object, str]] = []
    insp = Inspection(image_id=image_id, list_id=expected_list_id, message_id=message_id, result="undetermined")
    db.add(insp)
    db.flush()
    pending_logs.append(("inspection", int(insp.inspection_id), "insert"))

    scale_x = src_img.width / float(proc_img.width) if proc_img.width else 1.0
    scale_y = src_img.height / float(proc_img.height) if proc_img.height else 1.0
    det_payloads: list[dict[str, Any]] = []
    for idx in kept_indices:
        box: LocatedBox = boxes[idx]
        bx = int(round(box.bbox_x * scale_x))
        by = int(round(box.bbox_y * scale_y))
        bw = max(1, int(round(box.bbox_w * scale_x)))
        bh = max(1, int(round(box.bbox_h * scale_y)))
        _mask_arr, rel_mask_path = seg_results[idx]
        sim_val = round(confirm_scores.get(idx, 0.0), 6) if ref_vec is not None else 0.0
        if find_mode == "class" and class_id is not None:
            det_class_id: int | None = int(class_id)
            det_decision = "known" if sim_val >= (confirm_thr + DEFAULT_GRACE_MARGIN) else "uncertain"
        else:
            det_class_id = None
            det_decision = "uncertain"
        det = Detection(
            inspection_id=int(insp.inspection_id),
            class_id=det_class_id,
            decision=det_decision,
            similarity=sim_val,
            bbox_x=bx,
            bbox_y=by,
            bbox_w=bw,
            bbox_h=bh,
            mask_path=rel_mask_path,
            find_mode=find_mode,
        )
        db.add(det)
        db.flush()
        pending_logs.append(("detection", int(det.detection_id), "insert"))
        db.add(det_emb_tbl(detection_id=int(det.detection_id), embedding=embeddings[idx].tolist()))
        pending_logs.append((det_emb_tbl.__tablename__, int(det.detection_id), "insert"))
        det_payloads.append(
            {
                "detection_id": int(det.detection_id),
                "class_id": det.class_id,
                "decision": det.decision,
                "similarity": det.similarity,
                "bbox": [bx, by, bw, bh],
                "mask_path": rel_mask_path,
                "find_mode": find_mode,
            }
        )

    commit_and_log(db, pending_logs)
    from app.services.tool_audit import tool_context_var

    ctx = tool_context_var.get()
    if ctx is not None:
        ctx.created_inspection_ids.append(int(insp.inspection_id))
    elapsed_ms = (time.perf_counter() - t0) * 1000
    result = {
        "inspection_id": int(insp.inspection_id),
        "image_id": image_id,
        "find_mode": find_mode,
        "count": len(det_payloads),
        "detections": det_payloads,
    }
    if ref_vec is not None:
        result["confirm_threshold"] = round(float(confirm_thr), 6)
    log_event(
        "service.inspection.locate",
        {"image_id": image_id, "find_mode": find_mode},
        {"inspection_id": insp.inspection_id, "count": len(det_payloads)},
        elapsed_ms,
    )
    return result


def inspect_scene_service(
    db: Session,
    rel_file_path: str,
    expected_list_code: str | None = None,
    allow_downscale: bool = False,
) -> dict[str, Any]:
    """對單張場景照片執行完整檢驗流程（登記、定位、分割、取特徵、分類、比對工單）。"""
    img_row = register_uploaded_image(db, rel_file_path)
    list_id: int | None = None
    if expected_list_code is not None:
        exp_payload = get_expected_list_service(db, expected_list_code)
        list_id = int(exp_payload["list_id"])

    loc = locate_parts_service(
        db,
        image_id=int(img_row.image_id),
        find_mode="all",
        allow_downscale=allow_downscale,
        expected_list_id=list_id,
    )
    return classify_parts_service(db, inspection_id=int(loc["inspection_id"]), expected_list_id=list_id)
