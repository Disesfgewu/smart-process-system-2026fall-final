"""Benchmark few-shot visual anomaly detection backends on public datasets (WO-010).

Evaluates four visual anomaly scoring methods across five public dataset slices
(TL-Caxton and MVTec LOCO AD) with deterministic multi-seed reference sampling
and strict reference/test isolation.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import logging
import math
import random
import shutil
import sys
import tempfile
import time
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict, dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Protocol

import numpy as np
import pyarrow.parquet as pq
from PIL import Image, UnidentifiedImageError

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from evoskill.config import write_atomic  # noqa: E402
from evoskill.domain import BBox  # noqa: E402
from evoskill.seed import (  # noqa: E402
    DEFAULT_HTTP_TIMEOUT,
    MVTEC_LOCO_MAX_LONG_SIDE,
    TL_CAXTON_EXPECTED_SIZE,
    TL_CAXTON_GOOD_FLOW_MAX,
    TL_CAXTON_GOOD_FLOW_MIN,
    TL_CAXTON_MIN_BRIGHTNESS,
    TL_CAXTON_TEACHING_BBOX,
    _compute_mask_bbox,
    _download_file,
    _fetch_json,
    _http_client,
    _list_image_files,
    _safe_cache_dest,
    _save_png_atomic,
    _scaled_dimensions,
)
from evoskill.vision import TemplateMatchBackend, crop  # noqa: E402

logger = logging.getLogger("vision_backends")

# --- Experiment constants ----------------------------------------------------

DEFAULT_SEEDS: tuple[int, ...] = (42, 43, 44, 45, 46)
DEFAULT_KS: tuple[int, ...] = (1, 4, 8, 16)
SPLIT_SEED = 2026
DEFAULT_OUTPUT_PATH = Path("experiments/results/vision_backends.json")
DEFAULT_DATASETS_DIR = Path("storage/datasets")

MVTEC_TREE_API_BASE = "https://huggingface.co/api/datasets/Rafa612/mvtec_loco/tree/main"
MVTEC_RESOLVE_BASE = "https://huggingface.co/datasets/Rafa612/mvtec_loco/resolve/main"
MVTEC_LOCO_FULL_SUBDIR = "mvtec-loco-full"
MVTEC_TRAIN_REF_POOL_SIZE = 60
MVTEC_EXEMPLAR_POOL_SIZE = 15
TL_CAXTON_REF_POOL_SIZE = 100
TL_CAXTON_TEST_GOOD_SIZE = 100
TL_CAXTON_TEST_ANOM_SIZE = 100
TL_CAXTON_EXEMPLAR_POOL_SIZE = 20
TL_CAXTON_OBVIOUS_FLOW_MIN = 150.0

MAX_TOTAL_DOWNLOAD_BYTES = 1_800_000_000  # Strict safety cap below the 2 GB budget
IMAGE_EXTENSIONS = frozenset({".png", ".jpg", ".jpeg", ".bmp", ".webp"})
NEURAL_INPUT_SIZE = 224
IMAGENET_MEAN = (0.485, 0.456, 0.406)
IMAGENET_STD = (0.229, 0.224, 0.225)
DINOV2_MODEL_ID = "facebook/dinov2-base"
TOP_PATCH_FRACTION = 0.01  # AnomalyDINO top-1% patch aggregation


# --- Single data model -------------------------------------------------------


@dataclass(frozen=True)
class SampleItem:
    sample_id: str
    image_path: Path
    is_anomalous: bool
    bbox: BBox | None = None
    flow_rate: float | None = None


@dataclass(frozen=True)
class DatasetSlice:
    name: str
    description: str
    good_ref_pool: tuple[SampleItem, ...]
    defect_exemplar_pool: tuple[SampleItem, ...]
    test_good: tuple[SampleItem, ...]
    test_anomalous: tuple[SampleItem, ...]
    notes: str = ""

    @property
    def test_items(self) -> tuple[SampleItem, ...]:
        return self.test_good + self.test_anomalous

    @property
    def test_labels(self) -> np.ndarray:
        return np.array(
            [0] * len(self.test_good) + [1] * len(self.test_anomalous),
            dtype=np.int64,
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


# --- Exact tie-aware AUROC & mandatory self-check ----------------------------


def compute_auroc(labels: np.ndarray, scores: np.ndarray) -> float:
    """Compute exact ROC AUC via mid-rank Mann-Whitney U statistic."""
    y = np.asarray(labels, dtype=np.int64)
    s = np.asarray(scores, dtype=np.float64)
    if y.ndim != 1 or s.ndim != 1 or y.shape[0] != s.shape[0]:
        raise ValueError("labels and scores must be 1D arrays of equal length")
    if y.shape[0] == 0:
        raise ValueError("labels and scores must be non-empty")
    if not np.all(np.isfinite(s)):
        raise ValueError("scores must contain only finite values")

    pos_mask = y == 1
    neg_mask = y == 0
    n_pos = int(pos_mask.sum())
    n_neg = int(neg_mask.sum())
    if n_pos == 0 or n_neg == 0 or (n_pos + n_neg) != y.shape[0]:
        raise ValueError("labels must be binary (0/1) with at least one positive and one negative")

    order = np.argsort(s, kind="mergesort")
    sorted_s = s[order]
    ranks = np.empty_like(sorted_s, dtype=np.float64)
    n = sorted_s.shape[0]
    i = 0
    while i < n:
        j = i + 1
        while j < n and sorted_s[j] == sorted_s[i]:
            j += 1
        ranks[i:j] = 0.5 * ((i + 1) + j)
        i = j

    inv_ranks = np.empty_like(ranks)
    inv_ranks[order] = ranks
    rank_sum_pos = float(inv_ranks[pos_mask].sum())
    u_stat = rank_sum_pos - (n_pos * (n_pos + 1)) / 2.0
    return float(u_stat / (n_pos * n_neg))


def verify_auroc_self_check() -> None:
    """Abort immediately if AUROC calculation fails canonical edge-case checks."""
    labels = np.array([0, 0, 0, 1, 1, 1], dtype=np.int64)
    cases = [
        ("perfect_separation", np.array([0.1, 0.2, 0.3, 0.7, 0.8, 0.9]), 1.0),
        ("perfect_reversal", np.array([0.9, 0.8, 0.7, 0.3, 0.2, 0.1]), 0.0),
        ("constant_scores", np.array([0.5, 0.5, 0.5, 0.5, 0.5, 0.5]), 0.5),
    ]
    for name, scores, expected in cases:
        got = compute_auroc(labels, scores)
        if not math.isclose(got, expected, rel_tol=0.0, abs_tol=1e-12):
            raise RuntimeError(
                f"AUROC self-check failed for {name}: expected {expected}, got {got}"
            )

    tie_labels = np.array([0, 0, 1, 1], dtype=np.int64)
    tie_scores = np.array([0.1, 0.5, 0.5, 0.9], dtype=np.float64)
    got_tie = compute_auroc(tie_labels, tie_scores)
    if not math.isclose(got_tie, 0.875, rel_tol=0.0, abs_tol=1e-12):
        raise RuntimeError(f"AUROC self-check failed for ties: expected 0.875, got {got_tie}")


# --- Dataset preparation & caching ------------------------------------------


def _validate_disjoint_slice(ds: DatasetSlice) -> None:
    ref_ids = {x.sample_id for x in ds.good_ref_pool}
    ex_ids = {x.sample_id for x in ds.defect_exemplar_pool}
    tg_ids = {x.sample_id for x in ds.test_good}
    ta_ids = {x.sample_id for x in ds.test_anomalous}
    test_ids = tg_ids | ta_ids

    if not ref_ids.isdisjoint(test_ids):
        raise RuntimeError(f"Data leakage in {ds.name}: good_ref_pool overlaps test set")
    if not ex_ids.isdisjoint(test_ids):
        raise RuntimeError(f"Data leakage in {ds.name}: defect_exemplar_pool overlaps test set")
    if not tg_ids.isdisjoint(ta_ids):
        raise RuntimeError(f"Data leakage in {ds.name}: test_good overlaps test_anomalous")
    if len(ds.test_good) < 20 or len(ds.test_anomalous) < 20:
        logger.warning(
            "Slice %s has fewer than 20 samples per class: n_good=%d, n_anomalous=%d",
            ds.name,
            len(ds.test_good),
            len(ds.test_anomalous),
        )


def _clean_tl_caxton_pool(datasets_dir: Path) -> tuple[list[SampleItem], list[SampleItem]]:
    """Clean TL-Caxton parquets using evoskill.seed rules and materialize bench cache."""
    tl_dir = datasets_dir / "tl-caxton"
    parquet_files = sorted(tl_dir.glob("*.parquet"))
    if not parquet_files:
        raise FileNotFoundError(f"No parquet files found in {tl_dir}")

    seen_hashes: set[str] = set()
    # (digest, raw_bytes, ext, flow_rate)
    good_raw: list[tuple[str, bytes, str, float]] = []
    over_raw: list[tuple[str, bytes, str, float]] = []

    for parquet_path in parquet_files:
        table = pq.read_table(parquet_path)
        for img_entry, raw_flow in zip(
            table["image"].to_pylist(),
            table["flow_rate"].to_pylist(),
            strict=True,
        ):
            raw_bytes = img_entry.get("bytes") if isinstance(img_entry, dict) else img_entry
            if not isinstance(raw_bytes, (bytes, bytearray)) or not raw_bytes:
                continue
            payload = bytes(raw_bytes)
            try:
                with Image.open(io.BytesIO(payload)) as img:
                    img_format = (img.format or "").upper()
                    rgb = img.convert("RGB")
            except (OSError, UnidentifiedImageError, ValueError):
                continue

            if rgb.size != TL_CAXTON_EXPECTED_SIZE:
                continue
            if float(np.asarray(rgb, dtype=np.float32).mean()) < TL_CAXTON_MIN_BRIGHTNESS:
                continue

            digest = hashlib.sha256(payload).hexdigest()
            if digest in seen_hashes:
                continue
            seen_hashes.add(digest)

            if raw_flow is None:
                continue
            try:
                flow = float(raw_flow)
            except (TypeError, ValueError):
                continue
            if not math.isfinite(flow) or flow < TL_CAXTON_GOOD_FLOW_MIN:
                continue

            ext = "jpg" if img_format == "JPEG" else "png"
            if flow <= TL_CAXTON_GOOD_FLOW_MAX:
                good_raw.append((digest, payload, ext, flow))
            else:
                over_raw.append((digest, payload, ext, flow))

    good_raw.sort(key=lambda item: item[0])
    over_raw.sort(key=lambda item: item[0])

    bench_dir = tl_dir / "bench_cache"
    bench_dir.mkdir(parents=True, exist_ok=True)

    def _materialize(items: list[tuple[str, bytes, str, float]], is_anom: bool) -> list[SampleItem]:
        out: list[SampleItem] = []
        for digest, payload, ext, flow in items:
            path = bench_dir / f"{digest[:16]}.{ext}"
            if not (path.is_file() and path.stat().st_size > 0):
                write_atomic(path, payload)
            out.append(
                SampleItem(
                    sample_id=f"tl-{digest[:16]}",
                    image_path=path,
                    is_anomalous=is_anom,
                    bbox=TL_CAXTON_TEACHING_BBOX if is_anom else None,
                    flow_rate=flow,
                )
            )
        return out

    return _materialize(good_raw, is_anom=False), _materialize(over_raw, is_anom=True)


def load_tl_caxton_slices(datasets_dir: Path) -> dict[str, DatasetSlice]:
    """Build TL-Caxton slices (a) all over-extrusion (flow>110) and (b) obvious (flow>=150)."""
    good_all, over_all = _clean_tl_caxton_pool(datasets_dir)
    over_150 = [
        x for x in over_all if x.flow_rate is not None and x.flow_rate >= TL_CAXTON_OBVIOUS_FLOW_MIN
    ]

    rng_good = random.Random(SPLIT_SEED)
    good_shuffled = list(good_all)
    rng_good.shuffle(good_shuffled)
    good_ref_pool = tuple(good_shuffled[:TL_CAXTON_REF_POOL_SIZE])
    test_good = tuple(
        good_shuffled[TL_CAXTON_REF_POOL_SIZE : TL_CAXTON_REF_POOL_SIZE + TL_CAXTON_TEST_GOOD_SIZE]
    )

    def _split_defects(
        pool: list[SampleItem], seed_offset: int
    ) -> tuple[tuple[SampleItem, ...], tuple[SampleItem, ...]]:
        rng = random.Random(SPLIT_SEED + seed_offset)
        shuffled = list(pool)
        rng.shuffle(shuffled)
        exemplars = tuple(shuffled[:TL_CAXTON_EXEMPLAR_POOL_SIZE])
        test_anom = tuple(
            shuffled[
                TL_CAXTON_EXEMPLAR_POOL_SIZE : TL_CAXTON_EXEMPLAR_POOL_SIZE
                + TL_CAXTON_TEST_ANOM_SIZE
            ]
        )
        return exemplars, test_anom

    ex_all, test_all = _split_defects(over_all, seed_offset=1)
    ex_150, test_150 = _split_defects(over_150, seed_offset=2)

    slices = {
        "tl_caxton_over_all": DatasetSlice(
            name="tl_caxton_over_all",
            description="TL-Caxton good (90<=flow<=110) vs all over-extrusion (flow>110)",
            good_ref_pool=good_ref_pool,
            defect_exemplar_pool=ex_all,
            test_good=test_good,
            test_anomalous=test_all,
            notes=f"Cleaned pool: good={len(good_all)}, over(>110)={len(over_all)}",
        ),
        "tl_caxton_over_150": DatasetSlice(
            name="tl_caxton_over_150",
            description="TL-Caxton good (90<=flow<=110) vs obvious over-extrusion (flow>=150)",
            good_ref_pool=good_ref_pool,
            defect_exemplar_pool=ex_150,
            test_good=test_good,
            test_anomalous=test_150,
            notes=f"Cleaned pool: good={len(good_all)}, over(>=150)={len(over_150)}",
        ),
    }
    for ds in slices.values():
        _validate_disjoint_slice(ds)
    return slices


def _list_hf_tree_cached(
    category: str,
    subpath: str,
    cache_dir: Path,
    *,
    allow_download: bool,
    timeout: float,
) -> list[dict[str, Any]]:
    tree_cache_file = cache_dir / "_tree_cache" / f"{subpath.replace('/', '__')}.json"
    if tree_cache_file.is_file() and tree_cache_file.stat().st_size > 0:
        return json.loads(tree_cache_file.read_text(encoding="utf-8"))
    if not allow_download:
        raise FileNotFoundError(
            f"Missing cached tree listing {tree_cache_file}; re-run without --no-download"
        )
    with _http_client(timeout=timeout) as client:
        payload = _fetch_json(f"{MVTEC_TREE_API_BASE}/{category}/{subpath}", client)
    if not isinstance(payload, list):
        raise RuntimeError(f"Unexpected tree API response for {category}/{subpath}")
    entries = [
        {"path": str(e["path"]), "size": int(e.get("size", 0))}
        for e in payload
        if isinstance(e, dict)
        and e.get("type") == "file"
        and isinstance(e.get("path"), str)
        and Path(str(e["path"])).suffix.lower() in IMAGE_EXTENSIONS
    ]
    entries.sort(key=lambda e: e["path"])
    write_atomic(tree_cache_file, (json.dumps(entries, indent=2) + "\n").encode("utf-8"))
    return entries


def _deterministic_seed(base: int, key: str) -> int:
    digest = hashlib.sha256(key.encode("utf-8")).digest()
    return base + (int.from_bytes(digest[:4], "big") % 100_000)


def _evenly_spaced(entries: list[dict[str, Any]], count: int) -> list[dict[str, Any]]:
    if len(entries) <= count:
        return list(entries)
    indices = np.linspace(0, len(entries) - 1, count, dtype=int).tolist()
    return [entries[i] for i in indices]


def _download_with_retry(url: str, dest: Path, timeout: float, retries: int = 3) -> bool:
    if dest.is_file() and dest.stat().st_size > 0:
        return False
    last_exc: Exception | None = None
    for attempt in range(1, retries + 1):
        try:
            with _http_client(timeout=timeout) as client:
                return _download_file(url, dest, client)
        except Exception as exc:
            last_exc = exc
            if attempt < retries:
                time.sleep(1.5 * attempt)
    raise RuntimeError(
        f"Failed downloading {url} after {retries} attempts: {last_exc}"
    ) from last_exc


def _ensure_mvtec_loco_category(
    datasets_dir: Path,
    category: str,
    anomaly_types: Sequence[str],
    *,
    allow_download: bool,
    timeout: float,
    budget_tracker: dict[str, int],
) -> Path:
    """Download/cache required MVTec LOCO splits inside storage/datasets/mvtec-loco-full/<cat>."""
    cat_dir = datasets_dir / MVTEC_LOCO_FULL_SUBDIR / category
    cat_dir.mkdir(parents=True, exist_ok=True)
    legacy_splicing_dir = datasets_dir / "mvtec-loco"

    train_entries = _evenly_spaced(
        _list_hf_tree_cached(
            category, "train/good", cat_dir, allow_download=allow_download, timeout=timeout
        ),
        MVTEC_TRAIN_REF_POOL_SIZE,
    )
    test_good_entries = _list_hf_tree_cached(
        category, "test/good", cat_dir, allow_download=allow_download, timeout=timeout
    )

    anom_entries_by_type: dict[str, list[dict[str, Any]]] = {}
    exemplar_stems_by_type: dict[str, list[str]] = {}
    for anom_type in anomaly_types:
        entries = _list_hf_tree_cached(
            category, f"test/{anom_type}", cat_dir, allow_download=allow_download, timeout=timeout
        )
        anom_entries_by_type[anom_type] = entries
        # Deterministic selection of candidate exemplar stems so we only fetch their masks.
        rng = random.Random(_deterministic_seed(SPLIT_SEED, f"{category}:{anom_type}"))
        stems = [PurePosixPath(e["path"]).stem for e in entries]
        rng.shuffle(stems)
        exemplar_stems_by_type[anom_type] = stems[: MVTEC_EXEMPLAR_POOL_SIZE + 5]

    planned_files: list[tuple[str, Path, int]] = []

    def _enqueue(entry: dict[str, Any]) -> None:
        remote_path = entry["path"]
        rel = remote_path.removeprefix(f"{category}/")
        dest = _safe_cache_dest(cat_dir, rel)
        if dest.is_file() and dest.stat().st_size > 0:
            return
        # Reuse local splicing_connectors files without mutating storage/datasets/mvtec-loco
        if category == "splicing_connectors":
            legacy_src = legacy_splicing_dir / rel
            if legacy_src.is_file() and legacy_src.stat().st_size > 0:
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(legacy_src, dest)
                return
        planned_files.append((remote_path, dest, int(entry.get("size", 0))))

    for e in train_entries:
        _enqueue(e)
    for e in test_good_entries:
        _enqueue(e)
    for anom_type, entries in anom_entries_by_type.items():
        for e in entries:
            _enqueue(e)
        for stem in exemplar_stems_by_type[anom_type]:
            gt_subpath = f"ground_truth/{anom_type}/{stem}"
            gt_local_dir = _safe_cache_dest(cat_dir, gt_subpath)
            if _list_image_files(gt_local_dir):
                continue
            gt_entries = _list_hf_tree_cached(
                category, gt_subpath, cat_dir, allow_download=allow_download, timeout=timeout
            )
            for ge in gt_entries:
                _enqueue(ge)

    planned_bytes = sum(sz for _, _, sz in planned_files)
    if planned_files:
        if not allow_download:
            raise FileNotFoundError(
                f"{len(planned_files)} files missing for {category} under {cat_dir}; "
                "re-run without --no-download"
            )
        if budget_tracker["bytes"] + planned_bytes > MAX_TOTAL_DOWNLOAD_BYTES:
            raise RuntimeError(
                f"Planned download ({(budget_tracker['bytes'] + planned_bytes) / 1e6:.1f} MB) "
                f"exceeds safety cap ({MAX_TOTAL_DOWNLOAD_BYTES / 1e6:.1f} MB)"
            )
        logger.info(
            "Downloading %d files (%.1f MB) for MVTec LOCO %s into %s",
            len(planned_files),
            planned_bytes / (1024 * 1024),
            category,
            cat_dir,
        )
        with ThreadPoolExecutor(max_workers=6) as pool:
            futures = {
                pool.submit(
                    _download_with_retry, f"{MVTEC_RESOLVE_BASE}/{rpath}", dest, timeout
                ): rpath
                for rpath, dest, _ in planned_files
            }
            done_count = 0
            for fut in as_completed(futures):
                fut.result()
                done_count += 1
                if done_count % 50 == 0 or done_count == len(planned_files):
                    logger.info("  %s progress: %d/%d", category, done_count, len(planned_files))
        budget_tracker["bytes"] += planned_bytes

    return cat_dir


def _materialize_loco_resized(src_path: Path, resized_path: Path) -> tuple[int, int]:
    """Create cached 512px-long-side PNG matching evoskill/seed.py preprocessing."""
    if resized_path.is_file() and resized_path.stat().st_size > 0:
        with Image.open(resized_path) as img:
            return img.size
    with Image.open(src_path) as img:
        rgb = img.convert("RGB")
        new_w, new_h = _scaled_dimensions(rgb.width, rgb.height, MVTEC_LOCO_MAX_LONG_SIDE)
        if (new_w, new_h) != rgb.size:
            rgb = rgb.resize((new_w, new_h), Image.Resampling.LANCZOS)
        _save_png_atomic(rgb, resized_path)
        return new_w, new_h


def _load_mvtec_loco_slice(
    cat_dir: Path,
    *,
    slice_name: str,
    category: str,
    anomaly_type: str,
    description: str,
) -> DatasetSlice:
    """Build a leak-free MVTec LOCO DatasetSlice from cached files."""
    resized_root = cat_dir / "resized_512"
    seen_hashes: set[str] = set()

    def _scan_dir(
        rel_dir: str,
        *,
        is_anomalous: bool,
        gt_root: Path | None = None,
    ) -> list[SampleItem]:
        src_dir = cat_dir / rel_dir
        items: list[SampleItem] = []
        for img_path in _list_image_files(src_dir):
            raw = img_path.read_bytes()
            digest = hashlib.sha256(raw).hexdigest()
            if digest in seen_hashes:
                continue
            try:
                with Image.open(io.BytesIO(raw)) as img:
                    img.verify()
            except (OSError, UnidentifiedImageError, ValueError):
                continue
            seen_hashes.add(digest)
            resized_path = resized_root / rel_dir / f"{img_path.stem}.png"
            w, h = _materialize_loco_resized(img_path, resized_path)
            bbox: BBox | None = None
            if gt_root is not None:
                bbox = _compute_mask_bbox(gt_root / img_path.stem, w, h)
            items.append(
                SampleItem(
                    sample_id=f"{category}:{rel_dir}:{img_path.stem}",
                    image_path=resized_path,
                    is_anomalous=is_anomalous,
                    bbox=bbox,
                )
            )
        return items

    good_ref_pool = tuple(_scan_dir("train/good", is_anomalous=False))
    test_good = tuple(_scan_dir("test/good", is_anomalous=False))
    all_anom = _scan_dir(
        f"test/{anomaly_type}",
        is_anomalous=True,
        gt_root=cat_dir / "ground_truth" / anomaly_type,
    )

    # Select defect exemplar pool deterministically (only items with valid GT bbox)
    rng = random.Random(_deterministic_seed(SPLIT_SEED, f"{category}:{anomaly_type}"))
    anom_shuffled = list(all_anom)
    rng.shuffle(anom_shuffled)

    exemplar_pool: list[SampleItem] = []
    exemplar_ids: set[str] = set()
    for item in anom_shuffled:
        if item.bbox is not None and len(exemplar_pool) < MVTEC_EXEMPLAR_POOL_SIZE:
            exemplar_pool.append(item)
            exemplar_ids.add(item.sample_id)

    test_anomalous = tuple(item for item in all_anom if item.sample_id not in exemplar_ids)
    ds = DatasetSlice(
        name=slice_name,
        description=description,
        good_ref_pool=good_ref_pool,
        defect_exemplar_pool=tuple(exemplar_pool),
        test_good=test_good,
        test_anomalous=test_anomalous,
        notes=(
            f"category={category}, anomaly={anomaly_type}, "
            f"train_good_pool={len(good_ref_pool)}, exemplar_pool={len(exemplar_pool)}"
        ),
    )
    _validate_disjoint_slice(ds)
    return ds


def load_all_slices(
    datasets_dir: Path,
    selected_slices: Sequence[str],
    *,
    allow_download: bool,
    timeout: float,
) -> dict[str, DatasetSlice]:
    """Load and validate all requested benchmark slices."""
    wanted = set(selected_slices)
    loaded: dict[str, DatasetSlice] = {}

    if wanted & {"tl_caxton_over_all", "tl_caxton_over_150"}:
        tl_slices = load_tl_caxton_slices(datasets_dir)
        for name, ds in tl_slices.items():
            if name in wanted:
                loaded[name] = ds

    budget_tracker = {"bytes": 0}
    splicing_anoms: list[str] = []
    if "mvtec_loco_splicing_logical" in wanted:
        splicing_anoms.append("logical_anomalies")
    if "mvtec_loco_splicing_structural" in wanted:
        splicing_anoms.append("structural_anomalies")

    if splicing_anoms:
        splicing_dir = _ensure_mvtec_loco_category(
            datasets_dir,
            "splicing_connectors",
            splicing_anoms,
            allow_download=allow_download,
            timeout=timeout,
            budget_tracker=budget_tracker,
        )
        if "mvtec_loco_splicing_logical" in wanted:
            loaded["mvtec_loco_splicing_logical"] = _load_mvtec_loco_slice(
                splicing_dir,
                slice_name="mvtec_loco_splicing_logical",
                category="splicing_connectors",
                anomaly_type="logical_anomalies",
                description="MVTec LOCO splicing_connectors good vs logical_anomalies",
            )
        if "mvtec_loco_splicing_structural" in wanted:
            loaded["mvtec_loco_splicing_structural"] = _load_mvtec_loco_slice(
                splicing_dir,
                slice_name="mvtec_loco_splicing_structural",
                category="splicing_connectors",
                anomaly_type="structural_anomalies",
                description="MVTec LOCO splicing_connectors good vs structural_anomalies",
            )

    if "mvtec_loco_pushpins_structural" in wanted:
        pushpins_dir = _ensure_mvtec_loco_category(
            datasets_dir,
            "pushpins",
            ["structural_anomalies"],
            allow_download=allow_download,
            timeout=timeout,
            budget_tracker=budget_tracker,
        )
        loaded["mvtec_loco_pushpins_structural"] = _load_mvtec_loco_slice(
            pushpins_dir,
            slice_name="mvtec_loco_pushpins_structural",
            category="pushpins",
            anomaly_type="structural_anomalies",
            description="MVTec LOCO pushpins good vs structural_anomalies",
        )

    return loaded


# --- Shared neural feature extractors & method strategy interface ------------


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
    """Method 1: Existing evoskill.vision.TemplateMatchBackend (1 cropped defect exemplar)."""

    name = "template_match"
    description = "evoskill.vision.TemplateMatchBackend (OpenCV multi-scale TM_CCOEFF_NORMED)"

    def __init__(self, device: str = "cpu") -> None:
        del device  # OpenCV runs on CPU
        self._backend = TemplateMatchBackend()

    def evaluate_slice(
        self,
        ds: DatasetSlice,
        ks: Sequence[int],
        seeds: Sequence[int],
    ) -> list[BenchmarkRow]:
        del ks  # TemplateMatchBackend does not use good reference images (k=0)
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
                if exemplar.bbox is None:
                    raise RuntimeError(f"Defect exemplar {exemplar.sample_id} is missing bbox")
                crop_path = (
                    tmp_root / f"{ds.name}_s{seed}_{exemplar.sample_id.replace(':', '_')}.png"
                )
                crop(exemplar.image_path, exemplar.bbox, crop_path)

                scores = np.empty(len(test_items), dtype=np.float64)
                t0 = time.perf_counter()
                for idx, item in enumerate(test_items):
                    _, score = self._backend.locate(item.image_path, crop_path, threshold=0.0)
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


class PatchCoreWRN50Method:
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
        # Warmup pass so allocator / oneDNN setup does not pollute per-image timing
        dummy = torch.zeros((1, 3, NEURAL_INPUT_SIZE, NEURAL_INPUT_SIZE), device=self._device)
        with torch.no_grad():
            _ = self._forward_patches(dummy)

    def _forward_patches(self, x: Any) -> Any:
        import torch
        import torch.nn.functional as F

        m = self._model
        h = m.conv1(x)
        h = m.bn1(h)
        h = m.relu(h)
        h = m.maxpool(h)
        h = m.layer1(h)
        f2 = m.layer2(h)  # (1, 512, 28, 28)
        f3 = m.layer3(f2)  # (1, 1024, 14, 14)

        f2 = self._avgpool(f2)
        f3 = self._avgpool(f3)
        f3 = F.interpolate(f3, size=f2.shape[-2:], mode="bilinear", align_corners=False)
        cat = torch.cat([f2, f3], dim=1)  # (1, 1536, 28, 28)
        patches = cat.squeeze(0).permute(1, 2, 0).reshape(-1, cat.shape[1])  # (784, 1536)
        return patches

    def _extract_item(self, item: SampleItem) -> tuple[np.ndarray, float]:
        cached = self._feat_cache.get(item.sample_id)
        if cached is not None:
            return cached
        import torch

        t0 = time.perf_counter()
        x = _load_rgb_resized_tensor(item.image_path, NEURAL_INPUT_SIZE, Image.Resampling.BILINEAR)
        x = x.to(self._device)
        with torch.no_grad():
            patches = self._forward_patches(x).cpu().numpy().astype(np.float16)
        dt = time.perf_counter() - t0
        self._feat_cache[item.sample_id] = (patches, dt)
        return patches, dt

    def evaluate_slice(
        self,
        ds: DatasetSlice,
        ks: Sequence[int],
        seeds: Sequence[int],
    ) -> list[BenchmarkRow]:
        import torch

        self._ensure_model()
        n_good = len(ds.test_good)
        n_anom = len(ds.test_anomalous)
        labels = ds.test_labels
        test_items = ds.test_items

        # Extract features for all unique images needed in this slice
        ref_feats: dict[str, torch.Tensor] = {}
        for item in ds.good_ref_pool:
            arr, _ = self._extract_item(item)
            ref_feats[item.sample_id] = torch.from_numpy(arr.astype(np.float32))

        test_feats: list[torch.Tensor] = []
        extract_times: list[float] = []
        for item in test_items:
            arr, dt = self._extract_item(item)
            test_feats.append(torch.from_numpy(arr.astype(np.float32)))
            extract_times.append(dt)
        mean_extract_sec = float(np.mean(extract_times))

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
                bank = torch.cat(
                    [ref_feats[r.sample_id] for r in chosen_refs], dim=0
                )  # (k*784, 1536)
                bank_t = bank.T.contiguous()
                bank_sq = (bank * bank).sum(dim=1)  # (M,)

                scores = np.empty(len(test_items), dtype=np.float64)
                t0 = time.perf_counter()
                for idx, q in enumerate(test_feats):
                    q_sq = (q * q).sum(dim=1, keepdim=True)  # (784, 1)
                    dists_sq = (q_sq + bank_sq.unsqueeze(0) - 2.0 * (q @ bank_t)).clamp_min_(0.0)
                    min_dists = dists_sq.min(dim=1).values.sqrt()
                    scores[idx] = float(min_dists.max().item())
                score_elapsed += time.perf_counter() - t0
                total_scored += len(test_items)
                seed_aurocs.append(compute_auroc(labels, scores))

            arr = np.asarray(seed_aurocs, dtype=np.float64)
            mean_score_sec = score_elapsed / total_scored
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
                        f"nn={mean_score_sec * 1000:.1f}ms"
                    ),
                    seed_aurocs=tuple(float(v) for v in seed_aurocs),
                )
            )
        return rows


class _SharedDinoV2Extractor:
    """Shared DINOv2-base patch feature extractor (224x224 full-image resize, no center crop)."""

    def __init__(self, device: str = "cpu") -> None:
        self._device_name = device
        self._model: Any = None
        self._grid_size: int = NEURAL_INPUT_SIZE // 14  # 16x16 = 256 patches
        # sample_id -> (L2-normalized float32 patches (256, 768), image_size (w,h), extract_sec)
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
        # Warmup pass
        dummy = torch.zeros((1, 3, NEURAL_INPUT_SIZE, NEURAL_INPUT_SIZE), device=self._device)
        with torch.no_grad():
            _ = self._model(pixel_values=dummy)

    @property
    def grid_size(self) -> int:
        return self._grid_size

    def extract(self, item: SampleItem) -> tuple[np.ndarray, tuple[int, int], float]:
        cached = self._cache.get(item.sample_id)
        if cached is not None:
            return cached
        import torch
        import torch.nn.functional as F

        self._ensure_model()
        t0 = time.perf_counter()
        with Image.open(item.image_path) as img:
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
            patches = hidden[0, 1:, :]  # drop CLS token -> (256, 768)
            patches = F.normalize(patches, p=2, dim=-1).cpu().numpy().astype(np.float32)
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
        py1 = row / float(grid_size)
        py2 = (row + 1) / float(grid_size)
        if py2 <= by1 or py1 >= by2:
            continue
        for col in range(grid_size):
            px1 = col / float(grid_size)
            px2 = (col + 1) / float(grid_size)
            if px2 <= bx1 or px1 >= bx2:
                continue
            indices.append(row * grid_size + col)

    if not indices:
        cx = min(grid_size - 1, max(0, int(0.5 * (bx1 + bx2) * grid_size)))
        cy = min(grid_size - 1, max(0, int(0.5 * (by1 + by2) * grid_size)))
        indices.append(cy * grid_size + cx)

    return patches[indices]


class DinoV2PatchKNNMethod:
    """Method 3: DINOv2-base patch feature nearest-neighbor (AnomalyDINO top-1% cosine distance)."""

    name = "dinov2_patch_knn"
    description = "DINOv2-base patch tokens (224x224 full resize, L2 cosine 1-NN, top-1% mean)"

    def __init__(self, extractor: _SharedDinoV2Extractor) -> None:
        self._extractor = extractor

    def evaluate_slice(
        self,
        ds: DatasetSlice,
        ks: Sequence[int],
        seeds: Sequence[int],
    ) -> list[BenchmarkRow]:
        n_good = len(ds.test_good)
        n_anom = len(ds.test_anomalous)
        labels = ds.test_labels
        test_items = ds.test_items

        ref_feats: dict[str, np.ndarray] = {}
        for item in ds.good_ref_pool:
            patches, _, _ = self._extractor.extract(item)
            ref_feats[item.sample_id] = patches

        test_feats: list[np.ndarray] = []
        extract_times: list[float] = []
        for item in test_items:
            patches, _, dt = self._extractor.extract(item)
            test_feats.append(patches)
            extract_times.append(dt)
        mean_extract_sec = float(np.mean(extract_times))
        top_m = max(1, int(round(TOP_PATCH_FRACTION * test_feats[0].shape[0])))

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
                bank_t = np.ascontiguousarray(
                    np.concatenate([ref_feats[r.sample_id] for r in chosen_refs], axis=0).T
                )  # (768, k*256)

                scores = np.empty(len(test_items), dtype=np.float64)
                t0 = time.perf_counter()
                for idx, q in enumerate(test_feats):
                    max_sim = (q @ bank_t).max(axis=1)
                    patch_dists = 1.0 - max_sim
                    top_vals = np.partition(patch_dists, -top_m)[-top_m:]
                    scores[idx] = float(top_vals.mean())
                score_elapsed += time.perf_counter() - t0
                total_scored += len(test_items)
                seed_aurocs.append(compute_auroc(labels, scores))

            arr = np.asarray(seed_aurocs, dtype=np.float64)
            mean_score_sec = score_elapsed / total_scored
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
                        f"nn={mean_score_sec * 1000:.1f}ms, top_m={top_m}"
                    ),
                    seed_aurocs=tuple(float(v) for v in seed_aurocs),
                )
            )
        return rows


class ContrastiveDefectGoodMethod:
    """Method 4: Defect exemplar + good reference patch contrastive score.

    Per-patch score = max_e cos(q, e) - max_g cos(q, g), where e are DINOv2 patch
    tokens inside the 1 defect exemplar bbox and g are patch tokens of k good references.
    Image-level score = mean of top-1% patch contrastive scores.
    """

    name = "contrastive_dinov2"
    description = (
        "Contrastive DINOv2 patch score: sim(query, defect_bbox) - sim(query, nearest_good)"
    )

    def __init__(self, extractor: _SharedDinoV2Extractor) -> None:
        self._extractor = extractor

    def evaluate_slice(
        self,
        ds: DatasetSlice,
        ks: Sequence[int],
        seeds: Sequence[int],
    ) -> list[BenchmarkRow]:
        n_good = len(ds.test_good)
        n_anom = len(ds.test_anomalous)
        labels = ds.test_labels
        test_items = ds.test_items

        if not ds.defect_exemplar_pool:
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

        ref_feats: dict[str, np.ndarray] = {}
        for item in ds.good_ref_pool:
            patches, _, _ = self._extractor.extract(item)
            ref_feats[item.sample_id] = patches

        ex_feats: dict[str, np.ndarray] = {}
        for item in ds.defect_exemplar_pool:
            if item.bbox is None:
                raise RuntimeError(f"Defect exemplar {item.sample_id} is missing bbox")
            patches, orig_size, _ = self._extractor.extract(item)
            ex_feats[item.sample_id] = _select_bbox_patches(
                patches, orig_size, item.bbox, self._extractor.grid_size
            )

        test_feats: list[np.ndarray] = []
        extract_times: list[float] = []
        for item in test_items:
            patches, _, dt = self._extractor.extract(item)
            test_feats.append(patches)
            extract_times.append(dt)
        mean_extract_sec = float(np.mean(extract_times))
        top_m = max(1, int(round(TOP_PATCH_FRACTION * test_feats[0].shape[0])))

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
                exemplar = rng.choice(ds.defect_exemplar_pool)
                good_bank_t = np.ascontiguousarray(
                    np.concatenate([ref_feats[r.sample_id] for r in chosen_refs], axis=0).T
                )
                defect_bank_t = np.ascontiguousarray(ex_feats[exemplar.sample_id].T)

                scores = np.empty(len(test_items), dtype=np.float64)
                t0 = time.perf_counter()
                for idx, q in enumerate(test_feats):
                    sim_defect = (q @ defect_bank_t).max(axis=1)
                    sim_good = (q @ good_bank_t).max(axis=1)
                    contrast = sim_defect - sim_good
                    top_vals = np.partition(contrast, -top_m)[-top_m:]
                    scores[idx] = float(top_vals.mean())
                score_elapsed += time.perf_counter() - t0
                total_scored += len(test_items)
                seed_aurocs.append(compute_auroc(labels, scores))

            arr = np.asarray(seed_aurocs, dtype=np.float64)
            mean_score_sec = score_elapsed / total_scored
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
                        f"nn={mean_score_sec * 1000:.1f}ms, top_m={top_m}"
                    ),
                    seed_aurocs=tuple(float(v) for v in seed_aurocs),
                )
            )
        return rows


ALL_SLICES: tuple[str, ...] = (
    "tl_caxton_over_all",
    "tl_caxton_over_150",
    "mvtec_loco_splicing_logical",
    "mvtec_loco_splicing_structural",
    "mvtec_loco_pushpins_structural",
)

ALL_METHODS: tuple[str, ...] = (
    "template_match",
    "patchcore_wrn50",
    "dinov2_patch_knn",
    "contrastive_dinov2",
)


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


# --- Formatting & CLI --------------------------------------------------------


def _format_table(rows: Sequence[BenchmarkRow]) -> str:
    header = (
        f"{'Slice':<31} | {'Method':<18} | {'k':>2} | "
        f"{'AUROC mean±std':<15} | {'Good':>4} | {'Anom':>4} | {'Sec/img':>7} | {'Status/Note'}"
    )
    sep = "-" * len(header)
    lines = [header, sep]
    for r in rows:
        if r.auroc_mean is not None and r.auroc_std is not None:
            auroc_str = f"{r.auroc_mean:.4f} ± {r.auroc_std:.4f}"
        else:
            auroc_str = "N/A"
        sec_str = f"{r.sec_per_image:.4f}" if r.sec_per_image is not None else "N/A"
        status_note = r.status if not r.note else f"{r.status}: {r.note}"
        lines.append(
            f"{r.slice:<31} | {r.method:<18} | {r.k:>2} | "
            f"{auroc_str:<15} | {r.n_good:>4} | {r.n_anomalous:>4} | {sec_str:>7} | {status_note}"
        )
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Benchmark few-shot visual anomaly detection backends (OpenCV template matching, "
            "PatchCore-style wide_resnet50_2, DINOv2 patch k-NN, and defect+good contrastive "
            "DINOv2) on TL-Caxton and MVTec LOCO public datasets."
        )
    )
    parser.add_argument(
        "--slices",
        nargs="+",
        choices=ALL_SLICES,
        default=list(ALL_SLICES),
        help="Dataset slices to evaluate (default: all 5 slices).",
    )
    parser.add_argument(
        "--methods",
        nargs="+",
        choices=ALL_METHODS,
        default=list(ALL_METHODS),
        help="Visual anomaly detection methods to evaluate (default: all 4 methods).",
    )
    parser.add_argument(
        "--ks",
        nargs="+",
        type=int,
        default=list(DEFAULT_KS),
        help="Number of good reference images k (default: 1 4 8 16).",
    )
    parser.add_argument(
        "--seeds",
        nargs="+",
        type=int,
        default=list(DEFAULT_SEEDS),
        help="Random seeds for reference/exemplar sampling (default: 42 43 44 45 46).",
    )
    parser.add_argument(
        "--device",
        choices=("cpu", "mps"),
        default="cpu",
        help="Torch device for neural feature extraction (default: cpu).",
    )
    parser.add_argument(
        "--datasets-dir",
        type=Path,
        default=DEFAULT_DATASETS_DIR,
        help="Root directory for dataset caches (default: storage/datasets).",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT_PATH,
        help="Output JSON file path (default: experiments/results/vision_backends.json).",
    )
    parser.add_argument(
        "--http-timeout",
        type=float,
        default=DEFAULT_HTTP_TIMEOUT,
        help="HTTP timeout in seconds for dataset downloads (default: 60.0).",
    )
    parser.add_argument(
        "--download-only",
        action="store_true",
        help="Only download/cache required datasets and exit without running models.",
    )
    parser.add_argument(
        "--no-download",
        action="store_true",
        help="Disable network downloads and require all dataset caches to exist locally.",
    )
    parser.add_argument(
        "--self-check-only",
        action="store_true",
        help="Run the mandatory AUROC self-check and exit.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%H:%M:%S",
    )
    parser = build_parser()
    args = parser.parse_args(argv)

    # Mandatory AUROC correctness self-check on every run
    verify_auroc_self_check()
    logger.info("AUROC self-check passed (perfect=1.0, reversed=0.0, constant=0.5, ties=0.875).")
    if args.self_check_only:
        return 0

    if any(k <= 0 for k in args.ks):
        parser.error("--ks values must all be positive integers")
    if len(args.seeds) < 1:
        parser.error("--seeds must contain at least one seed")

    t_start = time.perf_counter()
    slices = load_all_slices(
        args.datasets_dir,
        args.slices,
        allow_download=not args.no_download,
        timeout=args.http_timeout,
    )
    if args.download_only:
        for name in args.slices:
            ds = slices[name]
            logger.info(
                "Cached slice %-31s | ref_pool=%d | ex_pool=%d | test_good=%d | test_anom=%d",
                ds.name,
                len(ds.good_ref_pool),
                len(ds.defect_exemplar_pool),
                len(ds.test_good),
                len(ds.test_anomalous),
            )
        return 0

    methods = build_methods(args.methods, device=args.device)
    all_rows: list[BenchmarkRow] = []

    for slice_name in args.slices:
        ds = slices[slice_name]
        logger.info(
            "Evaluating slice %s (test_good=%d, test_anomalous=%d, ref_pool=%d, ex_pool=%d)",
            ds.name,
            len(ds.test_good),
            len(ds.test_anomalous),
            len(ds.good_ref_pool),
            len(ds.defect_exemplar_pool),
        )
        for method in methods:
            t_m0 = time.perf_counter()
            rows = method.evaluate_slice(ds, args.ks, args.seeds)
            all_rows.extend(rows)
            logger.info(
                "  Finished %s on %s in %.2fs",
                method.name,
                ds.name,
                time.perf_counter() - t_m0,
            )

    total_wall = time.perf_counter() - t_start
    table_text = _format_table(all_rows)
    print("\n" + table_text + "\n")
    print(f"Total elapsed time: {total_wall:.2f}s (device={args.device}, seeds={args.seeds})")

    payload = {
        "metadata": {
            "device": args.device,
            "seeds": list(args.seeds),
            "ks": list(args.ks),
            "slices": list(args.slices),
            "methods": list(args.methods),
            "split_seed": SPLIT_SEED,
            "neural_input_size": NEURAL_INPUT_SIZE,
            "dinov2_model_id": DINOV2_MODEL_ID,
            "patchcore_backbone": "wide_resnet50_2 (IMAGENET1K_V1, layer2+layer3 AvgPool3x3)",
            "implementation_choice": (
                "Direct PyTorch/torchvision/transformers implementation (chosen over anomalib "
                "for minimal dependency footprint, exact deterministic control over k-shot "
                "memory banks, and clean CPU latency measurement)."
            ),
            "total_wall_sec": round(total_wall, 3),
            "slice_details": {
                name: {
                    "description": slices[name].description,
                    "good_ref_pool_size": len(slices[name].good_ref_pool),
                    "defect_exemplar_pool_size": len(slices[name].defect_exemplar_pool),
                    "n_good": len(slices[name].test_good),
                    "n_anomalous": len(slices[name].test_anomalous),
                    "notes": slices[name].notes,
                }
                for name in args.slices
            },
        },
        "results": [
            {
                **asdict(r),
                "seed_aurocs": list(r.seed_aurocs),
            }
            for r in all_rows
        ],
    }
    write_atomic(
        args.output, (json.dumps(payload, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    )
    logger.info("Wrote benchmark results to %s", args.output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
