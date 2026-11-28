"""Public manufacturing dataset adapters (DatasetSource protocol and registry)."""

from __future__ import annotations

import hashlib
import io
import logging
import math
import random
from pathlib import Path, PurePosixPath
from typing import Any, Protocol

import httpx
import numpy as np
import pyarrow.parquet as pq
from PIL import Image, UnidentifiedImageError

from src.core.config import write_atomic
from src.core.errors import BackendError, NotFoundError, ValidationError
from src.schemas.common import BBox, SessionStatus, SliceRole
from src.schemas.inspection import SliceRecord
from src.services.seeding._io import (
    DEFAULT_HTTP_TIMEOUT,
    _compute_mask_bbox,
    _download_file,
    _fetch_json,
    _http_client,
    _list_image_files,
    _safe_cache_dest,
    _save_png_atomic,
    _scaled_dimensions,
)
from src.services.vision.base import IMAGE_SUFFIXES

logger = logging.getLogger(__name__)

DEFAULT_SEED = 42

TL_CAXTON_EXPECTED_SIZE: tuple[int, int] = (350, 350)
TL_CAXTON_MIN_BRIGHTNESS = 20.0
TL_CAXTON_GOOD_FLOW_MIN = 90.0
TL_CAXTON_GOOD_FLOW_MAX = 110.0
TL_CAXTON_TEACHING_BBOX = BBox(x1=110, y1=175, x2=240, y2=295)

MVTEC_LOCO_MAX_LONG_SIDE = 512

# (sha256, image bytes, file extension, flow rate %) of one cleaned TL-Caxton row.
_CaxtonItem = tuple[str, bytes, str, float]
# (sha256, source path, original size, teaching bbox from the ground-truth mask) of one defect.
_LocoDefectItem = tuple[str, Path, tuple[int, int], BBox | None]


class DatasetSource(Protocol):
    """Adapter interface for public manufacturing datasets."""

    name: str
    license: str
    url: str

    def fetch(self, cache_dir: Path) -> None:
        """Download raw dataset artifacts into cache_dir, skipping existing files."""
        ...

    def records(self, cache_dir: Path) -> list[SliceRecord]:
        """Clean, deduplicate, and deterministically sample dataset records."""
        ...


def allocate_slice_counts(
    available_good: int,
    available_defect: int,
    *,
    target_reference: int,
    target_holdout_good: int,
    target_teaching: int,
    target_holdout_defect: int,
) -> tuple[int, int, int, int]:
    """Compute (n_reference, n_holdout_good, n_teaching, n_holdout_defect).

    Exact 5.6 targets are used when enough cleaned samples are available; smaller
    offline fixtures scale proportionally while preserving at least 1 reference sample.
    """
    if available_good <= 0:
        raise ValidationError("At least one clean good sample is required")
    if available_defect <= 0:
        raise ValidationError("At least one clean defect sample is required")

    target_good_total = target_reference + target_holdout_good
    if available_good >= target_good_total:
        n_reference = target_reference
        n_holdout_good = target_holdout_good
    elif available_good == 1:
        n_reference = 1
        n_holdout_good = 0
    else:
        scaled_ref = round(available_good * target_reference / target_good_total)
        n_reference = max(1, min(available_good - 1, scaled_ref))
        n_holdout_good = available_good - n_reference

    n_teaching = min(target_teaching, available_defect)
    n_holdout_defect = min(target_holdout_defect, available_defect - n_teaching)
    return n_reference, n_holdout_good, n_teaching, n_holdout_defect


class TlCaxtonSource:
    """Adapter for cemag/tl-caxton (MIT, additive manufacturing extrusion dataset)."""

    name: str = "tl-caxton"
    license: str = "MIT"
    url: str = "https://huggingface.co/datasets/cemag/tl-caxton"

    PARQUET_FILES: tuple[str, ...] = (
        "train-00000-of-00001.parquet",
        "validation-00000-of-00001.parquet",
    )
    RESOLVE_BASE: str = "https://huggingface.co/datasets/cemag/tl-caxton/resolve/main/data"
    TARGET_REFERENCE: int = 8
    TARGET_HOLDOUT_GOOD: int = 6
    TARGET_TEACHING: int = 1
    TARGET_HOLDOUT_DEFECT: int = 6

    def __init__(
        self,
        *,
        seed: int = DEFAULT_SEED,
        min_brightness: float = TL_CAXTON_MIN_BRIGHTNESS,
        transport: httpx.BaseTransport | None = None,
        timeout: float = DEFAULT_HTTP_TIMEOUT,
    ) -> None:
        self._seed = seed
        self._min_brightness = min_brightness
        self._transport = transport
        self._timeout = timeout
        self.last_stats: dict[str, int] = {}

    def fetch(self, cache_dir: Path) -> None:
        cache_dir.mkdir(parents=True, exist_ok=True)
        present_standard = [
            fname
            for fname in self.PARQUET_FILES
            if (cache_dir / fname).is_file() and (cache_dir / fname).stat().st_size > 0
        ]
        if not present_standard and any(
            p.is_file() and p.stat().st_size > 0 for p in cache_dir.glob("*.parquet")
        ):
            return
        missing = [fname for fname in self.PARQUET_FILES if fname not in present_standard]
        if not missing:
            return
        with _http_client(self._transport, self._timeout) as client:
            for fname in missing:
                _download_file(f"{self.RESOLVE_BASE}/{fname}", cache_dir / fname, client)

    @staticmethod
    def _read_parquet_columns(parquet_path: Path) -> tuple[list[Any], list[Any]]:
        """Read the `image` and `flow_rate` columns of one parquet shard."""
        try:
            table = pq.read_table(parquet_path)
        except Exception as exc:
            raise ValidationError(f"Failed to read parquet {parquet_path}: {exc}") from exc

        col_names = set(table.column_names)
        if "image" not in col_names or "flow_rate" not in col_names:
            raise ValidationError(
                f"Parquet {parquet_path} must contain 'image' and 'flow_rate' columns"
            )
        return table["image"].to_pylist(), table["flow_rate"].to_pylist()

    @staticmethod
    def _parse_flow(raw_flow: Any) -> float | None:
        """Finite float flow rate, or None when missing / non-numeric / non-finite."""
        if raw_flow is None:
            return None
        try:
            flow = float(raw_flow)
        except (TypeError, ValueError):
            return None
        return flow if math.isfinite(flow) else None

    def _clean_row(
        self,
        img_entry: Any,
        raw_flow: Any,
        seen_hashes: set[str],
    ) -> tuple[str, _CaxtonItem | None]:
        """Classify one row as a stats drop key, or as ("good" | "over", item)."""
        raw_bytes = img_entry.get("bytes") if isinstance(img_entry, dict) else img_entry
        if not isinstance(raw_bytes, (bytes, bytearray)) or not raw_bytes:
            return "dropped_corrupt", None
        payload = bytes(raw_bytes)

        try:
            with Image.open(io.BytesIO(payload)) as img:
                img_format = (img.format or "").upper()
                rgb = img.convert("RGB")
        except (OSError, UnidentifiedImageError, ValueError):
            return "dropped_corrupt", None

        if rgb.size != TL_CAXTON_EXPECTED_SIZE:
            return "dropped_size", None
        if float(np.asarray(rgb, dtype=np.float32).mean()) < self._min_brightness:
            return "dropped_dark", None

        digest = hashlib.sha256(payload).hexdigest()
        if digest in seen_hashes:
            return "dropped_duplicate", None
        seen_hashes.add(digest)

        flow = self._parse_flow(raw_flow)
        if flow is None:
            return "dropped_invalid_flow", None
        if flow < TL_CAXTON_GOOD_FLOW_MIN:
            return "dropped_under", None

        ext = "jpg" if img_format == "JPEG" else "png"
        bucket = "good" if flow <= TL_CAXTON_GOOD_FLOW_MAX else "over"
        return bucket, (digest, payload, ext, flow)

    def _clean_items(
        self, parquet_files: list[Path]
    ) -> tuple[list[_CaxtonItem], list[_CaxtonItem], dict[str, int]]:
        """Clean and dedupe every shard row into good / over-extrusion items plus stats."""
        stats: dict[str, int] = {
            "raw_rows": 0,
            "dropped_corrupt": 0,
            "dropped_size": 0,
            "dropped_dark": 0,
            "dropped_duplicate": 0,
            "dropped_invalid_flow": 0,
            "dropped_under": 0,
            "clean_good": 0,
            "clean_over": 0,
        }
        seen_hashes: set[str] = set()
        buckets: dict[str, list[_CaxtonItem]] = {"good": [], "over": []}

        for parquet_path in parquet_files:
            image_col, flow_col = self._read_parquet_columns(parquet_path)
            for img_entry, raw_flow in zip(image_col, flow_col, strict=True):
                stats["raw_rows"] += 1
                key, item = self._clean_row(img_entry, raw_flow, seen_hashes)
                if item is None:
                    stats[key] += 1
                else:
                    buckets[key].append(item)

        stats["clean_good"] = len(buckets["good"])
        stats["clean_over"] = len(buckets["over"])
        return buckets["good"], buckets["over"], stats

    def records(self, cache_dir: Path) -> list[SliceRecord]:
        parquet_files = sorted(cache_dir.glob("*.parquet"))
        if not parquet_files:
            raise NotFoundError(f"No parquet files found in {cache_dir}")

        good_items, over_items, stats = self._clean_items(parquet_files)
        self.last_stats = stats
        logger.info("TL-Caxton cleaning stats: %s", stats)

        good_items.sort(key=lambda item: item[0])
        over_items.sort(key=lambda item: item[0])

        n_ref, n_ho_good, n_teach, n_ho_def = allocate_slice_counts(
            len(good_items),
            len(over_items),
            target_reference=self.TARGET_REFERENCE,
            target_holdout_good=self.TARGET_HOLDOUT_GOOD,
            target_teaching=self.TARGET_TEACHING,
            target_holdout_defect=self.TARGET_HOLDOUT_DEFECT,
        )

        rng = random.Random(self._seed)
        chosen_good = rng.sample(good_items, n_ref + n_ho_good)
        chosen_over = rng.sample(over_items, n_teach + n_ho_def)

        ref_items = chosen_good[:n_ref]
        ho_good_items = chosen_good[n_ref:]
        teach_items = chosen_over[:n_teach]
        ho_defect_items = chosen_over[n_teach:]

        holdout_pool: list[tuple[_CaxtonItem, SessionStatus, str | None]] = [
            (item, SessionStatus.GOOD, None) for item in ho_good_items
        ] + [
            (item, SessionStatus.DEFECT, "over-extrusion") for item in ho_defect_items
        ]
        rng.shuffle(holdout_pool)

        extracted_dir = cache_dir / "extracted"
        extracted_dir.mkdir(parents=True, exist_ok=True)

        records: list[SliceRecord] = []

        def _append_record(
            asset_code: str,
            payload: bytes,
            ext: str,
            flow: float,
            *,
            truth: SessionStatus,
            defect_name: str | None,
            role: SliceRole,
            teaching_bbox: BBox | None,
        ) -> None:
            img_path = extracted_dir / f"{asset_code}.{ext}"
            write_atomic(img_path, payload)
            records.append(
                SliceRecord(
                    asset_code=asset_code,
                    process_type="am",
                    image_path=img_path,
                    flow_rate_pct=flow,
                    truth=truth,
                    defect_name=defect_name,
                    role=role,
                    teaching_bbox=teaching_bbox,
                )
            )

        for idx, (_digest, payload, ext, flow) in enumerate(ref_items, start=1):
            _append_record(
                f"am-ref-{idx:02d}",
                payload,
                ext,
                flow,
                truth=SessionStatus.GOOD,
                defect_name=None,
                role=SliceRole.REFERENCE,
                teaching_bbox=None,
            )
        for idx, (_digest, payload, ext, flow) in enumerate(teach_items, start=1):
            _append_record(
                f"am-teach-{idx:02d}",
                payload,
                ext,
                flow,
                truth=SessionStatus.DEFECT,
                defect_name="over-extrusion",
                role=SliceRole.TEACHING,
                teaching_bbox=TL_CAXTON_TEACHING_BBOX,
            )
        for idx, ((_digest, payload, ext, flow), truth, defect_name) in enumerate(
            holdout_pool, start=1
        ):
            _append_record(
                f"am-eval-{idx:02d}",
                payload,
                ext,
                flow,
                truth=truth,
                defect_name=defect_name,
                role=SliceRole.HOLDOUT,
                teaching_bbox=None,
            )

        return records


class MvtecLocoSource:
    """Adapter for MVTec LOCO AD splicing_connectors (CC BY-NC-SA 4.0)."""

    name: str = "mvtec-loco"
    license: str = "CC BY-NC-SA 4.0"
    url: str = "https://huggingface.co/datasets/Rafa612/mvtec_loco"

    CATEGORY: str = "splicing_connectors"
    TREE_API_BASE: str = "https://huggingface.co/api/datasets/Rafa612/mvtec_loco/tree/main"
    RESOLVE_BASE: str = "https://huggingface.co/datasets/Rafa612/mvtec_loco/resolve/main"
    DEFECT_NAME: str = "splicing-connector-anomaly"
    TARGET_REFERENCE: int = 16
    TARGET_HOLDOUT_GOOD: int = 10
    TARGET_TEACHING: int = 1
    TARGET_HOLDOUT_DEFECT: int = 10

    def __init__(
        self,
        *,
        seed: int = DEFAULT_SEED,
        max_per_class: int | None = None,
        max_long_side: int = MVTEC_LOCO_MAX_LONG_SIDE,
        transport: httpx.BaseTransport | None = None,
        timeout: float = DEFAULT_HTTP_TIMEOUT,
    ) -> None:
        if max_per_class is not None and max_per_class <= 0:
            raise ValidationError("max_per_class must be positive or None")
        if max_long_side < 16:
            raise ValidationError("max_long_side must be >= 16")
        self._seed = seed
        self._max_per_class = max_per_class
        self._max_long_side = max_long_side
        self._transport = transport
        self._timeout = timeout
        self.last_stats: dict[str, int] = {}

    def _split_download_limits(self) -> tuple[int, int, int]:
        n_train = self.TARGET_REFERENCE
        n_test_good = self.TARGET_HOLDOUT_GOOD
        n_test_anom = self.TARGET_TEACHING + self.TARGET_HOLDOUT_DEFECT
        if self._max_per_class is not None:
            n_train = min(n_train, self._max_per_class)
            n_test_good = min(n_test_good, self._max_per_class)
            n_test_anom = min(n_test_anom, self._max_per_class)
        return n_train, n_test_good, n_test_anom

    def _is_cache_ready(self, cache_dir: Path) -> bool:
        if not (cache_dir / "license.txt").is_file():
            return False
        n_train, n_test_good, n_test_anom = self._split_download_limits()
        train_good_files = _list_image_files(cache_dir / "train" / "good")
        test_good_files = _list_image_files(cache_dir / "test" / "good")
        anom_files = _list_image_files(cache_dir / "test" / "logical_anomalies")
        if (
            len(train_good_files) < n_train
            or len(test_good_files) < n_test_good
            or len(anom_files) < n_test_anom
        ):
            return False
        gt_root = cache_dir / "ground_truth" / "logical_anomalies"
        masked_count = sum(
            1 for img_path in anom_files if _list_image_files(gt_root / img_path.stem)
        )
        return masked_count >= min(self.TARGET_TEACHING, n_test_anom)

    def _list_remote_image_paths(self, subpath: str, client: httpx.Client) -> list[str]:
        payload = _fetch_json(f"{self.TREE_API_BASE}/{subpath}", client)
        if not isinstance(payload, list):
            raise BackendError(f"Unexpected tree response for {subpath}")
        paths = [
            str(entry["path"])
            for entry in payload
            if isinstance(entry, dict)
            and entry.get("type") == "file"
            and isinstance(entry.get("path"), str)
            and Path(entry["path"]).suffix.lower() in IMAGE_SUFFIXES
        ]
        paths.sort()
        return paths

    def _resolve_remote_dest(self, cache_dir: Path, remote_path: str) -> Path:
        if not isinstance(remote_path, str) or not remote_path:
            raise ValidationError(f"Invalid remote path: {remote_path!r}")
        if "\x00" in remote_path or "\\" in remote_path:
            raise ValidationError(f"Unsafe remote path: {remote_path!r}")
        raw_posix = PurePosixPath(remote_path)
        if raw_posix.is_absolute() or any(part == ".." for part in raw_posix.parts):
            raise ValidationError(f"Remote path escapes dataset root: {remote_path!r}")
        rel = remote_path.removeprefix(f"{self.CATEGORY}/")
        return _safe_cache_dest(cache_dir, rel)

    def fetch(self, cache_dir: Path) -> None:
        cache_dir.mkdir(parents=True, exist_ok=True)
        if self._is_cache_ready(cache_dir):
            return

        n_train, n_test_good, n_test_anom = self._split_download_limits()

        with _http_client(self._transport, self._timeout) as client:
            train_good_paths = self._list_remote_image_paths(
                f"{self.CATEGORY}/train/good", client
            )
            test_good_paths = self._list_remote_image_paths(f"{self.CATEGORY}/test/good", client)
            anom_paths = self._list_remote_image_paths(
                f"{self.CATEGORY}/test/logical_anomalies", client
            )

            train_good_targets = [
                (remote_path, self._resolve_remote_dest(cache_dir, remote_path))
                for remote_path in train_good_paths
            ]
            test_good_targets = [
                (remote_path, self._resolve_remote_dest(cache_dir, remote_path))
                for remote_path in test_good_paths
            ]
            anom_targets = [
                (
                    remote_path,
                    self._resolve_remote_dest(cache_dir, remote_path),
                    _safe_cache_dest(
                        cache_dir,
                        f"ground_truth/logical_anomalies/{PurePosixPath(remote_path).stem}",
                    ),
                )
                for remote_path in anom_paths
            ]

            rng = random.Random(self._seed)
            if len(train_good_targets) > n_train:
                train_good_targets = sorted(
                    rng.sample(train_good_targets, n_train), key=lambda item: item[0]
                )
            if len(test_good_targets) > n_test_good:
                test_good_targets = sorted(
                    rng.sample(test_good_targets, n_test_good), key=lambda item: item[0]
                )
            if len(anom_targets) > n_test_anom:
                anom_targets = sorted(
                    rng.sample(anom_targets, n_test_anom), key=lambda item: item[0]
                )

            _download_file(
                f"{self.RESOLVE_BASE}/{self.CATEGORY}/license.txt",
                _safe_cache_dest(cache_dir, "license.txt"),
                client,
            )

            for remote_path, dest in (*train_good_targets, *test_good_targets):
                _download_file(f"{self.RESOLVE_BASE}/{remote_path}", dest, client)

            for remote_path, dest, local_mask_dir in anom_targets:
                _download_file(f"{self.RESOLVE_BASE}/{remote_path}", dest, client)
                if _list_image_files(local_mask_dir):
                    continue
                stem = PurePosixPath(remote_path).stem
                mask_paths = self._list_remote_image_paths(
                    f"{self.CATEGORY}/ground_truth/logical_anomalies/{stem}", client
                )
                mask_targets = [
                    (mask_remote, self._resolve_remote_dest(cache_dir, mask_remote))
                    for mask_remote in mask_paths
                ]
                for mask_remote, mask_dest in mask_targets:
                    _download_file(f"{self.RESOLVE_BASE}/{mask_remote}", mask_dest, client)

    def _resolve_root(self, cache_dir: Path) -> Path:
        if (cache_dir / "test").is_dir():
            return cache_dir
        nested = cache_dir / self.CATEGORY
        if (nested / "test").is_dir():
            return nested
        raise NotFoundError(f"MVTec LOCO test directory not found in {cache_dir}")

    @staticmethod
    def _split_teaching_defects(
        rng: random.Random,
        defect_items: list[_LocoDefectItem],
        chosen_defect: list[_LocoDefectItem],
        n_teach: int,
        n_ho_def: int,
    ) -> tuple[list[_LocoDefectItem], list[_LocoDefectItem]]:
        """Teaching / holdout defects; teaching samples must carry a ground-truth mask bbox.

        When the seeded draw puts an unmasked image in the teaching slot, teaching is redrawn
        from masked images only and the holdout from the rest.
        """
        if not any(item[3] is None for item in chosen_defect[:n_teach]):
            return chosen_defect[:n_teach], chosen_defect[n_teach:]
        masked_all = [item for item in defect_items if item[3] is not None]
        if len(masked_all) < n_teach:
            raise ValidationError(
                "MVTec LOCO teaching selection requires a non-empty ground_truth mask"
            )
        teach_items = rng.sample(masked_all, n_teach)
        teach_hashes = {item[0] for item in teach_items}
        remaining_defects = [item for item in defect_items if item[0] not in teach_hashes]
        return teach_items, rng.sample(remaining_defects, n_ho_def)

    def records(self, cache_dir: Path) -> list[SliceRecord]:
        root = self._resolve_root(cache_dir)
        train_good_dir = root / "train" / "good"
        test_good_dir = root / "test" / "good"
        anom_dir = root / "test" / "logical_anomalies"
        gt_dir = root / "ground_truth" / "logical_anomalies"

        if not train_good_dir.is_dir() or not test_good_dir.is_dir() or not anom_dir.is_dir():
            raise NotFoundError(
                f"Expected train/good, test/good, and test/logical_anomalies under {root}"
            )

        stats: dict[str, int] = {
            "raw_train_good": 0,
            "raw_test_good": 0,
            "raw_defect": 0,
            "dropped_corrupt": 0,
            "dropped_duplicate": 0,
            "clean_train_good": 0,
            "clean_test_good": 0,
            "clean_defect": 0,
        }

        seen_hashes: set[str] = set()
        train_good_items: list[tuple[str, Path, tuple[int, int]]] = []
        test_good_items: list[tuple[str, Path, tuple[int, int]]] = []
        defect_items: list[_LocoDefectItem] = []

        def _collect_dir(
            directory: Path, raw_stat_key: str
        ) -> list[tuple[str, Path, tuple[int, int]]]:
            collected: list[tuple[str, Path, tuple[int, int]]] = []
            for img_path in _list_image_files(directory):
                stats[raw_stat_key] += 1
                raw = img_path.read_bytes()
                try:
                    with Image.open(io.BytesIO(raw)) as img:
                        orig_size = img.convert("RGB").size
                except (OSError, UnidentifiedImageError, ValueError):
                    stats["dropped_corrupt"] += 1
                    continue

                digest = hashlib.sha256(raw).hexdigest()
                if digest in seen_hashes:
                    stats["dropped_duplicate"] += 1
                    continue
                seen_hashes.add(digest)
                collected.append((digest, img_path, orig_size))
            return collected

        train_good_items = _collect_dir(train_good_dir, "raw_train_good")
        test_good_items = _collect_dir(test_good_dir, "raw_test_good")
        for digest, img_path, orig_size in _collect_dir(anom_dir, "raw_defect"):
            new_w, new_h = _scaled_dimensions(orig_size[0], orig_size[1], self._max_long_side)
            bbox = _compute_mask_bbox(gt_dir / img_path.stem, new_w, new_h)
            defect_items.append((digest, img_path, orig_size, bbox))

        stats["clean_train_good"] = len(train_good_items)
        stats["clean_test_good"] = len(test_good_items)
        stats["clean_defect"] = len(defect_items)
        self.last_stats = stats
        logger.info("MVTec LOCO cleaning stats: %s", stats)

        if not train_good_items:
            raise ValidationError("At least one clean train/good sample is required")
        if not test_good_items:
            raise ValidationError("At least one clean test/good sample is required")
        if not defect_items:
            raise ValidationError("At least one clean defect sample is required")

        train_good_items.sort(key=lambda item: item[0])
        test_good_items.sort(key=lambda item: item[0])
        defect_items.sort(key=lambda item: item[0])

        n_ref = min(self.TARGET_REFERENCE, len(train_good_items))
        n_ho_good = min(self.TARGET_HOLDOUT_GOOD, len(test_good_items))
        n_teach = min(self.TARGET_TEACHING, len(defect_items))
        n_ho_def = min(self.TARGET_HOLDOUT_DEFECT, len(defect_items) - n_teach)

        rng = random.Random(self._seed)
        ref_items = rng.sample(train_good_items, n_ref)
        ho_good_items = rng.sample(test_good_items, n_ho_good)
        chosen_defect = rng.sample(defect_items, n_teach + n_ho_def)

        teach_items, ho_defect_items = self._split_teaching_defects(
            rng, defect_items, chosen_defect, n_teach, n_ho_def
        )

        holdout_pool: list[tuple[Path, SessionStatus, str | None]] = [
            (item[1], SessionStatus.GOOD, None) for item in ho_good_items
        ] + [
            (item[1], SessionStatus.DEFECT, self.DEFECT_NAME) for item in ho_defect_items
        ]
        rng.shuffle(holdout_pool)

        processed_dir = cache_dir / "processed"
        processed_dir.mkdir(parents=True, exist_ok=True)

        def _materialize_resized(src_path: Path, asset_code: str) -> Path:
            with Image.open(src_path) as img:
                rgb = img.convert("RGB")
                new_w, new_h = _scaled_dimensions(rgb.width, rgb.height, self._max_long_side)
                if (new_w, new_h) != rgb.size:
                    rgb = rgb.resize((new_w, new_h), Image.Resampling.LANCZOS)
                dest = processed_dir / f"{asset_code}.png"
                _save_png_atomic(rgb, dest)
                return dest

        records: list[SliceRecord] = []

        def _append(
            asset_code: str,
            src_path: Path,
            *,
            truth: SessionStatus,
            defect_name: str | None,
            role: SliceRole,
            teaching_bbox: BBox | None,
        ) -> None:
            out_path = _materialize_resized(src_path, asset_code)
            records.append(
                SliceRecord(
                    asset_code=asset_code,
                    process_type="assembly",
                    image_path=out_path,
                    flow_rate_pct=None,
                    truth=truth,
                    defect_name=defect_name,
                    role=role,
                    teaching_bbox=teaching_bbox,
                )
            )

        for idx, (_digest, src_path, _size) in enumerate(ref_items, start=1):
            _append(
                f"assembly-ref-{idx:02d}",
                src_path,
                truth=SessionStatus.GOOD,
                defect_name=None,
                role=SliceRole.REFERENCE,
                teaching_bbox=None,
            )
        for idx, (_digest, src_path, _size, bbox) in enumerate(teach_items, start=1):
            _append(
                f"assembly-teach-{idx:02d}",
                src_path,
                truth=SessionStatus.DEFECT,
                defect_name=self.DEFECT_NAME,
                role=SliceRole.TEACHING,
                teaching_bbox=bbox,
            )
        for idx, (src_path, truth, defect_name) in enumerate(holdout_pool, start=1):
            _append(
                f"assembly-eval-{idx:02d}",
                src_path,
                truth=truth,
                defect_name=defect_name,
                role=SliceRole.HOLDOUT,
                teaching_bbox=None,
            )

        return records


SOURCES: dict[str, DatasetSource] = {
    "tl-caxton": TlCaxtonSource(),
    "mvtec-loco": MvtecLocoSource(),
}
