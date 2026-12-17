"""輪廓分割模組：每張照片計算一次 MobileSAM 影像編碼，每個框各解碼一次（SPEC 5.2）。"""

from __future__ import annotations

import threading
import time
from collections.abc import Sequence
from pathlib import Path

import numpy as np
import torch
from PIL import Image

from app.applog import log_event
from app.vision.locate import LocatedBox
from app.vision.registry import get_mobilesam

# SamPredictor 為全域單例且 set_image 與 predict 之間保有影像狀態；
# 工具以 asyncio.to_thread 並行執行時，須序列化整段編碼與解碼，避免遮罩套到別張照片。
_predictor_lock = threading.Lock()


def _sync_cuda() -> None:
    if torch.cuda.is_available():
        torch.cuda.synchronize()


def segment_boxes(
    image: Image.Image,
    boxes: Sequence[LocatedBox],
    save_dir: Path | None = None,
    file_prefix: str = "mask",
    data_root: Path | None = None,
) -> list[tuple[np.ndarray, str | None]]:
    """使用 MobileSAM 對單一影像的多個方框產生二值遮罩，並可選擇存為 PNG。"""
    if not boxes:
        return []

    rgb_np = np.asarray(image.convert("RGB"), dtype=np.uint8)
    predictor = get_mobilesam()
    with _predictor_lock:
        return _segment_locked(predictor, rgb_np, boxes, save_dir, file_prefix, data_root)


def _segment_locked(
    predictor: object,
    rgb_np: np.ndarray,
    boxes: Sequence[LocatedBox],
    save_dir: Path | None,
    file_prefix: str,
    data_root: Path | None,
) -> list[tuple[np.ndarray, str | None]]:

    t_enc = time.perf_counter()
    with torch.inference_mode():
        predictor.set_image(rgb_np)
        _sync_cuda()
    encode_ms = (time.perf_counter() - t_enc) * 1000

    if save_dir is not None:
        save_dir.mkdir(parents=True, exist_ok=True)

    results: list[tuple[np.ndarray, str | None]] = []
    t_dec = time.perf_counter()
    with torch.inference_mode():
        for idx, box in enumerate(boxes):
            x1, y1, x2, y2 = box.xyxy
            box_arr = np.array([x1, y1, x2, y2], dtype=np.float32)
            masks, _scores, _logits = predictor.predict(box=box_arr, multimask_output=False)
            mask_bool = np.asarray(masks[0], dtype=bool)
            rel_path: str | None = None
            if save_dir is not None:
                out_file = save_dir / f"{file_prefix}_{idx:03d}.png"
                Image.fromarray(mask_bool.astype(np.uint8) * 255, mode="L").save(out_file)
                if data_root is not None:
                    rel_path = out_file.resolve().relative_to(data_root.resolve()).as_posix()
                else:
                    rel_path = out_file.as_posix()
            results.append((mask_bool, rel_path))
        _sync_cuda()
    decode_ms = (time.perf_counter() - t_dec) * 1000

    log_event(
        "vision.segment.boxes",
        {"image_shape": rgb_np.shape, "box_count": len(boxes)},
        {"encode_ms": round(encode_ms, 2), "decode_ms": round(decode_ms, 2)},
        encode_ms + decode_ms,
    )
    return results
