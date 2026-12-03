"""影像前處理與 DINOv2 CLS 特徵擷取模組（SPEC 5.3，純推論）。"""

from __future__ import annotations

import time
from collections.abc import Sequence

import numpy as np
import torch
from PIL import Image
from torchvision import transforms

from app.applog import log_event
from app.vision.registry import get_device, get_dinov2

_INPUT_SIZE = 224
_TRANSFORM = transforms.Compose(
    [
        transforms.Resize((_INPUT_SIZE, _INPUT_SIZE), interpolation=transforms.InterpolationMode.BICUBIC),
        transforms.ToTensor(),
        transforms.Normalize(mean=(0.485, 0.456, 0.406), std=(0.229, 0.224, 0.225)),
    ]
)


def tight_crop_foreground(image: Image.Image, thr: int = 25, margin: float = 0.05) -> Image.Image:
    """與 cls_bench.tight 相同：非黑前景邊界加上長邊比例留白。"""
    image = image.convert("RGB")
    a = np.asarray(image).max(axis=2)
    ys, xs = np.where(a > thr)
    if len(xs) == 0:
        return image
    x1, x2, y1, y2 = xs.min(), xs.max(), ys.min(), ys.max()
    m = int(max(x2 - x1, y2 - y1) * margin)
    w, h = image.size
    return image.crop((max(0, x1 - m), max(0, y1 - m), min(w, x2 + m + 1), min(h, y2 + m + 1)))


def pad_to_square(image: Image.Image, fill: tuple[int, int, int] = (0, 0, 0)) -> Image.Image:
    """將任意尺寸影像以黑底補齊成置中正方形，與 T-LESS 樣本一致。"""
    rgb = image.convert("RGB")
    w, h = rgb.size
    if w == h:
        return rgb
    side = max(w, h)
    canvas = Image.new("RGB", (side, side), fill)
    canvas.paste(rgb, ((side - w) // 2, (side - h) // 2))
    return canvas


def crop_masked_part(
    image: Image.Image,
    bbox: tuple[int, int, int, int],
    mask: np.ndarray | None = None,
) -> Image.Image:
    """依方框裁切並將遮罩以外區域塗黑，與樣本黑底一致（SPEC 5.3 步驟 1）。"""
    rgb_np = np.asarray(image.convert("RGB"), dtype=np.uint8)
    img_h, img_w = rgb_np.shape[:2]
    x, y, w, h = bbox
    x1 = max(0, min(img_w, int(x)))
    y1 = max(0, min(img_h, int(y)))
    x2 = max(x1 + 1, min(img_w, int(x + w)))
    y2 = max(y1 + 1, min(img_h, int(y + h)))
    crop = rgb_np[y1:y2, x1:x2].copy()

    if mask is not None and mask.shape[:2] == (img_h, img_w):
        mask_crop = np.asarray(mask[y1:y2, x1:x2], dtype=bool)
        if mask_crop.any():
            crop[~mask_crop] = 0
    return Image.fromarray(crop, mode="RGB")


def l2_normalize_rows(arr: np.ndarray) -> np.ndarray:
    arr32 = np.asarray(arr, dtype=np.float32)
    if arr32.ndim == 1:
        norm = float(np.linalg.norm(arr32))
        return arr32 / max(norm, 1e-12)
    norms = np.linalg.norm(arr32, axis=1, keepdims=True)
    return arr32 / np.maximum(norms, 1e-12)


def extract_embeddings(
    images: Sequence[Image.Image],
    model_name: str = "dinov2_vits14",
    batch_size: int = 32,
) -> np.ndarray:
    """批次計算影像之 L2 正規化 DINOv2 CLS 特徵向量。"""
    if not images:
        dim = 384 if model_name == "dinov2_vits14" else 768
        return np.zeros((0, dim), dtype=np.float32)

    t0 = time.perf_counter()
    model = get_dinov2(model_name)
    device = get_device()

    tensors = [_TRANSFORM(pad_to_square(img)) for img in images]
    outputs: list[np.ndarray] = []
    with torch.inference_mode():
        for start in range(0, len(tensors), batch_size):
            batch = torch.stack(tensors[start : start + batch_size]).to(device)
            feats = model(batch).detach().cpu().numpy().astype(np.float32)
            outputs.append(feats)
        if torch.cuda.is_available():
            torch.cuda.synchronize()

    stacked = l2_normalize_rows(np.vstack(outputs))
    elapsed_ms = (time.perf_counter() - t0) * 1000
    log_event(
        "vision.embed.extract_embeddings",
        {"count": len(images), "model": model_name},
        {"shape": stacked.shape, "dtype": str(stacked.dtype)},
        elapsed_ms,
    )
    return stacked


def extract_embedding(image: Image.Image, model_name: str = "dinov2_vits14") -> np.ndarray:
    """計算單張影像之 L2 正規化 DINOv2 CLS 特徵向量。"""
    return extract_embeddings([image], model_name=model_name, batch_size=1)[0]
