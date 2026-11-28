"""Vision backend protocol, template-matching & PatchCore backends, and image helpers."""

from __future__ import annotations

import io
import logging
import math
from collections import OrderedDict
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any, Protocol

import cv2
import numpy as np
from PIL import Image, UnidentifiedImageError

from evoskill.config import Settings, write_atomic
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


BACKENDS: dict[str, Callable[[], VisionBackend]] = {
    "template": TemplateMatchBackend,
    "patchcore": PatchCoreBackend,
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
