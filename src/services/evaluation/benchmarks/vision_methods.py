"""Few-shot visual anomaly detection method implementations for VisionBenchmark."""

from __future__ import annotations

import random
import tempfile
import time
from abc import ABC, abstractmethod
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

import numpy as np
from PIL import Image

from src.schemas.common import BBox
from src.schemas.dataset import SampleRecord
from src.services.evaluation.benchmarks.base import compute_auroc
from src.services.evaluation.benchmarks.vision_datasets import DatasetSlice
from src.services.vision.base import crop
from src.services.vision.template import TemplateMatchBackend

NEURAL_INPUT_SIZE = 224
IMAGENET_MEAN = (0.485, 0.456, 0.406)
IMAGENET_STD = (0.229, 0.224, 0.225)
DINOV2_MODEL_ID = "facebook/dinov2-base"
TOP_PATCH_FRACTION = 0.01

ALL_METHODS: tuple[str, ...] = (
    "template_match",
    "patchcore_wrn50",
    "dinov2_patch_knn",
    "contrastive_dinov2",
)


@dataclass(frozen=True)
class BenchmarkRow:
    slice: str
    method: str
    k: int
    auroc_mean: float | None
    auroc_std: float | None
    n_good: int
    n_anomalous: int
    sec_per_image: float | None
    status: str = "ok"
    note: str = ""
    seed_aurocs: tuple[float, ...] = ()


class VisionMethod(Protocol):
    """Strategy interface for benchmarked visual anomaly detection methods."""

    name: str
    description: str

    def evaluate_slice(
        self,
        ds: DatasetSlice,
        ks: Sequence[int],
        seeds: Sequence[int],
    ) -> list[BenchmarkRow]: ...


class TemplateMatchMethod:
    """Method 1: TemplateMatchBackend using 1 cropped defect exemplar."""

    name = "template_match"
    description = "src.services.vision.TemplateMatchBackend (OpenCV multi-scale TM_CCOEFF_NORMED)"

    def __init__(self, device: str = "cpu") -> None:
        del device
        self._backend = TemplateMatchBackend()

    def evaluate_slice(
        self,
        ds: DatasetSlice,
        ks: Sequence[int],
        seeds: Sequence[int],
    ) -> list[BenchmarkRow]:
        del ks
        n_good = len(ds.test_good)
        n_anom = len(ds.test_anomalous)
        if not ds.defect_exemplar_pool:
            return [
                BenchmarkRow(
                    slice=ds.name,
                    method=self.name,
                    k=0,
                    auroc_mean=None,
                    auroc_std=None,
                    n_good=n_good,
                    n_anomalous=n_anom,
                    sec_per_image=None,
                    status="unavailable",
                    note="No masked defect exemplars available",
                )
            ]

        labels = ds.test_labels
        test_items = ds.test_items
        seed_aurocs: list[float] = []
        total_elapsed = 0.0
        total_images = 0

        with tempfile.TemporaryDirectory(prefix="wo010_tmpl_") as tmpdir:
            tmp_root = Path(tmpdir)
            for seed in seeds:
                rng = random.Random(seed)
                exemplar = rng.choice(ds.defect_exemplar_pool)
                exemplar_bbox = ds.bbox(exemplar)
                if exemplar_bbox is None:
                    raise RuntimeError(f"Defect exemplar {exemplar.sample_id} is missing bbox")
                crop_path = tmp_root / f"{ds.name}_s{seed}_{exemplar.sample_id}.png"
                crop(ds.image_path(exemplar), exemplar_bbox, crop_path)

                scores = np.empty(len(test_items), dtype=np.float64)
                t0 = time.perf_counter()
                for idx, item in enumerate(test_items):
                    _, score = self._backend.locate(ds.image_path(item), crop_path, threshold=0.0)
                    scores[idx] = score
                total_elapsed += time.perf_counter() - t0
                total_images += len(test_items)
                seed_aurocs.append(compute_auroc(labels, scores))

        arr = np.asarray(seed_aurocs, dtype=np.float64)
        return [
            BenchmarkRow(
                slice=ds.name,
                method=self.name,
                k=0,
                auroc_mean=float(arr.mean()),
                auroc_std=float(arr.std(ddof=0)),
                n_good=n_good,
                n_anomalous=n_anom,
                sec_per_image=float(total_elapsed / total_images),
                status="ok",
                note="Uses 1 cropped defect exemplar only; good reference k in {1,4,8,16} N/A",
                seed_aurocs=tuple(float(v) for v in seed_aurocs),
            )
        ]


def _load_rgb_resized_tensor(
    path: Path,
    size: int,
    resample: Image.Resampling,
) -> Any:
    import torch

    with Image.open(path) as img:
        rgb = img.convert("RGB").resize((size, size), resample)
        arr = np.asarray(rgb, dtype=np.float32) / 255.0
    mean = np.asarray(IMAGENET_MEAN, dtype=np.float32)
    std = np.asarray(IMAGENET_STD, dtype=np.float32)
    arr = (arr - mean) / std
    return torch.from_numpy(arr.transpose(2, 0, 1)).unsqueeze(0)


class _FewShotVisionMethod(ABC):
    """Template method base for k-shot reference-bank vision scoring methods."""

    name: str
    description: str
    requires_exemplars: bool = False

    @abstractmethod
    def _prepare_slice(self, ds: DatasetSlice) -> tuple[Any, float, str]:
        """Extract cached slice features and return (context, mean_extract_sec, extra_note)."""

    @abstractmethod
    def _score_seed(
        self,
        context: Any,
        chosen_refs: list[SampleRecord],
        exemplar: SampleRecord | None,
    ) -> tuple[np.ndarray, float]:
        """Score all test items for one (k, seed) trial and return (scores, elapsed_sec)."""

    def evaluate_slice(
        self,
        ds: DatasetSlice,
        ks: Sequence[int],
        seeds: Sequence[int],
    ) -> list[BenchmarkRow]:
        n_good = len(ds.test_good)
        n_anom = len(ds.test_anomalous)
        labels = ds.test_labels
        n_test = len(ds.test_items)

        if self.requires_exemplars and not ds.defect_exemplar_pool:
            return [
                BenchmarkRow(
                    slice=ds.name,
                    method=self.name,
                    k=k,
                    auroc_mean=None,
                    auroc_std=None,
                    n_good=n_good,
                    n_anomalous=n_anom,
                    sec_per_image=None,
                    status="unavailable",
                    note="No masked defect exemplars available",
                )
                for k in ks
            ]

        context, mean_extract_sec, extra_note = self._prepare_slice(ds)
        rows: list[BenchmarkRow] = []
        for k in ks:
            if k > len(ds.good_ref_pool):
                rows.append(
                    BenchmarkRow(
                        slice=ds.name,
                        method=self.name,
                        k=k,
                        auroc_mean=None,
                        auroc_std=None,
                        n_good=n_good,
                        n_anomalous=n_anom,
                        sec_per_image=None,
                        status="unavailable",
                        note=f"Insufficient good reference pool ({len(ds.good_ref_pool)} < k={k})",
                    )
                )
                continue

            seed_aurocs: list[float] = []
            score_elapsed = 0.0
            total_scored = 0
            for seed in seeds:
                rng = random.Random(seed)
                chosen_refs = rng.sample(list(ds.good_ref_pool), k)
                exemplar = (
                    rng.choice(ds.defect_exemplar_pool) if self.requires_exemplars else None
                )
                scores, dt = self._score_seed(context, chosen_refs, exemplar)
                score_elapsed += dt
                total_scored += n_test
                seed_aurocs.append(compute_auroc(labels, scores))

            arr = np.asarray(seed_aurocs, dtype=np.float64)
            mean_score_sec = score_elapsed / total_scored
            suffix = f", {extra_note}" if extra_note else ""
            rows.append(
                BenchmarkRow(
                    slice=ds.name,
                    method=self.name,
                    k=k,
                    auroc_mean=float(arr.mean()),
                    auroc_std=float(arr.std(ddof=0)),
                    n_good=n_good,
                    n_anomalous=n_anom,
                    sec_per_image=float(mean_extract_sec + mean_score_sec),
                    status="ok",
                    note=(
                        f"extract={mean_extract_sec * 1000:.1f}ms, "
                        f"nn={mean_score_sec * 1000:.1f}ms{suffix}"
                    ),
                    seed_aurocs=tuple(float(v) for v in seed_aurocs),
                )
            )
        return rows


class PatchCoreWRN50Method(_FewShotVisionMethod):
    """Method 2: PatchCore-style wide_resnet50_2 layer2+layer3 patch nearest-neighbor."""

    name = "patchcore_wrn50"
    description = (
        "PatchCore-style wide_resnet50_2 (layer2+layer3 AvgPool3x3, Euclidean 1-NN, max patch)"
    )

    def __init__(self, device: str = "cpu") -> None:
        self._device_name = device
        self._model: Any = None
        self._feat_cache: dict[str, tuple[np.ndarray, float]] = {}

    def _ensure_model(self) -> None:
        if self._model is not None:
            return
        import torch
        from torchvision.models import Wide_ResNet50_2_Weights, wide_resnet50_2

        torch.manual_seed(0)
        self._device = torch.device(self._device_name)
        model = wide_resnet50_2(weights=Wide_ResNet50_2_Weights.IMAGENET1K_V1)
        model.eval().to(self._device)
        self._model = model
        self._avgpool = torch.nn.AvgPool2d(kernel_size=3, stride=1, padding=1)
        dummy = torch.zeros((1, 3, NEURAL_INPUT_SIZE, NEURAL_INPUT_SIZE), device=self._device)
        with torch.no_grad():
            _ = self._forward_patches(dummy)

    def _forward_patches(self, x: Any) -> Any:
        import torch
        import torch.nn.functional as F

        m = self._model
        h = m.layer1(m.maxpool(m.relu(m.bn1(m.conv1(x)))))
        raw_f2 = m.layer2(h)
        f2 = self._avgpool(raw_f2)
        f3 = self._avgpool(m.layer3(raw_f2))
        f3 = F.interpolate(f3, size=f2.shape[-2:], mode="bilinear", align_corners=False)
        cat = torch.cat([f2, f3], dim=1)
        return cat.squeeze(0).permute(1, 2, 0).reshape(-1, cat.shape[1])

    def _extract_item(self, ds: DatasetSlice, item: SampleRecord) -> tuple[np.ndarray, float]:
        cached = self._feat_cache.get(item.sample_id)
        if cached is not None:
            return cached
        import torch

        t0 = time.perf_counter()
        x = _load_rgb_resized_tensor(
            ds.image_path(item), NEURAL_INPUT_SIZE, Image.Resampling.BILINEAR
        ).to(self._device)
        with torch.no_grad():
            patches = self._forward_patches(x).cpu().numpy().astype(np.float16)
        dt = time.perf_counter() - t0
        self._feat_cache[item.sample_id] = (patches, dt)
        return patches, dt

    def _prepare_slice(self, ds: DatasetSlice) -> tuple[Any, float, str]:
        import torch

        self._ensure_model()
        ref_feats = {
            item.sample_id: torch.from_numpy(self._extract_item(ds, item)[0].astype(np.float32))
            for item in ds.good_ref_pool
        }
        test_feats: list[Any] = []
        extract_times: list[float] = []
        for item in ds.test_items:
            arr, dt = self._extract_item(ds, item)
            test_feats.append(torch.from_numpy(arr.astype(np.float32)))
            extract_times.append(dt)
        return (ref_feats, test_feats), float(np.mean(extract_times)), ""

    def _score_seed(
        self,
        context: Any,
        chosen_refs: list[SampleRecord],
        exemplar: SampleRecord | None,
    ) -> tuple[np.ndarray, float]:
        del exemplar
        import torch

        ref_feats, test_feats = context
        bank = torch.cat([ref_feats[r.sample_id] for r in chosen_refs], dim=0)
        bank_t = bank.T.contiguous()
        bank_sq = (bank * bank).sum(dim=1)

        scores = np.empty(len(test_feats), dtype=np.float64)
        t0 = time.perf_counter()
        for idx, q in enumerate(test_feats):
            q_sq = (q * q).sum(dim=1, keepdim=True)
            dists_sq = (q_sq + bank_sq.unsqueeze(0) - 2.0 * (q @ bank_t)).clamp_min_(0.0)
            scores[idx] = float(dists_sq.min(dim=1).values.sqrt().max().item())
        return scores, time.perf_counter() - t0


class _SharedDinoV2Extractor:
    """Shared DINOv2-base patch feature extractor (224x224 full-image resize)."""

    def __init__(self, device: str = "cpu") -> None:
        self._device_name = device
        self._model: Any = None
        self._grid_size: int = NEURAL_INPUT_SIZE // 14
        self._cache: dict[str, tuple[np.ndarray, tuple[int, int], float]] = {}

    def _ensure_model(self) -> None:
        if self._model is not None:
            return
        import torch
        from transformers import AutoModel

        torch.manual_seed(0)
        self._device = torch.device(self._device_name)
        try:
            model = AutoModel.from_pretrained(DINOV2_MODEL_ID, local_files_only=True)
        except OSError:
            model = AutoModel.from_pretrained(DINOV2_MODEL_ID)
        model.eval().to(self._device)
        self._model = model
        dummy = torch.zeros((1, 3, NEURAL_INPUT_SIZE, NEURAL_INPUT_SIZE), device=self._device)
        with torch.no_grad():
            _ = self._model(pixel_values=dummy)

    @property
    def grid_size(self) -> int:
        return self._grid_size

    def extract(
        self, ds: DatasetSlice, item: SampleRecord
    ) -> tuple[np.ndarray, tuple[int, int], float]:
        cached = self._cache.get(item.sample_id)
        if cached is not None:
            return cached
        import torch
        import torch.nn.functional as F

        self._ensure_model()
        t0 = time.perf_counter()
        with Image.open(ds.image_path(item)) as img:
            orig_size = img.size
            rgb = img.convert("RGB").resize(
                (NEURAL_INPUT_SIZE, NEURAL_INPUT_SIZE), Image.Resampling.BICUBIC
            )
            arr = np.asarray(rgb, dtype=np.float32) / 255.0
        mean = np.asarray(IMAGENET_MEAN, dtype=np.float32)
        std = np.asarray(IMAGENET_STD, dtype=np.float32)
        arr = (arr - mean) / std
        tensor = torch.from_numpy(arr.transpose(2, 0, 1)).unsqueeze(0).to(self._device)

        with torch.no_grad():
            hidden = self._model(pixel_values=tensor).last_hidden_state
            patches = F.normalize(hidden[0, 1:, :], p=2, dim=-1).cpu().numpy().astype(np.float32)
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


def build_methods(method_names: Sequence[str], device: str) -> list[VisionMethod]:
    """Factory instantiating requested methods with shared DINOv2 extractor where applicable."""
    shared_dino = _SharedDinoV2Extractor(device=device)
    registry: dict[str, Callable[[], VisionMethod]] = {
        "template_match": lambda: TemplateMatchMethod(device=device),
        "patchcore_wrn50": lambda: PatchCoreWRN50Method(device=device),
        "dinov2_patch_knn": lambda: DinoV2PatchKNNMethod(shared_dino),
        "contrastive_dinov2": lambda: ContrastiveDefectGoodMethod(shared_dino),
    }
    methods: list[VisionMethod] = []
    for name in method_names:
        factory = registry.get(name)
        if factory is None:
            raise ValueError(f"Unknown method: {name!r}. Valid choices: {', '.join(ALL_METHODS)}")
        methods.append(factory())
    return methods
