"""Dataset loading, caching, and leak-free slice preparation for vision benchmarks."""

from __future__ import annotations

import hashlib
import io
import json
import logging
import math
import random
import shutil
import time
from collections.abc import Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

import numpy as np
import pyarrow.parquet as pq
from PIL import Image, UnidentifiedImageError

from src.core.config import write_atomic
from src.schemas.common import AnomalyKind, BBox, SampleLabel, SampleSplit
from src.schemas.dataset import SampleRecord
from src.services.datasets import MvtecLocoAdapter
from src.services.evaluation.benchmarks.base import MVTEC_LOCO_FULL_SUBDIR, loco_catalog
from src.services.seeding._io import (
    _compute_mask_bbox,
    _download_file,
    _fetch_json,
    _http_client,
    _list_image_files,
    _safe_cache_dest,
    _save_png_atomic,
    _scaled_dimensions,
)
from src.services.seeding.sources import (
    MVTEC_LOCO_MAX_LONG_SIDE,
    TL_CAXTON_EXPECTED_SIZE,
    TL_CAXTON_GOOD_FLOW_MAX,
    TL_CAXTON_GOOD_FLOW_MIN,
    TL_CAXTON_MIN_BRIGHTNESS,
    TL_CAXTON_TEACHING_BBOX,
    TlCaxtonSource,
)
from src.services.vision.base import IMAGE_SUFFIXES

logger = logging.getLogger(__name__)

SPLIT_SEED = 2026

MVTEC_TREE_API_BASE = "https://huggingface.co/api/datasets/Rafa612/mvtec_loco/tree/main"
MVTEC_RESOLVE_BASE = "https://huggingface.co/datasets/Rafa612/mvtec_loco/resolve/main"
MVTEC_TRAIN_REF_POOL_SIZE = 60
MVTEC_EXEMPLAR_POOL_SIZE = 15
TL_CAXTON_REF_POOL_SIZE = 100
TL_CAXTON_TEST_GOOD_SIZE = 100
TL_CAXTON_TEST_ANOM_SIZE = 100
TL_CAXTON_EXEMPLAR_POOL_SIZE = 20
TL_CAXTON_OBVIOUS_FLOW_MIN = 150.0
MAX_TOTAL_DOWNLOAD_BYTES = 1_800_000_000


TL_CAXTON_CATEGORY = "extrusion"
TL_CAXTON_BENCH_SUBDIR = "bench_cache"


@dataclass(frozen=True)
class DatasetSlice:
    """Benchmark slice of SampleRecords plus the scored file and GT box of each sample id."""

    name: str
    description: str
    good_ref_pool: tuple[SampleRecord, ...]
    defect_exemplar_pool: tuple[SampleRecord, ...]
    test_good: tuple[SampleRecord, ...]
    test_anomalous: tuple[SampleRecord, ...]
    image_paths: Mapping[str, Path] = field(default_factory=dict)
    bboxes: Mapping[str, BBox] = field(default_factory=dict)
    notes: str = ""

    @property
    def test_items(self) -> tuple[SampleRecord, ...]:
        return self.test_good + self.test_anomalous

    def image_path(self, record: SampleRecord) -> Path:
        return self.image_paths[record.sample_id]

    def bbox(self, record: SampleRecord) -> BBox | None:
        return self.bboxes.get(record.sample_id)

    @property
    def test_labels(self) -> np.ndarray:
        return np.array(
            [0] * len(self.test_good) + [1] * len(self.test_anomalous),
            dtype=np.int64,
        )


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


@dataclass(frozen=True)
class _TlPool:
    good: list[SampleRecord]
    over: list[SampleRecord]
    image_paths: dict[str, Path]
    flow_rates: dict[str, float]


def _clean_tl_caxton_pool(datasets_dir: Path) -> _TlPool:
    """Clean TL-Caxton parquets using seeding rules and materialize bench cache."""
    tl_dir = datasets_dir / "tl-caxton"
    parquet_files = sorted(tl_dir.glob("*.parquet"))
    if not parquet_files:
        raise FileNotFoundError(f"No parquet files found in {tl_dir}")

    seen_hashes: set[str] = set()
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

    bench_dir = tl_dir / TL_CAXTON_BENCH_SUBDIR
    bench_dir.mkdir(parents=True, exist_ok=True)
    image_paths: dict[str, Path] = {}
    flow_rates: dict[str, float] = {}

    def _materialize(
        items: list[tuple[str, bytes, str, float]], is_anom: bool
    ) -> list[SampleRecord]:
        out: list[SampleRecord] = []
        for digest, payload, ext, flow in items:
            path = bench_dir / f"{digest[:16]}.{ext}"
            if not (path.is_file() and path.stat().st_size > 0):
                write_atomic(path, payload)
            record = SampleRecord(
                sample_id=f"tl-{digest[:16]}",
                dataset=TlCaxtonSource.name,
                category=TL_CAXTON_CATEGORY,
                split=SampleSplit.HOLDOUT,
                label=SampleLabel.DEFECT if is_anom else SampleLabel.GOOD,
                anomaly_kind=AnomalyKind.STRUCTURAL if is_anom else AnomalyKind.NONE,
                relative_path=f"{TL_CAXTON_BENCH_SUBDIR}/{path.name}",
                sha256=digest,
            )
            image_paths[record.sample_id] = path
            flow_rates[record.sample_id] = flow
            out.append(record)
        return out

    good = _materialize(good_raw, is_anom=False)
    over = _materialize(over_raw, is_anom=True)
    return _TlPool(good=good, over=over, image_paths=image_paths, flow_rates=flow_rates)


def load_tl_caxton_slices(datasets_dir: Path) -> dict[str, DatasetSlice]:
    """Build TL-Caxton slices (a) all over-extrusion (flow>110) and (b) obvious (flow>=150)."""
    pool = _clean_tl_caxton_pool(datasets_dir)
    good_all, over_all = pool.good, pool.over
    over_150 = [x for x in over_all if pool.flow_rates[x.sample_id] >= TL_CAXTON_OBVIOUS_FLOW_MIN]
    bboxes = {x.sample_id: TL_CAXTON_TEACHING_BBOX for x in over_all}

    rng_good = random.Random(SPLIT_SEED)
    good_shuffled = list(good_all)
    rng_good.shuffle(good_shuffled)
    good_ref_pool = tuple(
        x.model_copy(update={"split": SampleSplit.TRAIN})
        for x in good_shuffled[:TL_CAXTON_REF_POOL_SIZE]
    )
    test_good = tuple(
        good_shuffled[TL_CAXTON_REF_POOL_SIZE : TL_CAXTON_REF_POOL_SIZE + TL_CAXTON_TEST_GOOD_SIZE]
    )

    def _split_defects(
        defects: list[SampleRecord], seed_offset: int
    ) -> tuple[tuple[SampleRecord, ...], tuple[SampleRecord, ...]]:
        rng = random.Random(SPLIT_SEED + seed_offset)
        shuffled = list(defects)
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
            image_paths=pool.image_paths,
            bboxes=bboxes,
            notes=f"Cleaned pool: good={len(good_all)}, over(>110)={len(over_all)}",
        ),
        "tl_caxton_over_150": DatasetSlice(
            name="tl_caxton_over_150",
            description="TL-Caxton good (90<=flow<=110) vs obvious over-extrusion (flow>=150)",
            good_ref_pool=good_ref_pool,
            defect_exemplar_pool=ex_150,
            test_good=test_good,
            test_anomalous=test_150,
            image_paths=pool.image_paths,
            bboxes=bboxes,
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
        and Path(str(e["path"])).suffix.lower() in IMAGE_SUFFIXES
    ]
    entries.sort(key=lambda e: e["path"])
    write_atomic(tree_cache_file, (json.dumps(entries, indent=2) + "\n").encode("utf-8"))
    return entries


def _slice_seed(base: int, key: str) -> int:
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
        rng = random.Random(_slice_seed(SPLIT_SEED, f"{category}:{anom_type}"))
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
        if category == "splicing_connectors":
            legacy_src = legacy_splicing_dir / rel
            if legacy_src.is_file() and legacy_src.stat().st_size > 0:
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(legacy_src, dest)
                return
        planned_files.append((remote_path, dest, int(entry.get("size", 0))))

    for e in (*train_entries, *test_good_entries):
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
    """Create cached 512px-long-side PNG matching seeding preprocessing."""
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
    """Build a leak-free MVTec LOCO DatasetSlice from the catalog over the cached files."""
    resized_root = cat_dir / "resized_512"
    catalog = loco_catalog(cat_dir.parent)
    records = catalog.filter(MvtecLocoAdapter.name, category=category)
    seen_hashes: set[str] = set()
    image_paths: dict[str, Path] = {}
    bboxes: dict[str, BBox] = {}

    def _scan_dir(
        rel_dir: str,
        *,
        gt_root: Path | None = None,
    ) -> list[SampleRecord]:
        items: list[SampleRecord] = []
        for rec in records:
            if PurePosixPath(rec.relative_path).parent != PurePosixPath(category, rel_dir):
                continue
            if rec.sha256 in seen_hashes:
                continue
            img_path = cat_dir.parent / rec.relative_path
            try:
                with Image.open(img_path) as img:
                    img.verify()
            except (OSError, UnidentifiedImageError, ValueError):
                continue
            seen_hashes.add(rec.sha256)
            resized_path = resized_root / rel_dir / f"{img_path.stem}.png"
            w, h = _materialize_loco_resized(img_path, resized_path)
            image_paths[rec.sample_id] = resized_path
            if gt_root is not None:
                bbox = _compute_mask_bbox(gt_root / img_path.stem, w, h)
                if bbox is not None:
                    bboxes[rec.sample_id] = bbox
            items.append(rec)
        return items

    good_ref_pool = tuple(_scan_dir("train/good"))
    test_good = tuple(_scan_dir("test/good"))
    all_anom = _scan_dir(f"test/{anomaly_type}", gt_root=cat_dir / "ground_truth" / anomaly_type)

    rng = random.Random(_slice_seed(SPLIT_SEED, f"{category}:{anomaly_type}"))
    anom_shuffled = list(all_anom)
    rng.shuffle(anom_shuffled)

    exemplar_pool: list[SampleRecord] = []
    exemplar_ids: set[str] = set()
    for item in anom_shuffled:
        if item.sample_id in bboxes and len(exemplar_pool) < MVTEC_EXEMPLAR_POOL_SIZE:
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
        image_paths=image_paths,
        bboxes=bboxes,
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
