"""範例／指定類別找法的第二階段確認參考向量解析（自 vision_db 拆出）。"""

from __future__ import annotations

import numpy as np
from PIL import Image
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db.models import PartClass, SampleImage
from app.errors import ERR_CLASS_NOT_FOUND, ERR_RECORD_NOT_FOUND, AppError
from app.services.vision_db import get_vector_models
from app.vision.classify import DEFAULT_GRACE_MARGIN
from app.vision.embed import extract_embedding, tight_crop_foreground
from app.vision.locate import crop_example_box, prepare_image


def resolve_confirm_ref(
    db: Session,
    find_mode: str,
    src_img: Image.Image,
    class_id: int | None,
    example_bbox: tuple[int, int, int, int] | None,
    model_name: str,
    allow_downscale: bool,
    confirm_threshold: float | None,
) -> tuple[list[Image.Image], np.ndarray, float]:
    """依找法取得範例查詢影像、第二階段確認參考向量及門檻。"""
    if find_mode == "class":
        if class_id is None:
            raise AppError(ERR_CLASS_NOT_FOUND.code, ERR_CLASS_NOT_FOUND.message, ERR_CLASS_NOT_FOUND.hint, 404)
        pcls = db.get(PartClass, class_id)
        if pcls is None or pcls.status != "active":
            raise AppError(ERR_CLASS_NOT_FOUND.code, ERR_CLASS_NOT_FOUND.message, ERR_CLASS_NOT_FOUND.hint, 404)
        samples = (
            db.execute(
                select(SampleImage.file_path)
                .where(SampleImage.class_id == class_id)
                .order_by(SampleImage.sample_id)
                .limit(3)
            )
            .scalars()
            .all()
        )
        if not samples:
            raise AppError(ERR_CLASS_NOT_FOUND.code, ERR_CLASS_NOT_FOUND.message, ERR_CLASS_NOT_FOUND.hint, 404)
        data_root = get_settings().data_path
        q_imgs = []
        for s in samples:
            with Image.open(data_root / s) as raw_s:
                q_imgs.append(tight_crop_foreground(raw_s, thr=25, margin=0.05))
        _s, proto_tbl, _d = get_vector_models(model_name)
        proto_row = db.get(proto_tbl, class_id)
        if proto_row is None:
            raise AppError(ERR_CLASS_NOT_FOUND.code, ERR_CLASS_NOT_FOUND.message, ERR_CLASS_NOT_FOUND.hint, 404)
        thr = confirm_threshold if confirm_threshold is not None else max(0.0, float(proto_row.threshold) - DEFAULT_GRACE_MARGIN)
        return q_imgs, np.asarray(proto_row.embedding, dtype=np.float32), thr

    if example_bbox is None:
        raise AppError(ERR_RECORD_NOT_FOUND.code, ERR_RECORD_NOT_FOUND.message, ERR_RECORD_NOT_FOUND.hint, 404)
    proc_img, scale = prepare_image(src_img, allow_downscale=allow_downscale)
    sx, sy, sw, sh = (int(round(v * scale)) for v in example_bbox)
    ex_crop = crop_example_box(proc_img, (sx, sy, sw, sh))
    ref_vec = extract_embedding(ex_crop, model_name=model_name)
    thr = confirm_threshold if confirm_threshold is not None else 0.75
    return [ex_crop], ref_vec, thr
