"""Dataset loading, caching, and leak-free slice preparation for vision benchmarks."""

from __future__ import annotations

import hashlib
import io
import logging
import math
import random
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

import numpy as np
import pyarrow.parquet as pq
from PIL import Image, UnidentifiedImageError

from src.core.config import write_atomic
from src.schemas.common import AnomalyKind, BBox, SampleLabel, SampleSplit
from src.schemas.dataset import SampleRecord
from src.services.datasets import MvtecLocoAdapter
from src.services.datasets.download import (
    MVTEC_EXEMPLAR_POOL_SIZE,
    ensure_mvtec_loco_category,
    materialize_resized,
    slice_seed,
)
from src.services.evaluation.benchmarks.base import loco_catalog
from src.services.seeding._io import _compute_mask_bbox
from src.services.seeding.sources import (
    TL_CAXTON_EXPECTED_SIZE,
    TL_CAXTON_GOOD_FLOW_MAX,
    TL_CAXTON_GOOD_FLOW_MIN,
    TL_CAXTON_MIN_BRIGHTNESS,
    TL_CAXTON_TEACHING_BBOX,
    TlCaxtonSource,
)

logger = logging.getLogger(__name__)

SPLIT_SEED = 2026

TL_CAXTON_REF_POOL_SIZE = 100
TL_CAXTON_TEST_GOOD_SIZE = 100
TL_CAXTON_TEST_ANOM_SIZE = 100
TL_CAXTON_EXEMPLAR_POOL_SIZE = 20
TL_CAXTON_OBVIOUS_FLOW_MIN = 150.0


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


def _tl_caxton_image(img_entry: object) -> tuple[bytes, str] | None:
    """(payload, upper-case format) of a decodable, expected-size, bright-enough image."""
    raw_bytes = img_entry.get("bytes") if isinstance(img_entry, dict) else img_entry
    if not isinstance(raw_bytes, (bytes, bytearray)) or not raw_bytes:
        return None
    payload = bytes(raw_bytes)
    try:
        with Image.open(io.BytesIO(payload)) as img:
            img_format = (img.format or "").upper()
            rgb = img.convert("RGB")
    except (OSError, UnidentifiedImageError, ValueError):
        return None
    if rgb.size != TL_CAXTON_EXPECTED_SIZE:
        return None
    if float(np.asarray(rgb, dtype=np.float32).mean()) < TL_CAXTON_MIN_BRIGHTNESS:
        return None
    return payload, img_format


def _tl_caxton_flow(raw_flow: float | str | None) -> float | None:
    """The finite flow rate at or above the good minimum, else None."""
    if raw_flow is None:
        return None
    try:
        flow = float(raw_flow)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(flow) or flow < TL_CAXTON_GOOD_FLOW_MIN:
        return None
    return flow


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
            image = _tl_caxton_image(img_entry)
            if image is None:
                continue
            payload, img_format = image
            digest = hashlib.sha256(payload).hexdigest()
            if digest in seen_hashes:
                continue
            seen_hashes.add(digest)
            flow = _tl_caxton_flow(raw_flow)
            if flow is None:
                continue
            ext = "jpg" if img_format == "JPEG" else "png"
            target = good_raw if flow <= TL_CAXTON_GOOD_FLOW_MAX else over_raw
            target.append((digest, payload, ext, flow))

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
            w, h = materialize_resized(img_path, resized_path)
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

    rng = random.Random(slice_seed(SPLIT_SEED, f"{category}:{anomaly_type}"))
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
        splicing_dir = ensure_mvtec_loco_category(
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
        pushpins_dir = ensure_mvtec_loco_category(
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
