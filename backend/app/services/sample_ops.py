"""樣本裁切儲存、類別代表特徵重算與補充樣本服務（SPEC 第 5.4、5.6、6.3 節）。"""

from __future__ import annotations

import time
from typing import Any
from uuid import uuid4

import numpy as np
from PIL import Image
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.applog import log_event
from app.config import get_settings
from app.db.models import VECTOR_TABLES_BY_MODEL, Detection, Inspection, PartClass, SampleImage, UploadedImage
from app.errors import ERR_CLASS_NOT_FOUND, ERR_LAST_SAMPLE_CANNOT_DELETE, ERR_RECORD_NOT_FOUND, AppError
from app.services.inspection_classify import commit_and_log
from app.services.vision_db import get_active_image_model_name, get_vector_models
from app.vision.classify import compute_class_prototype
from app.vision.embed import crop_masked_part, extract_embedding, l2_normalize_rows, pad_to_square, tight_crop_foreground


def save_detection_crop_as_sample(
    db: Session,
    detection: Detection,
    class_id: int,
    model_name: str,
    pending_logs: list[tuple[str, object, str]],
) -> int:
    """將偵測區域依遮罩裁切並存為 user 樣本與對應向量（由呼叫端 commit）。"""
    insp = db.get(Inspection, int(detection.inspection_id))
    if insp is None:
        raise AppError(ERR_RECORD_NOT_FOUND.code, ERR_RECORD_NOT_FOUND.message, ERR_RECORD_NOT_FOUND.hint, 404)
    img_row = db.get(UploadedImage, int(insp.image_id))
    if img_row is None:
        raise AppError(ERR_RECORD_NOT_FOUND.code, ERR_RECORD_NOT_FOUND.message, ERR_RECORD_NOT_FOUND.hint, 404)

    settings = get_settings()
    img_path = settings.data_path / img_row.file_path
    if not img_path.is_file():
        raise AppError(ERR_RECORD_NOT_FOUND.code, ERR_RECORD_NOT_FOUND.message, ERR_RECORD_NOT_FOUND.hint, 404)

    with Image.open(img_path) as raw_im:
        src_img = raw_im.convert("RGB")

    mask_arr: np.ndarray | None = None
    if detection.mask_path:
        mask_file = settings.data_path / detection.mask_path
        if mask_file.is_file():
            with Image.open(mask_file) as m_im:
                if m_im.size != src_img.size:
                    m_im = m_im.resize(src_img.size, Image.Resampling.NEAREST)
                mask_arr = np.asarray(m_im.convert("L"), dtype=np.uint8) > 0

    crop = crop_masked_part(
        src_img,
        (int(detection.bbox_x), int(detection.bbox_y), int(detection.bbox_w), int(detection.bbox_h)),
        mask_arr,
    )
    crop = tight_crop_foreground(crop, thr=25, margin=0.05)
    square_crop = pad_to_square(crop)

    samples_dir = settings.data_path / "samples"
    samples_dir.mkdir(parents=True, exist_ok=True)
    rel_path = f"samples/user_c{class_id}_d{int(detection.detection_id)}_{uuid4().hex[:8]}.png"
    square_crop.save(settings.data_path / rel_path)

    sample = SampleImage(class_id=class_id, file_path=rel_path, source="user")
    db.add(sample)
    db.flush()
    sample_id = int(sample.sample_id)
    pending_logs.append(("sample_image", sample_id, "insert"))

    sample_emb_tbl, _proto_tbl, det_emb_tbl = get_vector_models(model_name)
    det_emb = db.get(det_emb_tbl, int(detection.detection_id))
    if det_emb is not None:
        vec = l2_normalize_rows(np.asarray(det_emb.embedding, dtype=np.float32))
    else:
        vec = extract_embedding(crop, model_name=model_name)

    db.add(sample_emb_tbl(sample_id=sample_id, embedding=vec.tolist()))
    db.flush()
    pending_logs.append((sample_emb_tbl.__tablename__, sample_id, "insert"))
    return sample_id


def recompute_class_prototype(
    db: Session,
    class_id: int,
    model_name: str,
    pending_logs: list[tuple[str, object, str]],
) -> tuple[float, int]:
    """依類別現有樣本重算平均特徵向量與留一法第 5 百分位數門檻。"""
    sample_emb_tbl, proto_tbl, _det_tbl = get_vector_models(model_name)
    emb_rows = (
        db.execute(
            select(sample_emb_tbl.embedding)
            .join(SampleImage, SampleImage.sample_id == sample_emb_tbl.sample_id)
            .where(SampleImage.class_id == class_id)
            .order_by(SampleImage.sample_id.asc())
        )
        .scalars()
        .all()
    )
    if not emb_rows:
        raise AppError(ERR_RECORD_NOT_FOUND.code, ERR_RECORD_NOT_FOUND.message, ERR_RECORD_NOT_FOUND.hint, 404)

    vecs = np.asarray([list(v) for v in emb_rows], dtype=np.float32)
    proto_vec, threshold = compute_class_prototype(vecs)
    existing = db.get(proto_tbl, class_id)
    if existing is None:
        db.add(
            proto_tbl(
                class_id=class_id,
                embedding=proto_vec.tolist(),
                threshold=float(threshold),
                sample_count=int(len(emb_rows)),
            )
        )
        pending_logs.append((proto_tbl.__tablename__, class_id, "insert"))
    else:
        existing.embedding = proto_vec.tolist()
        existing.threshold = float(threshold)
        existing.sample_count = int(len(emb_rows))
        pending_logs.append((proto_tbl.__tablename__, class_id, "update"))
    return float(threshold), int(len(emb_rows))


def validate_add_sample_service(db: Session, detection_id: int, class_id: int) -> tuple[Detection, PartClass]:
    """確認目標類別與偵測紀錄皆存在且可使用。"""
    pcls = db.get(PartClass, class_id)
    if pcls is None or pcls.status != "active":
        raise AppError(ERR_CLASS_NOT_FOUND.code, ERR_CLASS_NOT_FOUND.message, ERR_CLASS_NOT_FOUND.hint, 404)
    det = db.get(Detection, detection_id)
    if det is None:
        raise AppError(ERR_RECORD_NOT_FOUND.code, ERR_RECORD_NOT_FOUND.message, ERR_RECORD_NOT_FOUND.hint, 404)
    return det, pcls


def add_detection_sample_service(db: Session, detection_id: int, class_id: int) -> dict[str, Any]:
    """將指定偵測照片裁切加入既有類別並重算代表特徵與門檻。"""
    t0 = time.perf_counter()
    det, _pcls = validate_add_sample_service(db, detection_id, class_id)
    model_name = get_active_image_model_name(db)
    pending_logs: list[tuple[str, object, str]] = []
    sample_id = save_detection_crop_as_sample(db, det, class_id, model_name, pending_logs)
    threshold, sample_count = recompute_class_prototype(db, class_id, model_name, pending_logs)
    commit_and_log(db, pending_logs)
    payload = {
        "sample_id": sample_id,
        "class_id": int(class_id),
        "detection_id": int(detection_id),
        "sample_count": sample_count,
        "threshold": round(threshold, 6),
    }
    log_event(
        "service.candidate.add_sample",
        {"detection_id": detection_id, "class_id": class_id},
        {"sample_id": sample_id, "sample_count": sample_count},
        (time.perf_counter() - t0) * 1000,
    )
    return payload


def delete_sample_service(db: Session, sample_id: int) -> dict[str, Any]:
    """刪除指定樣本及其特徵向量並重算類別代表特徵與門檻；僅剩 1 張時拒絕（SPEC 4.8、T18/T19）。"""
    t0 = time.perf_counter()
    sample = db.get(SampleImage, sample_id)
    if sample is None:
        raise AppError(ERR_RECORD_NOT_FOUND.code, ERR_RECORD_NOT_FOUND.message, ERR_RECORD_NOT_FOUND.hint, 404)

    class_id = int(sample.class_id)
    # 鎖定類別列防止並行刪除同時通過 >= 1 檢查
    db.execute(select(PartClass).where(PartClass.class_id == class_id).with_for_update()).scalar_one_or_none()
    total_in_class = int(
        db.execute(select(func.count()).select_from(SampleImage).where(SampleImage.class_id == class_id)).scalar_one()
    )
    if total_in_class <= 1:
        raise AppError(
            ERR_LAST_SAMPLE_CANNOT_DELETE.code,
            ERR_LAST_SAMPLE_CANNOT_DELETE.message,
            ERR_LAST_SAMPLE_CANNOT_DELETE.hint,
            ERR_LAST_SAMPLE_CANNOT_DELETE.status_code,
        )

    pending_logs: list[tuple[str, object, str]] = []
    for _mname, (sample_emb_tbl, _proto_tbl, _det_tbl) in VECTOR_TABLES_BY_MODEL.items():
        emb_row = db.get(sample_emb_tbl, sample_id)
        if emb_row is not None:
            pending_logs.append((sample_emb_tbl.__tablename__, sample_id, "delete"))
            db.delete(emb_row)
    db.flush()

    file_rel = str(sample.file_path)
    source_val = str(sample.source)
    db.delete(sample)
    db.flush()
    pending_logs.append(("sample_image", sample_id, "delete"))

    active_model = get_active_image_model_name(db)
    active_threshold = 0.0
    active_count = total_in_class - 1
    for mname, (sample_emb_tbl, proto_tbl, _det_tbl) in VECTOR_TABLES_BY_MODEL.items():
        rem_cnt = int(
            db.execute(
                select(func.count())
                .select_from(sample_emb_tbl)
                .join(SampleImage, SampleImage.sample_id == sample_emb_tbl.sample_id)
                .where(SampleImage.class_id == class_id)
            ).scalar_one()
        )
        if rem_cnt > 0:
            thr, cnt = recompute_class_prototype(db, class_id, mname, pending_logs)
            if mname == active_model:
                active_threshold = thr
                active_count = cnt
        else:
            stale_proto = db.get(proto_tbl, class_id)
            if stale_proto is not None:
                db.delete(stale_proto)
                pending_logs.append((proto_tbl.__tablename__, class_id, "delete"))

    commit_and_log(db, pending_logs)
    # 使用者樣本與匯入資料集複製來的樣本（samples/ds<編號>/）才刪檔；T-LESS 原始影像保留
    if file_rel.startswith("samples/") and (source_val == "user" or file_rel.startswith("samples/ds")):
        (get_settings().data_path / file_rel).unlink(missing_ok=True)

    log_event(
        "service.sample.delete",
        {"sample_id": sample_id, "class_id": class_id},
        {"sample_count": active_count, "threshold": round(active_threshold, 6)},
        (time.perf_counter() - t0) * 1000,
    )
    return {
        "deleted": True,
        "sample_id": int(sample_id),
        "class_id": class_id,
        "sample_count": active_count,
        "threshold": round(active_threshold, 6),
    }
