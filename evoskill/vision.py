"""Vision backend protocol, template-matching, PatchCore & OS2D backends, and image helpers."""

from __future__ import annotations

import hashlib
import io
import logging
import math
import os
import re
import shutil
import sys
import tarfile
from collections import OrderedDict
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from functools import cache
from pathlib import Path, PurePosixPath
from typing import Any, Protocol
from uuid import uuid4

import cv2
import numpy as np
from PIL import Image, UnidentifiedImageError

from evoskill.config import Settings, get_settings, write_atomic
from evoskill.domain import BBox
from evoskill.errors import BackendError, NotFoundError, ValidationError

logger = logging.getLogger(__name__)

_DEFAULT_SCALES: tuple[float, ...] = (0.75, 0.85, 0.92, 1.0, 1.08, 1.15, 1.25)

_PATCHCORE_INPUT_SIZE = 224
_PATCHCORE_MIN_SIDE = 16
_PATCHCORE_IMAGENET_MEAN: tuple[float, float, float] = (0.485, 0.456, 0.406)
_PATCHCORE_IMAGENET_STD: tuple[float, float, float] = (0.229, 0.224, 0.225)
_PATCHCORE_SIGMA_FLOOR = 1e-6
_PATCHCORE_Z_DIVISOR = 6.0
_PATCHCORE_BBOX_RATIO = 0.5
_PATCHCORE_CACHE_MAX_BANKS = 8
_PATCHCORE_INSTALL_CMD = "uv sync --extra patchcore"

OS2D_REPO_URL = "https://github.com/aosokin/os2d"
OS2D_COMMIT = "817ffb15a8cbc353e4f94debe419902d4dd83a22"
OS2D_ARCHIVE_URL = f"https://github.com/aosokin/os2d/archive/{OS2D_COMMIT}.tar.gz"
OS2D_LICENSE = "MIT"
OS2D_WEIGHTS_FILENAME = "os2d_v2-train.pth"
OS2D_WEIGHTS_GDRIVE_ID = "1l_aanrxHj14d_QkCpein8wFmainNAzo8"
OS2D_WEIGHTS_GDRIVE_VIEW_URL = f"https://drive.google.com/open?id={OS2D_WEIGHTS_GDRIVE_ID}"
OS2D_WEIGHTS_SHA256 = "547a0d57a8e495379fcb72dde411ac69a763f0a6552bc84e069907e7ab73179c"
OS2D_WEIGHTS_URLS: tuple[str, ...] = (
    (
        "https://drive.usercontent.google.com/download"
        f"?id={OS2D_WEIGHTS_GDRIVE_ID}&export=download&confirm=t"
    ),
    f"https://docs.google.com/uc?export=download&id={OS2D_WEIGHTS_GDRIVE_ID}",
)

_OS2D_INSTALL_CMD = "uv sync --extra os2d"
_OS2D_DEFAULT_INPUT_SIZE = 800
_OS2D_MIN_QUERY_SIDE = 32
_OS2D_MIN_EXEMPLAR_SIDE = 16
_OS2D_CACHE_MAX_EXEMPLARS = 8
_OS2D_SOURCE_MARKER = Path("os2d") / "modeling" / "model.py"
_OS2D_DEFAULT_SOURCE_TIMEOUT = 60.0
_OS2D_DEFAULT_WEIGHTS_TIMEOUT = 180.0
_OS2D_STREAM_CHUNK_BYTES = 262_144

_OS2D_SOURCE_PATCHES: tuple[tuple[str, str, str, str], ...] = (
    (
        "os2d/modeling/model.py",
        "checkpoint = torch.load(path)",
        'checkpoint = torch.load(path, map_location="cuda" if self.is_cuda else "cpu", '
        "weights_only=False)",
        "PyTorch 2.x CPU map_location and weights_only=False for full checkpoint load",
    ),
    (
        "os2d/modeling/model.py",
        "model_data = torch.load(init_affine_transform_path)",
        "model_data = torch.load(init_affine_transform_path, "
        'map_location="cuda" if self.is_cuda else "cpu", weights_only=False)',
        "PyTorch 2.x CPU map_location and weights_only=False for affine transform checkpoint",
    ),
    (
        "os2d/modeling/model.py",
        "model_data = torch.load(path)",
        'model_data = torch.load(path, map_location="cuda" if self.is_cuda else "cpu", '
        "weights_only=False)",
        "PyTorch 2.x CPU map_location and weights_only=False for backbone fallback load",
    ),
    (
        "os2d/modeling/head.py",
        "y_grid, x_grid = torch.meshgrid( torch.arange(template_fm_size.h), "
        "torch.arange(template_fm_size.w) )",
        "y_grid, x_grid = torch.meshgrid( torch.arange(template_fm_size.h), "
        'torch.arange(template_fm_size.w), indexing="ij" )',
        "PyTorch 2.x explicit indexing='ij' for torch.meshgrid",
    ),
    (
        "os2d/modeling/head.py",
        "Each point has two coordinates: x \\in [-1, 1] and y \\in  [-1,1].",
        "Each point has two coordinates: x \\\\in [-1, 1] and y \\\\in  [-1,1].",
        "Python 3.12 docstring escape sequence fix",
    ),
    (
        "os2d/utils/logger.py",
        'eval_pattern = f"mAP@0.50\\s({numeric_const_pattern})"',
        'eval_pattern = rf"mAP@0.50\\s({numeric_const_pattern})"',
        "Python 3.12 raw f-string regex escape fix",
    ),
)

_EXT_TO_PIL_FORMAT: dict[str, str] = {
    ".png": "PNG",
    ".jpg": "JPEG",
    ".jpeg": "JPEG",
    ".bmp": "BMP",
    ".webp": "WEBP",
    ".tif": "TIFF",
    ".tiff": "TIFF",
}

PatchExtractor = Callable[[Path], tuple[np.ndarray, tuple[int, int]]]
Os2dDetector = Callable[[Path, Path], tuple[np.ndarray, np.ndarray, tuple[int, int]]]
BackendResolver = Callable[[str | None], "VisionBackend"]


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


class TemplateMatchBackend:
    """Multi-scale OpenCV normalized cross-correlation (TM_CCOEFF_NORMED) matcher."""

    def __init__(self, scales: Sequence[float] = _DEFAULT_SCALES) -> None:
        parsed = tuple(float(s) for s in scales)
        if not parsed or any(not math.isfinite(s) or s <= 0.0 for s in parsed):
            raise ValidationError("scales must be a non-empty sequence of positive finite floats")
        self._scales = parsed

    def locate(
        self,
        query: Path,
        exemplar: Path,
        threshold: float,
        references: Sequence[Path] = (),
    ) -> tuple[BBox | None, float]:
        del references  # Template matching relies solely on the defect exemplar crop.
        if not math.isfinite(threshold):
            raise ValidationError(f"threshold must be finite, got {threshold!r}")

        query_arr = _load_rgb_array(query)
        exemplar_arr = _load_rgb_array(exemplar)

        qh, qw = query_arr.shape[:2]
        th, tw = exemplar_arr.shape[:2]

        best_score = -math.inf
        best_bbox: BBox | None = None

        for scale in self._scales:
            if math.isclose(scale, 1.0, rel_tol=0.0, abs_tol=1e-9):
                scaled_w, scaled_h = tw, th
                tmpl = exemplar_arr
            else:
                scaled_w = round(tw * scale)
                scaled_h = round(th * scale)
                if scaled_w < 2 or scaled_h < 2:
                    continue
                interp = cv2.INTER_AREA if scale < 1.0 else cv2.INTER_LINEAR
                tmpl = cv2.resize(exemplar_arr, (scaled_w, scaled_h), interpolation=interp)

            if scaled_w > qw or scaled_h > qh:
                continue

            try:
                response = cv2.matchTemplate(query_arr, tmpl, cv2.TM_CCOEFF_NORMED)
                _, max_val, _, max_loc = cv2.minMaxLoc(response)
            except cv2.error as exc:
                logger.error("OpenCV template matching failed: %s", exc)
                raise BackendError(f"Template matching failed: {exc}") from exc

            if not math.isfinite(max_val):
                continue

            if max_val > best_score:
                x1, y1 = int(max_loc[0]), int(max_loc[1])
                x2 = min(qw, x1 + scaled_w)
                y2 = min(qh, y1 + scaled_h)
                if x2 > x1 and y2 > y1:
                    best_score = float(max_val)
                    best_bbox = BBox(x1=x1, y1=y1, x2=x2, y2=y2)

        if best_bbox is None:
            return None, 0.0

        score = float(max(0.0, min(1.0, best_score)))
        if score >= threshold:
            return best_bbox, score
        return None, score


# --- PatchCore-style few-shot anomaly detection backend ----------------------


def _require_torch_modules() -> tuple[Any, Any]:
    """Lazily import optional torch and torchvision dependencies."""
    try:
        import torch
        import torchvision
    except ImportError as exc:
        raise BackendError(
            "PatchCore vision backend requires optional dependencies 'torch' and 'torchvision'. "
            f"Install them with: {_PATCHCORE_INSTALL_CMD}"
        ) from exc
    return torch, torchvision


def _aspect_preserving_resize_dims(
    width: int,
    height: int,
    target_long_side: int,
) -> tuple[int, int]:
    long_side = max(width, height)
    scale = target_long_side / float(long_side)
    new_w = max(_PATCHCORE_MIN_SIDE, round(width * scale))
    new_h = max(_PATCHCORE_MIN_SIDE, round(height * scale))
    return new_w, new_h


class _TorchWideResNet50Extractor:
    """CPU wide_resnet50_2 (layer2 + layer3) patch feature extractor."""

    def __init__(self, input_size: int = _PATCHCORE_INPUT_SIZE) -> None:
        if input_size < _PATCHCORE_MIN_SIDE:
            raise ValidationError(f"input_size must be >= {_PATCHCORE_MIN_SIDE}")
        _require_torch_modules()
        self._input_size = input_size
        self._model: Any = None
        self._avgpool: Any = None

    def _ensure_model(self) -> None:
        if self._model is not None:
            return
        torch, _ = _require_torch_modules()
        try:
            from torchvision.models import Wide_ResNet50_2_Weights, wide_resnet50_2

            torch.manual_seed(0)
            model = wide_resnet50_2(weights=Wide_ResNet50_2_Weights.IMAGENET1K_V1)
            model.eval().to(torch.device("cpu"))
            self._model = model
            self._avgpool = torch.nn.AvgPool2d(kernel_size=3, stride=1, padding=1)
        except Exception as exc:
            raise BackendError(f"Failed to load wide_resnet50_2 weights: {exc}") from exc

    def __call__(self, path: Path) -> tuple[np.ndarray, tuple[int, int]]:
        torch, _ = _require_torch_modules()
        import torch.nn.functional as F

        self._ensure_model()
        rgb = _load_rgb_image(path)
        new_w, new_h = _aspect_preserving_resize_dims(rgb.width, rgb.height, self._input_size)
        if (new_w, new_h) != rgb.size:
            rgb = rgb.resize((new_w, new_h), Image.Resampling.BILINEAR)

        arr = np.asarray(rgb, dtype=np.float32) / 255.0
        mean = np.asarray(_PATCHCORE_IMAGENET_MEAN, dtype=np.float32)
        std = np.asarray(_PATCHCORE_IMAGENET_STD, dtype=np.float32)
        arr = (arr - mean) / std
        tensor = torch.from_numpy(arr.transpose(2, 0, 1)).unsqueeze(0)

        try:
            with torch.no_grad():
                m = self._model
                h = m.conv1(tensor)
                h = m.bn1(h)
                h = m.relu(h)
                h = m.maxpool(h)
                h = m.layer1(h)
                f2 = m.layer2(h)
                f3 = m.layer3(f2)

                f2 = self._avgpool(f2)
                f3 = self._avgpool(f3)
                f3 = F.interpolate(f3, size=f2.shape[-2:], mode="bilinear", align_corners=False)
                cat = torch.cat([f2, f3], dim=1)
                grid_h, grid_w = int(cat.shape[2]), int(cat.shape[3])
                patches = (
                    cat.squeeze(0)
                    .permute(1, 2, 0)
                    .reshape(-1, cat.shape[1])
                    .cpu()
                    .numpy()
                    .astype(np.float32, copy=False)
                )
        except Exception as exc:
            raise BackendError(f"PatchCore feature extraction failed for {path}: {exc}") from exc

        return patches, (grid_h, grid_w)


@dataclass(frozen=True)
class _MemoryBank:
    """Cached good-reference patch memory bank and leave-one-out statistics."""

    bank: np.ndarray
    bank_t: np.ndarray
    bank_sq: np.ndarray
    mu: float
    sigma: float


def _nearest_patch_distances(
    query_patches: np.ndarray,
    bank: np.ndarray,
    bank_t: np.ndarray,
    bank_sq: np.ndarray,
    *,
    exclude_slice: tuple[int, int] | None = None,
) -> np.ndarray:
    """Compute exact Euclidean 1-NN distance for every query patch against bank."""
    q_sq = np.einsum("ij,ij->i", query_patches, query_patches)[:, np.newaxis]
    dists_sq = q_sq + bank_sq[np.newaxis, :] - 2.0 * (query_patches @ bank_t)
    if exclude_slice is not None:
        start, end = exclude_slice
        dists_sq[:, start:end] = np.inf
    nn_idx = np.argmin(dists_sq, axis=1)
    diff = query_patches.astype(np.float64, copy=False) - bank[nn_idx].astype(
        np.float64, copy=False
    )
    return np.linalg.norm(diff, axis=1)


def _top_percent_mean(distances: np.ndarray) -> float:
    """Mean of the largest 1% patch distances (at least 1 patch)."""
    n = int(distances.size)
    top_m = max(1, (n + 99) // 100)
    top_vals = np.partition(distances, n - top_m)[n - top_m :]
    return float(np.mean(top_vals))


def _anomaly_map_to_bbox(anomaly_map: np.ndarray, orig_w: int, orig_h: int) -> BBox:
    """Bounding box enclosing patches >= 50% of max patch distance, mapped to image pixels."""
    grid_h, grid_w = anomaly_map.shape
    max_dist = float(anomaly_map.max())
    rows, cols = np.nonzero(anomaly_map >= _PATCHCORE_BBOX_RATIO * max_dist)
    r_min = int(rows.min())
    r_max = int(rows.max()) + 1
    c_min = int(cols.min())
    c_max = int(cols.max()) + 1

    sx = orig_w / float(grid_w)
    sy = orig_h / float(grid_h)
    x1 = max(0, min(orig_w - 1, int(math.floor(c_min * sx))))
    y1 = max(0, min(orig_h - 1, int(math.floor(r_min * sy))))
    x2 = max(x1 + 1, min(orig_w, int(math.ceil(c_max * sx))))
    y2 = max(y1 + 1, min(orig_h, int(math.ceil(r_max * sy))))
    return BBox(x1=x1, y1=y1, x2=x2, y2=y2)


class PatchCoreBackend:
    """PatchCore-style few-shot visual anomaly detection using good reference images.

    Uses a memory bank of patch embeddings extracted from ``references`` (ignoring
    ``exemplar``), calibrates anomaly scores via leave-one-out population mean/std
    (``ddof=0``, sigma floor ``1e-6``) over ``references``, and maps
    ``clip(((raw - mu) / sigma) / 6, 0, 1)`` to ``[0, 1]``.
    """

    def __init__(
        self,
        extractor: PatchExtractor | None = None,
        *,
        max_cached_banks: int = _PATCHCORE_CACHE_MAX_BANKS,
    ) -> None:
        if max_cached_banks < 1:
            raise ValidationError("max_cached_banks must be >= 1")
        self._extractor: PatchExtractor = (
            extractor if extractor is not None else _TorchWideResNet50Extractor()
        )
        self._max_cached_banks = int(max_cached_banks)
        self._bank_cache: OrderedDict[tuple[tuple[str, int], ...], _MemoryBank] = OrderedDict()

    def _extract(self, path: Path) -> tuple[np.ndarray, tuple[int, int]]:
        raw_patches, grid_size = self._extractor(path)
        if not isinstance(grid_size, tuple) or len(grid_size) != 2:
            raise BackendError(
                f"Extractor must return (patches, (grid_h, grid_w)), got {grid_size!r}"
            )
        grid_h, grid_w = int(grid_size[0]), int(grid_size[1])
        patches = np.ascontiguousarray(raw_patches, dtype=np.float32)
        if patches.ndim != 2 or grid_h <= 0 or grid_w <= 0:
            raise BackendError(
                f"Invalid patch feature shape {patches.shape} for grid {(grid_h, grid_w)}"
            )
        if patches.shape[0] != grid_h * grid_w or patches.shape[1] == 0:
            raise BackendError(
                f"Patch count {patches.shape[0]} does not match grid {grid_h}x{grid_w}"
            )
        if not np.all(np.isfinite(patches)):
            raise BackendError(f"Non-finite patch features extracted from {path}")
        return patches, (grid_h, grid_w)

    def _reference_cache_key(self, ref_paths: Sequence[Path]) -> tuple[tuple[str, int], ...]:
        entries: list[tuple[str, int]] = []
        for path in ref_paths:
            if not path.is_file():
                raise NotFoundError(f"Reference image not found: {path}")
            stat = path.stat()
            entries.append((str(path.resolve()), stat.st_mtime_ns))
        entries.sort()
        return tuple(entries)

    def _get_or_build_bank(self, ref_paths: Sequence[Path]) -> _MemoryBank:
        cache_key = self._reference_cache_key(ref_paths)
        cached = self._bank_cache.get(cache_key)
        if cached is not None:
            self._bank_cache.move_to_end(cache_key)
            return cached

        ref_feats: list[np.ndarray] = []
        feature_dim: int | None = None
        for path in ref_paths:
            patches, _ = self._extract(path)
            if feature_dim is None:
                feature_dim = patches.shape[1]
            elif patches.shape[1] != feature_dim:
                raise BackendError(
                    f"Inconsistent feature dimension {patches.shape[1]} != {feature_dim}"
                )
            ref_feats.append(patches)

        bank = np.ascontiguousarray(np.concatenate(ref_feats, axis=0), dtype=np.float32)
        bank_t = np.ascontiguousarray(bank.T, dtype=np.float32)
        bank_sq = np.einsum("ij,ij->i", bank, bank).astype(np.float32, copy=False)

        loo_scores = np.empty(len(ref_feats), dtype=np.float64)
        offset = 0
        for idx, patches in enumerate(ref_feats):
            end = offset + patches.shape[0]
            dists = _nearest_patch_distances(
                patches,
                bank,
                bank_t,
                bank_sq,
                exclude_slice=(offset, end),
            )
            loo_scores[idx] = _top_percent_mean(dists)
            offset = end

        mu = float(np.mean(loo_scores))
        sigma = max(float(np.std(loo_scores, ddof=0)), _PATCHCORE_SIGMA_FLOOR)
        built = _MemoryBank(bank=bank, bank_t=bank_t, bank_sq=bank_sq, mu=mu, sigma=sigma)

        self._bank_cache[cache_key] = built
        if len(self._bank_cache) > self._max_cached_banks:
            self._bank_cache.popitem(last=False)
        return built

    def locate(
        self,
        query: Path,
        exemplar: Path,
        threshold: float,
        references: Sequence[Path] = (),
    ) -> tuple[BBox | None, float]:
        del exemplar  # PatchCore compares against good reference images rather than a defect crop.
        if not math.isfinite(threshold):
            raise ValidationError(f"threshold must be finite, got {threshold!r}")

        ref_paths = [Path(ref) for ref in references]
        if len(ref_paths) < 2:
            raise ValidationError(
                f"PatchCoreBackend requires at least 2 reference images, got {len(ref_paths)}"
            )

        query_path = Path(query)
        orig_w, orig_h = _image_dimensions(query_path)
        bank = self._get_or_build_bank(ref_paths)
        query_patches, (grid_h, grid_w) = self._extract(query_path)
        if query_patches.shape[1] != bank.bank.shape[1]:
            raise BackendError(
                f"Query feature dimension {query_patches.shape[1]} does not match "
                f"memory bank dimension {bank.bank.shape[1]}"
            )

        min_dists = _nearest_patch_distances(query_patches, bank.bank, bank.bank_t, bank.bank_sq)
        raw_score = _top_percent_mean(min_dists)
        z_score = (raw_score - bank.mu) / bank.sigma
        score = float(max(0.0, min(1.0, z_score / _PATCHCORE_Z_DIVISOR)))
        if score < threshold:
            return None, score

        bbox = _anomaly_map_to_bbox(min_dists.reshape(grid_h, grid_w), orig_w, orig_h)
        return bbox, score


# --- OS2D one-stage one-shot object detection backend -----------------------


def default_os2d_source_dir() -> Path:
    """Return the default storage path for pinned OS2D source code."""
    return get_settings().storage_dir / "third_party" / "os2d"


def default_os2d_weights_path(filename: str = OS2D_WEIGHTS_FILENAME) -> Path:
    """Return the default storage path for an OS2D checkpoint file."""
    return get_settings().storage_dir / "models" / "os2d" / filename


def _require_os2d_modules() -> tuple[Any, Any, Any]:
    """Lazily import optional torch, torchvision, and yacs dependencies for OS2D."""
    try:
        import torch
        import torchvision
        import yacs.config as yacs_config
    except ImportError as exc:
        raise BackendError(
            "OS2D vision backend requires optional dependencies 'torch', 'torchvision', "
            f"and 'yacs'. Install them with: {_OS2D_INSTALL_CMD}"
        ) from exc
    return torch, torchvision, yacs_config


def _patch_os2d_source(source_dir: Path) -> list[str]:
    """Apply minimal, idempotent PyTorch 2.x / Python 3.12 compatibility patches to OS2D."""
    applied: list[str] = []
    for rel_path, old_text, new_text, description in _OS2D_SOURCE_PATCHES:
        file_path = source_dir / rel_path
        if not file_path.is_file():
            raise BackendError(f"Expected OS2D source file missing for patching: {file_path}")
        try:
            content = file_path.read_text(encoding="utf-8")
        except OSError as exc:
            raise BackendError(f"Failed to read OS2D source file {file_path}: {exc}") from exc

        if new_text in content:
            continue
        if old_text not in content:
            raise BackendError(
                f"Cannot apply OS2D compatibility patch ({description}) to {file_path}: "
                "expected snippet not found"
            )
        updated = content.replace(old_text, new_text, 1)
        write_atomic(file_path, updated.encode("utf-8"))
        applied.append(f"{rel_path}: {description}")
    return applied


def _safe_extract_github_tarball(archive_bytes: bytes, dest_dir: Path) -> None:
    """Extract a GitHub source tarball into dest_dir, stripping its single top-level directory."""
    dest_resolved = dest_dir.resolve()
    dest_resolved.mkdir(parents=True, exist_ok=True)
    try:
        with tarfile.open(fileobj=io.BytesIO(archive_bytes), mode="r:gz") as tf:
            for member in tf.getmembers():
                posix = PurePosixPath(member.name)
                if posix.is_absolute() or ".." in posix.parts:
                    raise BackendError(f"Unsafe path in OS2D archive: {member.name!r}")
                if member.issym() or member.islnk() or member.isdev():
                    raise BackendError(
                        f"Unsupported link/device entry in OS2D archive: {member.name!r}"
                    )
                # Strip the top-level GitHub archive folder (e.g., os2d-<commit>/).
                rel_parts = [p for p in posix.parts[1:] if p not in ("", ".")]
                if not rel_parts:
                    continue
                target = (dest_resolved / Path(*rel_parts)).resolve()
                if not target.is_relative_to(dest_resolved):
                    raise BackendError(f"OS2D archive entry escapes destination: {member.name!r}")
                if member.isdir():
                    target.mkdir(parents=True, exist_ok=True)
                elif member.isfile():
                    extracted = tf.extractfile(member)
                    if extracted is None:
                        continue
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(extracted.read())
    except tarfile.TarError as exc:
        raise BackendError(f"Failed to extract OS2D source archive: {exc}") from exc


def ensure_os2d_source(
    dest_dir: Path | None = None,
    *,
    timeout: float = _OS2D_DEFAULT_SOURCE_TIMEOUT,
) -> Path:
    """Ensure pinned aosokin/os2d source code exists locally with PyTorch 2.x patches applied.

    Skips downloading when ``dest_dir/os2d/modeling/model.py`` already exists.
    Raises ``BackendError`` on download, extraction, or patching failure.
    """
    if not math.isfinite(timeout) or timeout <= 0.0:
        raise ValidationError(f"timeout must be a positive finite float, got {timeout!r}")

    target = Path(dest_dir) if dest_dir is not None else default_os2d_source_dir()
    if (target / _OS2D_SOURCE_MARKER).is_file():
        _patch_os2d_source(target)
        return target

    import httpx

    target.parent.mkdir(parents=True, exist_ok=True)
    staging = target.parent / f".{target.name}.{uuid4().hex}.tmp"
    try:
        logger.info("Downloading OS2D source (commit %s) from %s", OS2D_COMMIT, OS2D_ARCHIVE_URL)
        with httpx.Client(timeout=timeout, follow_redirects=True) as client:
            resp = client.get(OS2D_ARCHIVE_URL)
            resp.raise_for_status()
            archive_bytes = resp.content

        _safe_extract_github_tarball(archive_bytes, staging)
        if not (staging / _OS2D_SOURCE_MARKER).is_file():
            raise BackendError(
                f"Downloaded OS2D archive did not contain {_OS2D_SOURCE_MARKER}"
            )
        patched = _patch_os2d_source(staging)
        if patched:
            logger.info("Applied %d OS2D compatibility patch(es)", len(patched))

        if target.exists():
            shutil.rmtree(target)
        os.replace(staging, target)
        return target
    except BackendError:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    except (httpx.HTTPError, OSError) as exc:
        shutil.rmtree(staging, ignore_errors=True)
        raise BackendError(
            f"Failed to download OS2D source from {OS2D_ARCHIVE_URL}: {exc}. "
            f"Manually clone {OS2D_REPO_URL} at commit {OS2D_COMMIT} into {target}"
        ) from exc


def _looks_like_html(prefix: bytes) -> bool:
    head = prefix.lstrip().lower()
    return head.startswith(b"<!doctype html") or head.startswith(b"<html")


def _extract_gdrive_confirm_request(html_text: str) -> tuple[str, dict[str, str]] | None:
    """Parse Google Drive's virus-scan warning HTML form if returned for large files."""
    form_match = re.search(
        r'<form[^>]+id=["\']download-form["\'][^>]+action=["\']([^"\']+)["\']',
        html_text,
        flags=re.IGNORECASE,
    )
    if form_match is None:
        return None
    action_url = form_match.group(1).replace("&amp;", "&")
    params: dict[str, str] = {}
    for inp in re.finditer(
        r'<input[^>]+type=["\']hidden["\'][^>]*>', html_text, flags=re.IGNORECASE
    ):
        tag = inp.group(0)
        name_m = re.search(r'name=["\']([^"\']+)["\']', tag)
        val_m = re.search(r'value=["\']([^"\']*)["\']', tag)
        if name_m and val_m:
            params[name_m.group(1)] = val_m.group(1)
    return action_url, params


def _stream_download_to_file(
    client: Any,
    url: str,
    dest_tmp: Path,
    *,
    params: dict[str, str] | None = None,
) -> tuple[str, int, str]:
    """Stream response body to dest_tmp and return (sha256_hex, size_bytes, content_type)."""
    hasher = hashlib.sha256()
    total = 0
    prefix = b""
    with client.stream("GET", url, params=params) as resp:
        resp.raise_for_status()
        content_type = resp.headers.get("content-type", "")
        with dest_tmp.open("wb") as fh:
            for chunk in resp.iter_bytes(chunk_size=_OS2D_STREAM_CHUNK_BYTES):
                if not chunk:
                    continue
                if len(prefix) < 128:
                    prefix += chunk[: 128 - len(prefix)]
                fh.write(chunk)
                hasher.update(chunk)
                total += len(chunk)

    if total == 0:
        raise BackendError(f"Empty response from {url}")
    if "text/html" in content_type.lower() or _looks_like_html(prefix):
        html_text = dest_tmp.read_text(encoding="utf-8", errors="replace")
        confirm = _extract_gdrive_confirm_request(html_text)
        if confirm is not None and params is None:
            action_url, form_params = confirm
            return _stream_download_to_file(client, action_url, dest_tmp, params=form_params)
        raise BackendError(
            f"Received HTML page instead of binary checkpoint from {url} "
            f"(content-type={content_type!r})"
        )
    return hasher.hexdigest(), total, content_type


def ensure_os2d_weights(
    dest_dir: Path | None = None,
    *,
    filename: str = OS2D_WEIGHTS_FILENAME,
    timeout: float = _OS2D_DEFAULT_WEIGHTS_TIMEOUT,
) -> Path:
    """Ensure official OS2D pretrained weights exist locally under storage/models/os2d/.

    Skips downloading when the target file already exists and is non-empty.
    Raises ``BackendError`` with manual download path and filename on failure.
    """
    if not math.isfinite(timeout) or timeout <= 0.0:
        raise ValidationError(f"timeout must be a positive finite float, got {timeout!r}")
    if not filename or "/" in filename or "\\" in filename or filename in (".", ".."):
        raise ValidationError(f"Invalid weights filename: {filename!r}")

    target_dir = (
        Path(dest_dir)
        if dest_dir is not None
        else (get_settings().storage_dir / "models" / "os2d")
    )
    dest_path = target_dir / filename
    if dest_path.is_file() and dest_path.stat().st_size > 0:
        with dest_path.open("rb") as fh:
            head = fh.read(64)
        if not _looks_like_html(head):
            return dest_path

    import httpx

    target_dir.mkdir(parents=True, exist_ok=True)
    tmp_path = target_dir / f".{filename}.{uuid4().hex}.tmp"
    errors: list[str] = []
    try:
        with httpx.Client(timeout=timeout, follow_redirects=True) as client:
            for url in OS2D_WEIGHTS_URLS:
                try:
                    logger.info("Downloading OS2D weights %s from %s", filename, url)
                    digest, size_bytes, _ = _stream_download_to_file(client, url, tmp_path)
                    if (
                        filename == OS2D_WEIGHTS_FILENAME
                        and digest != OS2D_WEIGHTS_SHA256
                    ):
                        raise BackendError(
                            f"SHA-256 mismatch for {filename}: got {digest}, "
                            f"expected {OS2D_WEIGHTS_SHA256} (size={size_bytes})"
                        )
                    os.replace(tmp_path, dest_path)
                    logger.info("Saved OS2D weights to %s (%d bytes)", dest_path, size_bytes)
                    return dest_path
                except (BackendError, httpx.HTTPError, OSError) as exc:
                    errors.append(f"{url}: {exc}")
                    tmp_path.unlink(missing_ok=True)
    finally:
        tmp_path.unlink(missing_ok=True)

    joined = "; ".join(errors)
    raise BackendError(
        f"Failed to download OS2D weights ({filename}): {joined}. "
        f"Manually download '{filename}' from {OS2D_WEIGHTS_GDRIVE_VIEW_URL} "
        f"and place it at: {dest_path}"
    )


def _scale_xyxy_to_orig_bbox(
    bx1: float,
    by1: float,
    bx2: float,
    by2: float,
    det_w: int,
    det_h: int,
    orig_w: int,
    orig_h: int,
) -> BBox:
    """Convert floating xyxy coordinates in (det_w, det_h) back to clamped pixel BBox."""
    sx = orig_w / float(det_w)
    sy = orig_h / float(det_h)
    x1 = max(0, min(orig_w - 1, int(math.floor(bx1 * sx))))
    y1 = max(0, min(orig_h - 1, int(math.floor(by1 * sy))))
    x2 = max(x1 + 1, min(orig_w, int(math.ceil(bx2 * sx))))
    y2 = max(y1 + 1, min(orig_h, int(math.ceil(by2 * sy))))
    return BBox(x1=x1, y1=y1, x2=x2, y2=y2)


class _TorchOs2dDetector:
    """CPU OS2D v2-train detector with lazy model load and exemplar class-head caching."""

    def __init__(
        self,
        source_dir: Path | None = None,
        weights_path: Path | None = None,
        *,
        input_size: int = _OS2D_DEFAULT_INPUT_SIZE,
        max_cached_exemplars: int = _OS2D_CACHE_MAX_EXEMPLARS,
    ) -> None:
        if input_size < _OS2D_MIN_QUERY_SIDE:
            raise ValidationError(f"input_size must be >= {_OS2D_MIN_QUERY_SIDE}")
        if max_cached_exemplars < 1:
            raise ValidationError("max_cached_exemplars must be >= 1")

        _require_os2d_modules()
        self._source_dir = (
            Path(source_dir) if source_dir is not None else default_os2d_source_dir()
        )
        self._weights_path = (
            Path(weights_path) if weights_path is not None else default_os2d_weights_path()
        )
        self._validate_artifacts_present()

        self._input_size = int(input_size)
        self._max_cached_exemplars = int(max_cached_exemplars)
        self._net: Any = None
        self._box_coder: Any = None
        self._cfg: Any = None
        self._transform: Any = None
        self._resize_helper: Any = None
        self._feature_map_size_cls: Any = None
        self._class_head_cache: OrderedDict[tuple[str, int], Any] = OrderedDict()

    def _validate_artifacts_present(self) -> None:
        if not (self._source_dir / _OS2D_SOURCE_MARKER).is_file():
            raise BackendError(
                f"OS2D source code not found at {self._source_dir}. "
                "Call evoskill.vision.ensure_os2d_source() or clone "
                f"{OS2D_REPO_URL} (commit {OS2D_COMMIT}) into {self._source_dir}"
            )
        if not (self._weights_path.is_file() and self._weights_path.stat().st_size > 0):
            raise BackendError(
                f"OS2D weights file not found at {self._weights_path}. "
                "Call evoskill.vision.ensure_os2d_weights() or manually download "
                f"'{self._weights_path.name}' from {OS2D_WEIGHTS_GDRIVE_VIEW_URL} "
                f"and place it at: {self._weights_path}"
            )

    def _ensure_model(self) -> None:
        if self._net is not None:
            return
        torch, torchvision, _ = _require_os2d_modules()
        self._validate_artifacts_present()
        _patch_os2d_source(self._source_dir)

        source_root = str(self._source_dir.resolve())
        if source_root not in sys.path:
            sys.path.insert(0, source_root)

        try:
            from os2d.config import cfg as os2d_default_cfg
            from os2d.modeling.box_coder import Os2dBoxCoder
            from os2d.modeling.model import Os2dModel
            from os2d.structures.feature_map import FeatureMapSize
            from os2d.utils import get_image_size_after_resize_preserving_aspect_ratio

            torch.manual_seed(0)
            cfg_local = os2d_default_cfg.clone()
            cfg_local.is_cuda = False
            img_norm = {
                "mean": cfg_local.model.normalization_mean,
                "std": cfg_local.model.normalization_std,
            }
            net = Os2dModel(
                logger=logging.getLogger("OS2D"),
                is_cuda=False,
                backbone_arch=cfg_local.model.backbone_arch,
                merge_branch_parameters=cfg_local.model.merge_branch_parameters,
                use_group_norm=cfg_local.model.use_group_norm,
                use_inverse_geom_model=cfg_local.model.use_inverse_geom_model,
                simplify_affine=cfg_local.model.use_simplified_affine_model,
                img_normalization=img_norm,
            )
            box_coder = Os2dBoxCoder(
                positive_iou_threshold=cfg_local.train.objective.positive_iou_threshold,
                negative_iou_threshold=cfg_local.train.objective.negative_iou_threshold,
                remap_classification_targets_iou_pos=(
                    cfg_local.train.objective.remap_classification_targets_iou_pos
                ),
                remap_classification_targets_iou_neg=(
                    cfg_local.train.objective.remap_classification_targets_iou_neg
                ),
                output_box_grid_generator=net.os2d_head_creator.box_grid_generator_image_level,
                function_get_feature_map_size=net.get_feature_map_size,
                do_nms_across_classes=cfg_local.eval.nms_across_classes,
            )
            checkpoint = torch.load(
                str(self._weights_path),
                map_location="cpu",
                weights_only=False,
            )
            if not isinstance(checkpoint, dict) or "net" not in checkpoint:
                raise BackendError(
                    f"Invalid OS2D checkpoint at {self._weights_path}: missing 'net' state dict"
                )
            net.load_state_dict(checkpoint["net"], strict=True)
            net.eval()

            self._net = net
            self._box_coder = box_coder
            self._cfg = cfg_local
            self._transform = torchvision.transforms.Compose(
                [
                    torchvision.transforms.ToTensor(),
                    torchvision.transforms.Normalize(img_norm["mean"], img_norm["std"]),
                ]
            )
            self._resize_helper = get_image_size_after_resize_preserving_aspect_ratio
            self._feature_map_size_cls = FeatureMapSize
        except BackendError:
            raise
        except Exception as exc:
            raise BackendError(
                f"Failed to initialize OS2D model from {self._weights_path}: {exc}"
            ) from exc

    def _get_or_build_class_head(self, exemplar: Path) -> Any:
        torch, _, _ = _require_os2d_modules()
        stat = exemplar.stat()
        cache_key = (str(exemplar.resolve()), stat.st_mtime_ns)
        cached = self._class_head_cache.get(cache_key)
        if cached is not None:
            self._class_head_cache.move_to_end(cache_key)
            return cached

        cls_img = _load_rgb_image(exemplar)
        ch, cw = self._resize_helper(
            h=cls_img.height,
            w=cls_img.width,
            target_size=self._cfg.model.class_image_size,
        )
        ch = max(_OS2D_MIN_EXEMPLAR_SIDE, int(ch))
        cw = max(_OS2D_MIN_EXEMPLAR_SIDE, int(cw))
        cls_resized = cls_img.resize((cw, ch), Image.Resampling.BILINEAR)
        cls_tensor = self._transform(cls_resized)

        with torch.no_grad():
            class_feature_maps = self._net.net_label_features([cls_tensor])
            class_head = self._net.os2d_head_creator.create_os2d_head(class_feature_maps)

        self._class_head_cache[cache_key] = class_head
        if len(self._class_head_cache) > self._max_cached_exemplars:
            self._class_head_cache.popitem(last=False)
        return class_head

    def __call__(
        self,
        query: Path,
        exemplar: Path,
    ) -> tuple[np.ndarray, np.ndarray, tuple[int, int]]:
        torch, _, _ = _require_os2d_modules()
        self._ensure_model()

        query_img = _load_rgb_image(query)
        qh, qw = self._resize_helper(
            h=query_img.height,
            w=query_img.width,
            target_size=self._input_size,
        )
        qh = max(_OS2D_MIN_QUERY_SIDE, int(qh))
        qw = max(_OS2D_MIN_QUERY_SIDE, int(qw))
        query_resized = query_img.resize((qw, qh), Image.Resampling.BILINEAR)
        input_tensor = self._transform(query_resized).unsqueeze(0)

        try:
            class_head = self._get_or_build_class_head(exemplar)
            with torch.no_grad():
                feature_maps = self._net.net_feature_maps(input_tensor)
                loc_batch, cls_batch, _, _, corners_batch = self._net(
                    feature_maps=feature_maps,
                    class_head=class_head,
                )
                try:
                    boxes = self._box_coder.decode_pyramid(
                        [loc_batch[0]],
                        [cls_batch[0]],
                        [self._feature_map_size_cls(img=input_tensor)],
                        [0],
                        nms_iou_threshold=self._cfg.eval.nms_iou_threshold,
                        nms_score_threshold=float("-inf"),
                        transform_corners_pyramid=[corners_batch[0]],
                    )
                except IndexError:
                    return (
                        np.zeros((0, 4), dtype=np.float32),
                        np.zeros((0,), dtype=np.float32),
                        (qw, qh),
                    )
        except BackendError:
            raise
        except Exception as exc:
            raise BackendError(f"OS2D inference failed for {query}: {exc}") from exc

        if len(boxes) == 0:
            return (
                np.zeros((0, 4), dtype=np.float32),
                np.zeros((0,), dtype=np.float32),
                (qw, qh),
            )

        boxes_xyxy = boxes.bbox_xyxy.detach().cpu().numpy().astype(np.float32, copy=False)
        scores = boxes.get_field("scores").detach().cpu().numpy().astype(np.float32, copy=False)
        return boxes_xyxy, scores, (qw, qh)


class Os2dBackend:
    """One-Stage One-Shot Object Detection (OS2D) visual localization backend.

    Locates a single defect/component ``exemplar`` crop inside ``query`` (ignoring
    ``references``). OS2D's recognition head outputs L2-normalized feature-map cosine
    correlations in ``[-1, 1]`` (non-negative ``[0, 1]`` for post-ReLU ResNet-C4
    features, trained with margins ``neg=0.5`` and ``pos=0.6``). Raw scores are mapped
    deterministically to ``[0, 1]`` via ``clip(raw_score, 0.0, 1.0)`` without any
    test-data calibration, consistent with ``TemplateMatchBackend``.
    """

    def __init__(
        self,
        detector: Os2dDetector | None = None,
        *,
        source_dir: Path | None = None,
        weights_path: Path | None = None,
        input_size: int = _OS2D_DEFAULT_INPUT_SIZE,
    ) -> None:
        self._detector: Os2dDetector = (
            detector
            if detector is not None
            else _TorchOs2dDetector(
                source_dir=source_dir,
                weights_path=weights_path,
                input_size=input_size,
            )
        )

    def _detect(
        self,
        query: Path,
        exemplar: Path,
    ) -> tuple[np.ndarray, np.ndarray, tuple[int, int]]:
        raw_boxes, raw_scores, det_size = self._detector(query, exemplar)
        if not isinstance(det_size, tuple) or len(det_size) != 2:
            raise BackendError(
                f"OS2D detector must return (boxes, scores, (det_w, det_h)), got {det_size!r}"
            )
        det_w, det_h = int(det_size[0]), int(det_size[1])
        if det_w <= 0 or det_h <= 0:
            raise BackendError(f"Invalid OS2D detection image size: {(det_w, det_h)}")

        boxes = np.asarray(raw_boxes, dtype=np.float64)
        scores = np.asarray(raw_scores, dtype=np.float64)
        if boxes.ndim != 2 or boxes.shape[1] != 4:
            raise BackendError(f"Invalid OS2D boxes shape {boxes.shape}, expected (N, 4)")
        if scores.ndim != 1 or scores.shape[0] != boxes.shape[0]:
            raise BackendError(
                f"OS2D scores shape {scores.shape} does not match box count {boxes.shape[0]}"
            )
        if not (np.all(np.isfinite(boxes)) and np.all(np.isfinite(scores))):
            raise BackendError(f"Non-finite detections returned by OS2D for {query}")
        return boxes, scores, (det_w, det_h)

    def locate(
        self,
        query: Path,
        exemplar: Path,
        threshold: float,
        references: Sequence[Path] = (),
    ) -> tuple[BBox | None, float]:
        del references  # OS2D matches the defect/component exemplar crop directly.
        if not math.isfinite(threshold):
            raise ValidationError(f"threshold must be finite, got {threshold!r}")

        query_path = Path(query)
        exemplar_path = Path(exemplar)
        orig_w, orig_h = _image_dimensions(query_path)
        _image_dimensions(exemplar_path)

        boxes, raw_scores, (det_w, det_h) = self._detect(query_path, exemplar_path)
        if boxes.shape[0] == 0:
            return None, 0.0

        best_idx = int(np.argmax(raw_scores))
        raw_best = float(raw_scores[best_idx])
        score = float(max(0.0, min(1.0, raw_best)))
        if score < threshold:
            return None, score

        bx1, by1, bx2, by2 = (float(v) for v in boxes[best_idx])
        if bx2 <= bx1 or by2 <= by1:
            return None, score

        bbox = _scale_xyxy_to_orig_bbox(bx1, by1, bx2, by2, det_w, det_h, orig_w, orig_h)
        return bbox, score


BACKENDS: dict[str, Callable[[], VisionBackend]] = {
    "template": TemplateMatchBackend,
    "patchcore": PatchCoreBackend,
    "os2d": Os2dBackend,
}


@cache
def get_backend(name: str) -> VisionBackend:
    """Return a cached VisionBackend instance by name (instantiated once per name)."""
    factory = BACKENDS.get(name)
    if factory is None:
        raise ValidationError(f"Unknown vision backend: {name!r}")
    return factory()


def resolve_backend(settings: Settings, process_type: str | None = None) -> VisionBackend:
    """Single resolution point mapping a process_type to its configured VisionBackend."""
    name = (
        settings.vision_backend_by_process.get(process_type, settings.vision_backend)
        if process_type is not None
        else settings.vision_backend
    )
    return get_backend(name)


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
