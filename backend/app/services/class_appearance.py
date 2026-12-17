"""類別外觀描述用的樣本影像：挑數張不同角度，裁掉黑邊後放大。"""

from __future__ import annotations

import io
import time

from PIL import Image
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.applog import log_event
from app.config import get_settings
from app.db.models import SampleImage
from app.vision.foreground import single_dark_foreground

VIEW_COUNT = 4
VIEW_SIZE = 384


def _crop_view(path: str) -> bytes:
    with Image.open(get_settings().data_path / path) as source:
        image = source.convert("RGB")
    box = single_dark_foreground(image, image.size)
    if box is not None:
        x, y, w, h = box
        image = image.crop((x, y, x + w, y + h))
    scale = VIEW_SIZE / max(image.size)
    image = image.resize((round(image.width * scale), round(image.height * scale)), Image.Resampling.LANCZOS)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def load_sample_views(db: Session, class_id: int) -> tuple[tuple[int, ...], list[bytes]]:
    """回傳平均分散於樣本順序中的樣本編號與裁切後 PNG；沒有樣本時兩者皆空。"""
    t0 = time.perf_counter()
    rows = db.execute(
        select(SampleImage.sample_id, SampleImage.file_path)
        .where(SampleImage.class_id == class_id)
        .order_by(SampleImage.sample_id.asc())
    ).all()
    count = min(VIEW_COUNT, len(rows))
    picked = [rows[i * len(rows) // count] for i in range(count)]
    ids = tuple(int(row.sample_id) for row in picked)
    views = [_crop_view(str(row.file_path)) for row in picked]
    log_event(
        "service.catalog.load_sample_views",
        {"class_id": class_id},
        {"sample_ids": list(ids)},
        (time.perf_counter() - t0) * 1000,
    )
    return ids, views
