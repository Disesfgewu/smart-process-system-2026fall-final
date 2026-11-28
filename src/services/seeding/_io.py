"""Shared HTTP download, atomic image I/O, and mask bounding-box helpers for seeding."""

from __future__ import annotations

import io
import logging
import math
from pathlib import Path, PurePosixPath
from typing import Any

import httpx
import numpy as np
from PIL import Image, UnidentifiedImageError

from src.core.config import write_atomic
from src.core.errors import BackendError, NotFoundError, ValidationError
from src.schemas.common import BBox
from src.services.vision.base import IMAGE_SUFFIXES

logger = logging.getLogger(__name__)

DEFAULT_HTTP_TIMEOUT = 60.0


def _copy_file_atomic(src: Path, dest: Path) -> None:
    if not src.is_file():
        raise NotFoundError(f"Source file not found: {src}")
    try:
        data = src.read_bytes()
    except OSError as exc:
        raise BackendError(f"Failed to copy {src} to {dest}: {exc}") from exc
    write_atomic(dest, data)


def _save_png_atomic(image: Image.Image, dest: Path) -> None:
    buf = io.BytesIO()
    try:
        image.save(buf, format="PNG")
    except OSError as exc:
        raise BackendError(f"Failed to encode PNG {dest}: {exc}") from exc
    write_atomic(dest, buf.getvalue())


def _http_client(
    transport: httpx.BaseTransport | None = None,
    timeout: float = DEFAULT_HTTP_TIMEOUT,
) -> httpx.Client:
    return httpx.Client(
        transport=transport,
        timeout=timeout,
        follow_redirects=True,
    )


def _safe_cache_dest(cache_dir: Path, rel_path: str) -> Path:
    """Resolve a remote-derived relative path strictly inside cache_dir."""
    if not isinstance(rel_path, str) or not rel_path or "\x00" in rel_path or "\\" in rel_path:
        raise ValidationError(f"Unsafe dataset download path: {rel_path!r}")
    posix = PurePosixPath(rel_path)
    if posix.is_absolute():
        raise ValidationError(f"Dataset download path must be relative: {rel_path!r}")
    parts = [part for part in posix.parts if part != "."]
    if not parts or any(part == ".." for part in parts):
        raise ValidationError(f"Dataset download path escapes cache directory: {rel_path!r}")

    base = cache_dir.resolve()
    dest = (base / PurePosixPath(*parts)).resolve()
    if dest == base or not dest.is_relative_to(base):
        raise ValidationError(f"Dataset download path escapes cache directory: {rel_path!r}")
    return dest


def _download_file(url: str, dest: Path, client: httpx.Client) -> bool:
    """Stream-download url to dest atomically; return False if already cached."""
    if dest.is_file() and dest.stat().st_size > 0:
        return False

    try:
        buf = bytearray()
        with client.stream("GET", url) as response:
            if response.status_code < 200 or response.status_code >= 300:
                raise BackendError(
                    f"Download failed with HTTP {response.status_code} for {url}"
                )
            for chunk in response.iter_bytes(65536):
                if chunk:
                    buf.extend(chunk)
        if not buf:
            raise BackendError(f"Downloaded empty response from {url}")
        write_atomic(dest, bytes(buf))
        logger.info("Downloaded %s -> %s", url, dest)
        return True
    except BackendError:
        raise
    except (httpx.HTTPError, OSError) as exc:
        raise BackendError(f"Failed to download {url}: {exc}") from exc


def _fetch_json(url: str, client: httpx.Client) -> Any:
    try:
        response = client.get(url)
    except httpx.HTTPError as exc:
        raise BackendError(f"HTTP request failed for {url}: {exc}") from exc
    if response.status_code < 200 or response.status_code >= 300:
        raise BackendError(f"HTTP {response.status_code} fetching {url}")
    try:
        return response.json()
    except ValueError as exc:
        raise BackendError(f"Invalid JSON response from {url}: {exc}") from exc


def _list_image_files(directory: Path) -> list[Path]:
    if not directory.is_dir():
        return []
    return sorted(
        p for p in directory.iterdir() if p.is_file() and p.suffix.lower() in IMAGE_SUFFIXES
    )


def _scaled_dimensions(width: int, height: int, max_long_side: int) -> tuple[int, int]:
    long_side = max(width, height)
    if long_side <= max_long_side:
        return width, height
    scale = max_long_side / float(long_side)
    return max(1, round(width * scale)), max(1, round(height * scale))


def _compute_mask_bbox(mask_dir: Path, target_w: int, target_h: int) -> BBox | None:
    mask_files = _list_image_files(mask_dir)
    if not mask_files:
        return None

    combined: np.ndarray | None = None
    mask_w = 0
    mask_h = 0

    for mask_path in mask_files:
        try:
            with Image.open(mask_path) as mask_img:
                arr = np.asarray(mask_img.convert("L"), dtype=np.uint8)
        except (OSError, UnidentifiedImageError, ValueError):
            continue
        if arr.ndim != 2 or arr.size == 0:
            continue
        if combined is None:
            combined = arr > 0
            mask_h, mask_w = arr.shape
        elif arr.shape == combined.shape:
            combined |= arr > 0

    if combined is None or mask_w <= 0 or mask_h <= 0:
        return None

    ys, xs = np.nonzero(combined)
    if ys.size == 0 or xs.size == 0:
        return None

    mx1 = int(xs.min())
    my1 = int(ys.min())
    mx2 = int(xs.max()) + 1
    my2 = int(ys.max()) + 1

    sx = target_w / float(mask_w)
    sy = target_h / float(mask_h)

    x1 = max(0, min(target_w - 2, int(math.floor(mx1 * sx))))
    y1 = max(0, min(target_h - 2, int(math.floor(my1 * sy))))
    x2 = max(x1 + 1, min(target_w, int(math.ceil(mx2 * sx))))
    y2 = max(y1 + 1, min(target_h, int(math.ceil(my2 * sy))))
    return BBox(x1=x1, y1=y1, x2=x2, y2=y2)
