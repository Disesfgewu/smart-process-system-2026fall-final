"""PatchCore-style few-shot visual anomaly detection backend (lazy torch import)."""

from __future__ import annotations

import math
from collections import OrderedDict
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from src.core.errors import BackendError, NotFoundError, ValidationError
from src.schemas.common import BBox
from src.services.vision.base import _image_dimensions, _load_rgb_image

_PATCHCORE_INPUT_SIZE = 224
_PATCHCORE_MIN_SIDE = 16
_PATCHCORE_IMAGENET_MEAN: tuple[float, float, float] = (0.485, 0.456, 0.406)
_PATCHCORE_IMAGENET_STD: tuple[float, float, float] = (0.229, 0.224, 0.225)
_PATCHCORE_SIGMA_FLOOR = 1e-6
_PATCHCORE_Z_DIVISOR = 6.0
_PATCHCORE_BBOX_RATIO = 0.5
_PATCHCORE_CACHE_MAX_BANKS = 8
_PATCHCORE_INSTALL_CMD = "uv sync --extra patchcore"

PatchExtractor = Callable[[Path], tuple[np.ndarray, tuple[int, int]]]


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
