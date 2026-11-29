"""DINOv2-based few-shot methods: patch k-NN and defect/good contrastive scoring."""

from __future__ import annotations

import time
from typing import Any

import numpy as np

from src.schemas.common import BBox
from src.schemas.dataset import SampleRecord
from src.services.evaluation.benchmarks.vision_datasets import DatasetSlice
from src.services.evaluation.benchmarks.vision_methods import (
    TOP_PATCH_FRACTION,
    _FewShotVisionMethod,
)
from src.services.vision.dinov2 import DinoV2Encoder


class _SharedDinoV2Extractor:
    """Per-sample cache of DINOv2-base patch features (the encoder lives in services/vision)."""

    def __init__(self, device: str = "cpu") -> None:
        self._encoder = DinoV2Encoder(device=device)
        self._cache: dict[str, tuple[np.ndarray, tuple[int, int], float]] = {}

    @property
    def grid_size(self) -> int:
        return self._encoder.grid_size

    def extract(
        self, ds: DatasetSlice, item: SampleRecord
    ) -> tuple[np.ndarray, tuple[int, int], float]:
        cached = self._cache.get(item.sample_id)
        if cached is not None:
            return cached
        t0 = time.perf_counter()
        patches, orig_size = self._encoder.patch_features(ds.image_path(item))
        dt = time.perf_counter() - t0
        self._cache[item.sample_id] = (patches, orig_size, dt)
        return patches, orig_size, dt


def _select_bbox_patches(
    patches: np.ndarray,
    orig_size: tuple[int, int],
    bbox: BBox,
    grid_size: int,
) -> np.ndarray:
    """Select DINOv2 patch tokens overlapping bbox on the full-image patch grid."""
    width, height = orig_size
    bx1, by1 = bbox.x1 / float(width), bbox.y1 / float(height)
    bx2, by2 = bbox.x2 / float(width), bbox.y2 / float(height)

    indices: list[int] = []
    for row in range(grid_size):
        py1, py2 = row / float(grid_size), (row + 1) / float(grid_size)
        if py2 <= by1 or py1 >= by2:
            continue
        for col in range(grid_size):
            px1, px2 = col / float(grid_size), (col + 1) / float(grid_size)
            if px2 <= bx1 or px1 >= bx2:
                continue
            indices.append(row * grid_size + col)

    if not indices:
        cx = min(grid_size - 1, max(0, int(0.5 * (bx1 + bx2) * grid_size)))
        cy = min(grid_size - 1, max(0, int(0.5 * (by1 + by2) * grid_size)))
        indices.append(cy * grid_size + cx)

    return patches[indices]


class DinoV2PatchKNNMethod(_FewShotVisionMethod):
    """Method 3: DINOv2-base patch feature nearest-neighbor (top-1% cosine distance)."""

    name = "dinov2_patch_knn"
    description = "DINOv2-base patch tokens (224x224 full resize, L2 cosine 1-NN, top-1% mean)"

    def __init__(self, extractor: _SharedDinoV2Extractor) -> None:
        self._extractor = extractor

    def _prepare_slice(self, ds: DatasetSlice) -> tuple[Any, float, str]:
        ref_feats = {
            item.sample_id: self._extractor.extract(ds, item)[0] for item in ds.good_ref_pool
        }
        test_feats: list[np.ndarray] = []
        extract_times: list[float] = []
        for item in ds.test_items:
            patches, _, dt = self._extractor.extract(ds, item)
            test_feats.append(patches)
            extract_times.append(dt)
        top_m = max(1, int(round(TOP_PATCH_FRACTION * test_feats[0].shape[0])))
        return (ref_feats, test_feats, top_m), float(np.mean(extract_times)), f"top_m={top_m}"

    def _score_seed(
        self,
        context: Any,
        chosen_refs: list[SampleRecord],
        exemplar: SampleRecord | None,
    ) -> tuple[np.ndarray, float]:
        del exemplar
        ref_feats, test_feats, top_m = context
        bank_t = np.ascontiguousarray(
            np.concatenate([ref_feats[r.sample_id] for r in chosen_refs], axis=0).T
        )
        scores = np.empty(len(test_feats), dtype=np.float64)
        t0 = time.perf_counter()
        for idx, q in enumerate(test_feats):
            patch_dists = 1.0 - (q @ bank_t).max(axis=1)
            scores[idx] = float(np.partition(patch_dists, -top_m)[-top_m:].mean())
        return scores, time.perf_counter() - t0


class ContrastiveDefectGoodMethod(_FewShotVisionMethod):
    """Method 4: Defect exemplar + good reference patch contrastive score."""

    name = "contrastive_dinov2"
    description = (
        "Contrastive DINOv2 patch score: sim(query, defect_bbox) - sim(query, nearest_good)"
    )
    requires_exemplars = True

    def __init__(self, extractor: _SharedDinoV2Extractor) -> None:
        self._extractor = extractor

    def _prepare_slice(self, ds: DatasetSlice) -> tuple[Any, float, str]:
        ref_feats = {
            item.sample_id: self._extractor.extract(ds, item)[0] for item in ds.good_ref_pool
        }
        ex_feats: dict[str, np.ndarray] = {}
        for item in ds.defect_exemplar_pool:
            item_bbox = ds.bbox(item)
            if item_bbox is None:
                raise RuntimeError(f"Defect exemplar {item.sample_id} is missing bbox")
            patches, orig_size, _ = self._extractor.extract(ds, item)
            ex_feats[item.sample_id] = _select_bbox_patches(
                patches, orig_size, item_bbox, self._extractor.grid_size
            )
        test_feats: list[np.ndarray] = []
        extract_times: list[float] = []
        for item in ds.test_items:
            patches, _, dt = self._extractor.extract(ds, item)
            test_feats.append(patches)
            extract_times.append(dt)
        top_m = max(1, int(round(TOP_PATCH_FRACTION * test_feats[0].shape[0])))
        return (
            (ref_feats, ex_feats, test_feats, top_m),
            float(np.mean(extract_times)),
            f"top_m={top_m}",
        )

    def _score_seed(
        self,
        context: Any,
        chosen_refs: list[SampleRecord],
        exemplar: SampleRecord | None,
    ) -> tuple[np.ndarray, float]:
        assert exemplar is not None
        ref_feats, ex_feats, test_feats, top_m = context
        good_bank_t = np.ascontiguousarray(
            np.concatenate([ref_feats[r.sample_id] for r in chosen_refs], axis=0).T
        )
        defect_bank_t = np.ascontiguousarray(ex_feats[exemplar.sample_id].T)
        scores = np.empty(len(test_feats), dtype=np.float64)
        t0 = time.perf_counter()
        for idx, q in enumerate(test_feats):
            contrast = (q @ defect_bank_t).max(axis=1) - (q @ good_bank_t).max(axis=1)
            scores[idx] = float(np.partition(contrast, -top_m)[-top_m:].mean())
        return scores, time.perf_counter() - t0
