"""VisionBackend protocol and shared image loading, cropping, and overlay utilities."""

from __future__ import annotations

import io
import math
from collections.abc import Sequence
from pathlib import Path
from typing import Protocol

import cv2
import numpy as np
from PIL import Image, UnidentifiedImageError

from src.core.config import write_atomic
from src.core.errors import BackendError, NotFoundError, ValidationError
from src.schemas.common import BBox

IMAGE_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".bmp", ".webp"})

_EXT_TO_PIL_FORMAT: dict[str, str] = {
    ".png": "PNG",
    ".jpg": "JPEG",
    ".jpeg": "JPEG",
    ".bmp": "BMP",
    ".webp": "WEBP",
    ".tif": "TIFF",
    ".tiff": "TIFF",
}

class VisionBackend(Protocol):
    """Strategy interface for locating a defect region within a query image."""

    def locate(
        self,
        query: Path,
        exemplar: Path,
        threshold: float,
        references: Sequence[Path] = (),
    ) -> tuple[BBox | None, float]:
        """Return (bbox, score) if score >= threshold, else (None, score)."""
        ...


def _load_rgb_image(path: Path) -> Image.Image:
    image_path = Path(path)
    if not image_path.exists():
        raise NotFoundError(f"Image file not found: {image_path}")
    try:
        with Image.open(image_path) as img:
            return img.convert("RGB")
    except (OSError, UnidentifiedImageError, ValueError) as exc:
        raise ValidationError(f"Failed to read image {image_path}: {exc}") from exc


def _image_dimensions(path: Path) -> tuple[int, int]:
    image_path = Path(path)
    if not image_path.exists():
        raise NotFoundError(f"Image file not found: {image_path}")
    try:
        with Image.open(image_path) as img:
            return img.size
    except (OSError, UnidentifiedImageError, ValueError) as exc:
        raise ValidationError(f"Failed to read image {image_path}: {exc}") from exc


def _load_rgb_array(path: Path) -> np.ndarray:
    return np.asarray(_load_rgb_image(path), dtype=np.uint8)


def _validate_bbox_in_bounds(bbox: BBox, width: int, height: int) -> None:
    if bbox.x2 > width or bbox.y2 > height:
        raise ValidationError(
            f"BBox ({bbox.x1}, {bbox.y1}, {bbox.x2}, {bbox.y2}) exceeds image size {width}x{height}"
        )


def _save_image_atomic(image: Image.Image, out: Path) -> None:
    out_path = Path(out)
    fmt = _EXT_TO_PIL_FORMAT.get(out_path.suffix.lower(), "PNG")
    buf = io.BytesIO()
    try:
        image.save(buf, format=fmt)
    except OSError as exc:
        raise BackendError(f"Failed to encode image {out_path}: {exc}") from exc
    write_atomic(out_path, buf.getvalue())


def crop(image: Path, bbox: BBox, out: Path) -> None:
    """Crop bbox from image and atomically write the result to out."""
    img = _load_rgb_image(image)
    _validate_bbox_in_bounds(bbox, img.width, img.height)
    cropped = img.crop((bbox.x1, bbox.y1, bbox.x2, bbox.y2))
    _save_image_atomic(cropped, out)


def draw_overlay(query: Path, bbox: BBox, score: float, out: Path) -> None:
    """Draw a bounding box and score label onto query and atomically save to out."""
    if not math.isfinite(score):
        raise ValidationError(f"score must be finite, got {score!r}")

    canvas = _load_rgb_array(query).copy()
    height, width = canvas.shape[:2]
    _validate_bbox_in_bounds(bbox, width, height)

    box_color = (239, 68, 68)  # bright red in RGB
    text_color = (255, 255, 255)
    thickness = max(2, min(width, height) // 160)

    cv2.rectangle(
        canvas,
        (bbox.x1, bbox.y1),
        (bbox.x2 - 1, bbox.y2 - 1),
        box_color,
        thickness,
    )

    label = f"{score:.2f}"
    font = cv2.FONT_HERSHEY_SIMPLEX
    font_scale = 0.5
    text_thickness = 1
    (text_w, text_h), baseline = cv2.getTextSize(label, font, font_scale, text_thickness)
    pad = 4
    bg_h = text_h + baseline + 2 * pad
    bg_w = text_w + 2 * pad

    bg_x1 = max(0, min(bbox.x1, max(0, width - bg_w)))
    bg_y1 = bbox.y1 - bg_h if bbox.y1 >= bg_h else bbox.y1
    bg_x2 = min(width - 1, bg_x1 + bg_w)
    bg_y2 = min(height - 1, bg_y1 + bg_h)

    cv2.rectangle(canvas, (bg_x1, bg_y1), (bg_x2, bg_y2), box_color, cv2.FILLED)
    cv2.putText(
        canvas,
        label,
        (bg_x1 + pad, min(height - 1, bg_y1 + pad + text_h)),
        font,
        font_scale,
        text_color,
        text_thickness,
        cv2.LINE_AA,
    )

    _save_image_atomic(Image.fromarray(canvas, mode="RGB"), out)
