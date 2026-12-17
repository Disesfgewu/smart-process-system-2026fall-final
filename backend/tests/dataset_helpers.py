"""資料集匯入測試共用：產生合成影像資料集、等待背景匯入完成與清理。"""

from __future__ import annotations

import io
import shutil
import time
import zipfile
from pathlib import Path

from PIL import Image, ImageDraw
from sqlalchemy import select

from app.db.models import Dataset
from app.db.session import get_session_factory, seed_initial_data
from app.services.datasets import activate_dataset_service, delete_dataset_service, list_datasets_service

SHAPES = ("circle", "square", "triangle")


def draw_shape(shape: str, idx: int, size: int = 160) -> Image.Image:
    """黑底白色幾何圖形，每張略為改變大小與位置。"""
    im = Image.new("RGB", (size, size), (0, 0, 0))
    d = ImageDraw.Draw(im)
    r = 40 + idx * 6
    cx, cy = size // 2 + (idx - 2) * 5, size // 2 - (idx - 2) * 4
    if shape == "circle":
        d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=(230, 230, 230))
    elif shape == "square":
        d.rectangle((cx - r, cy - r, cx + r, cy + r), fill=(200, 120, 60))
    else:
        d.polygon([(cx, cy - r), (cx - r, cy + r), (cx + r, cy + r)], fill=(80, 180, 220))
    return im


def png_bytes(im: Image.Image) -> bytes:
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return buf.getvalue()


def write_folder_dataset(root: Path, per_class: int = 4, corrupt: bool = False) -> None:
    """在 root 底下建立 3 個類別資料夾；corrupt=True 時所有檔案內容都不是影像。"""
    for shape in SHAPES:
        (root / shape).mkdir(parents=True, exist_ok=True)
        for i in range(per_class):
            data = b"not an image" if corrupt else png_bytes(draw_shape(shape, i))
            (root / shape / f"{i}.png").write_bytes(data)


def build_zip(per_class: int = 4, wrapper: str = "mydata", bad_file: bool = True) -> bytes:
    """建立含包裝資料夾的 zip；bad_file=True 時多放一張無法讀取的影像。"""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for shape in SHAPES:
            for i in range(per_class):
                zf.writestr(f"{wrapper}/{shape}/{i}.png", png_bytes(draw_shape(shape, i)))
        if bad_file:
            zf.writestr(f"{wrapper}/circle/broken.jpg", b"broken")
        zf.writestr(f"{wrapper}/readme.txt", "ignored")
        zf.writestr("__MACOSX/._x.png", b"ignored")
    return buf.getvalue()


def wait_for_import(dataset_id: int, timeout: float = 600.0) -> dict:
    """輪詢直到資料集不再是 importing。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        with get_session_factory()() as db:
            item = next(d for d in list_datasets_service(db)["items"] if d["dataset_id"] == dataset_id)
        if item["status"] != "importing":
            return item
        time.sleep(1.0)
    raise AssertionError(f"dataset {dataset_id} import timed out")


def restore_and_delete(dataset_ids: list[int], folders: list[Path] = ()) -> None:
    """還原 T-LESS 為使用中並刪除測試建立的資料集與資料夾。"""
    with get_session_factory()() as db:
        seed_initial_data(db)
        builtin = db.execute(select(Dataset).where(Dataset.source == "builtin")).scalars().first()
        if builtin is not None and not builtin.is_active:
            activate_dataset_service(db, int(builtin.dataset_id))
        for ds_id in dataset_ids:
            if db.get(Dataset, ds_id) is not None:
                row = db.get(Dataset, ds_id)
                if row.status == "importing":
                    row.status = "failed"
                    db.commit()
                delete_dataset_service(db, ds_id)
    for f in folders:
        shutil.rmtree(f, ignore_errors=True)
