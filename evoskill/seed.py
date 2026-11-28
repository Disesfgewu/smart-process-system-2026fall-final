"""Public dataset adapters, cleaning/sampling pipeline, document chunking, and DB seeding."""

from __future__ import annotations

import hashlib
import io
import json
import logging
import math
import random
import re
import shutil
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path, PurePosixPath
from typing import Any, Protocol
from uuid import uuid4

import httpx
import numpy as np
import pyarrow.parquet as pq
from PIL import Image, UnidentifiedImageError
from pypdf import PdfReader

from evoskill.config import Settings, storage_uri, write_atomic
from evoskill.domain import (
    BBox,
    InspectionSession,
    RagChunk,
    RiskLevel,
    SensorReading,
    SessionStatus,
    Skill,
    SkillSpec,
    SliceRecord,
    SliceRole,
)
from evoskill.embedding import Embedder
from evoskill.errors import BackendError, NotFoundError, ValidationError
from evoskill.repository import Repository
from evoskill.skills import cp_score, render_skill_md, skill_uri

logger = logging.getLogger(__name__)

DEFAULT_SEED = 42
DEFAULT_HTTP_TIMEOUT = 60.0
DEFAULT_CHUNK_SIZE = 800
MANIFEST_FILENAME = "slice_manifest.json"

TL_CAXTON_EXPECTED_SIZE: tuple[int, int] = (350, 350)
TL_CAXTON_MIN_BRIGHTNESS = 20.0
TL_CAXTON_GOOD_FLOW_MIN = 90.0
TL_CAXTON_GOOD_FLOW_MAX = 110.0
TL_CAXTON_TEACHING_BBOX = BBox(x1=110, y1=175, x2=240, y2=295)

MVTEC_LOCO_MAX_LONG_SIDE = 512

DEFAULT_DOC_URLS: dict[str, str] = {
    "NIST.AMS.300-1.pdf": "https://nvlpubs.nist.gov/nistpubs/ams/NIST.AMS.300-1.pdf",
    "NIST.AMS.200-2.pdf": "https://nvlpubs.nist.gov/nistpubs/ams/NIST.AMS.200-2.pdf",
}

_IMAGE_EXTENSIONS = frozenset({".png", ".jpg", ".jpeg", ".bmp", ".webp"})
_GENERATED_STORAGE_SUBDIRS = ("images", "exemplars", "overlays", "skills")
_MULTI_SPACE_RE = re.compile(r"[ \t]+")
_MULTI_NEWLINE_RE = re.compile(r"\n{3,}")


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


# --- Atomic I/O and HTTP helpers --------------------------------------------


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


# --- Stratified allocation --------------------------------------------------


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

    Exact 5.6 targets are used when enough cleaned samples are available.
    When fewer cleaned samples exist (such as small offline test fixtures):
    - Good samples scale proportionally between reference and holdout_good
      (keeping at least 1 in each bucket whenever available_good >= 2, or
      (1, 0) when available_good == 1).
    - Defect samples prioritize teaching (up to target_teaching) and allocate
      remaining defect samples (up to target_holdout_defect) to holdout.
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


# --- TL-Caxton adapter ------------------------------------------------------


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
        # Allow a pre-populated offline cache_dir containing custom fixture parquet(s).
        if not present_standard and any(
            p.is_file() and p.stat().st_size > 0 for p in cache_dir.glob("*.parquet")
        ):
            return
        missing = [fname for fname in self.PARQUET_FILES if fname not in present_standard]
        if not missing:
            return
        with _http_client(self._transport, self._timeout) as client:
            for fname in missing:
                url = f"{self.RESOLVE_BASE}/{fname}"
                _download_file(url, cache_dir / fname, client)

    def records(self, cache_dir: Path) -> list[SliceRecord]:
        parquet_files = sorted(cache_dir.glob("*.parquet"))
        if not parquet_files:
            raise NotFoundError(f"No parquet files found in {cache_dir}")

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
        # Each entry: (sha256, raw_bytes, file_ext, flow_rate_pct)
        good_items: list[tuple[str, bytes, str, float]] = []
        over_items: list[tuple[str, bytes, str, float]] = []

        for parquet_path in parquet_files:
            try:
                table = pq.read_table(parquet_path)
            except Exception as exc:
                raise ValidationError(f"Failed to read parquet {parquet_path}: {exc}") from exc

            col_names = set(table.column_names)
            if "image" not in col_names or "flow_rate" not in col_names:
                raise ValidationError(
                    f"Parquet {parquet_path} must contain 'image' and 'flow_rate' columns"
                )

            image_col = table["image"].to_pylist()
            flow_col = table["flow_rate"].to_pylist()

            for img_entry, raw_flow in zip(image_col, flow_col, strict=True):
                stats["raw_rows"] += 1
                raw_bytes = (
                    img_entry.get("bytes")
                    if isinstance(img_entry, dict)
                    else img_entry
                )
                if not isinstance(raw_bytes, (bytes, bytearray)) or not raw_bytes:
                    stats["dropped_corrupt"] += 1
                    continue
                payload = bytes(raw_bytes)

                try:
                    with Image.open(io.BytesIO(payload)) as img:
                        img_format = (img.format or "").upper()
                        rgb = img.convert("RGB")
                except (OSError, UnidentifiedImageError, ValueError):
                    stats["dropped_corrupt"] += 1
                    continue

                if rgb.size != TL_CAXTON_EXPECTED_SIZE:
                    stats["dropped_size"] += 1
                    continue

                mean_brightness = float(np.asarray(rgb, dtype=np.float32).mean())
                if mean_brightness < self._min_brightness:
                    stats["dropped_dark"] += 1
                    continue

                digest = hashlib.sha256(payload).hexdigest()
                if digest in seen_hashes:
                    stats["dropped_duplicate"] += 1
                    continue
                seen_hashes.add(digest)

                if raw_flow is None:
                    stats["dropped_invalid_flow"] += 1
                    continue
                try:
                    flow = float(raw_flow)
                except (TypeError, ValueError):
                    stats["dropped_invalid_flow"] += 1
                    continue
                if not math.isfinite(flow):
                    stats["dropped_invalid_flow"] += 1
                    continue

                if flow < TL_CAXTON_GOOD_FLOW_MIN:
                    stats["dropped_under"] += 1
                    continue

                ext = "jpg" if img_format == "JPEG" else "png"
                if flow <= TL_CAXTON_GOOD_FLOW_MAX:
                    good_items.append((digest, payload, ext, flow))
                else:
                    over_items.append((digest, payload, ext, flow))

        stats["clean_good"] = len(good_items)
        stats["clean_over"] = len(over_items)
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

        holdout_pool: list[tuple[tuple[str, bytes, str, float], SessionStatus, str | None]] = [
            (item, SessionStatus.GOOD, None) for item in ho_good_items
        ] + [
            (item, SessionStatus.DEFECT, "over-extrusion") for item in ho_defect_items
        ]
        rng.shuffle(holdout_pool)

        extracted_dir = cache_dir / "extracted"
        extracted_dir.mkdir(parents=True, exist_ok=True)

        records: list[SliceRecord] = []

        for idx, (_digest, payload, ext, flow) in enumerate(ref_items, start=1):
            asset_code = f"am-ref-{idx:02d}"
            img_path = extracted_dir / f"{asset_code}.{ext}"
            write_atomic(img_path, payload)
            records.append(
                SliceRecord(
                    asset_code=asset_code,
                    process_type="am",
                    image_path=img_path,
                    flow_rate_pct=flow,
                    truth=SessionStatus.GOOD,
                    defect_name=None,
                    role=SliceRole.REFERENCE,
                    teaching_bbox=None,
                )
            )

        for idx, (_digest, payload, ext, flow) in enumerate(teach_items, start=1):
            asset_code = f"am-teach-{idx:02d}"
            img_path = extracted_dir / f"{asset_code}.{ext}"
            write_atomic(img_path, payload)
            records.append(
                SliceRecord(
                    asset_code=asset_code,
                    process_type="am",
                    image_path=img_path,
                    flow_rate_pct=flow,
                    truth=SessionStatus.DEFECT,
                    defect_name="over-extrusion",
                    role=SliceRole.TEACHING,
                    teaching_bbox=TL_CAXTON_TEACHING_BBOX,
                )
            )

        for idx, ((_digest, payload, ext, flow), truth, defect_name) in enumerate(
            holdout_pool, start=1
        ):
            asset_code = f"am-eval-{idx:02d}"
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
                    role=SliceRole.HOLDOUT,
                    teaching_bbox=None,
                )
            )

        return records


# --- MVTec LOCO AD adapter --------------------------------------------------


def _list_image_files(directory: Path) -> list[Path]:
    if not directory.is_dir():
        return []
    return sorted(
        p for p in directory.iterdir() if p.is_file() and p.suffix.lower() in _IMAGE_EXTENSIONS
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
        """Return (train_good, test_good, test_anomalies) file counts needed for sampling."""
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
            and Path(entry["path"]).suffix.lower() in _IMAGE_EXTENSIONS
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

            # Validate every remote-derived destination before issuing any file download.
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

            # Deterministically select only the files needed for the slice.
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

            for remote_path, dest in train_good_targets:
                _download_file(f"{self.RESOLVE_BASE}/{remote_path}", dest, client)

            for remote_path, dest in test_good_targets:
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
        # (sha256, src_path, orig_size)
        train_good_items: list[tuple[str, Path, tuple[int, int]]] = []
        test_good_items: list[tuple[str, Path, tuple[int, int]]] = []
        # (sha256, src_path, orig_size, teaching_bbox | None)
        defect_items: list[tuple[str, Path, tuple[int, int], BBox | None]] = []

        def _collect_good_dir(
            directory: Path,
            raw_stat_key: str,
            target: list[tuple[str, Path, tuple[int, int]]],
        ) -> None:
            for img_path in _list_image_files(directory):
                stats[raw_stat_key] += 1
                raw = img_path.read_bytes()
                try:
                    with Image.open(io.BytesIO(raw)) as img:
                        rgb = img.convert("RGB")
                        orig_size = rgb.size
                except (OSError, UnidentifiedImageError, ValueError):
                    stats["dropped_corrupt"] += 1
                    continue

                digest = hashlib.sha256(raw).hexdigest()
                if digest in seen_hashes:
                    stats["dropped_duplicate"] += 1
                    continue
                seen_hashes.add(digest)
                target.append((digest, img_path, orig_size))

        _collect_good_dir(train_good_dir, "raw_train_good", train_good_items)
        _collect_good_dir(test_good_dir, "raw_test_good", test_good_items)

        for img_path in _list_image_files(anom_dir):
            stats["raw_defect"] += 1
            raw = img_path.read_bytes()
            try:
                with Image.open(io.BytesIO(raw)) as img:
                    rgb = img.convert("RGB")
                    orig_size = rgb.size
            except (OSError, UnidentifiedImageError, ValueError):
                stats["dropped_corrupt"] += 1
                continue

            digest = hashlib.sha256(raw).hexdigest()
            if digest in seen_hashes:
                stats["dropped_duplicate"] += 1
                continue
            seen_hashes.add(digest)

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

        # Ensure teaching sample(s) have a valid ground-truth mask bbox.
        if any(item[3] is None for item in chosen_defect[:n_teach]):
            masked_all = [item for item in defect_items if item[3] is not None]
            if len(masked_all) < n_teach:
                raise ValidationError(
                    "MVTec LOCO teaching selection requires a non-empty ground_truth mask"
                )
            teach_items = rng.sample(masked_all, n_teach)
            teach_hashes = {item[0] for item in teach_items}
            remaining_defects = [item for item in defect_items if item[0] not in teach_hashes]
            ho_defect_items = rng.sample(remaining_defects, n_ho_def)
        else:
            teach_items = chosen_defect[:n_teach]
            ho_defect_items = chosen_defect[n_teach:]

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

        for idx, (_digest, src_path, _size) in enumerate(ref_items, start=1):
            asset_code = f"assembly-ref-{idx:02d}"
            out_path = _materialize_resized(src_path, asset_code)
            records.append(
                SliceRecord(
                    asset_code=asset_code,
                    process_type="assembly",
                    image_path=out_path,
                    flow_rate_pct=None,
                    truth=SessionStatus.GOOD,
                    defect_name=None,
                    role=SliceRole.REFERENCE,
                    teaching_bbox=None,
                )
            )

        for idx, (_digest, src_path, _size, bbox) in enumerate(teach_items, start=1):
            asset_code = f"assembly-teach-{idx:02d}"
            out_path = _materialize_resized(src_path, asset_code)
            records.append(
                SliceRecord(
                    asset_code=asset_code,
                    process_type="assembly",
                    image_path=out_path,
                    flow_rate_pct=None,
                    truth=SessionStatus.DEFECT,
                    defect_name=self.DEFECT_NAME,
                    role=SliceRole.TEACHING,
                    teaching_bbox=bbox,
                )
            )

        for idx, (src_path, truth, defect_name) in enumerate(holdout_pool, start=1):
            asset_code = f"assembly-eval-{idx:02d}"
            out_path = _materialize_resized(src_path, asset_code)
            records.append(
                SliceRecord(
                    asset_code=asset_code,
                    process_type="assembly",
                    image_path=out_path,
                    flow_rate_pct=None,
                    truth=truth,
                    defect_name=defect_name,
                    role=SliceRole.HOLDOUT,
                    teaching_bbox=None,
                )
            )

        return records


SOURCES: dict[str, DatasetSource] = {
    "tl-caxton": TlCaxtonSource(),
    "mvtec-loco": MvtecLocoSource(),
}


# --- Document ingestion and chunking ----------------------------------------


def _normalize_text(text: str) -> str:
    cleaned = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = [_MULTI_SPACE_RE.sub(" ", line).strip() for line in cleaned.split("\n")]
    joined = "\n".join(lines).strip()
    return _MULTI_NEWLINE_RE.sub("\n\n", joined)


def split_text_chunks(text: str, chunk_size: int = DEFAULT_CHUNK_SIZE) -> list[str]:
    """Split normalized text into chunks of roughly chunk_size characters."""
    if chunk_size <= 0:
        raise ValidationError("chunk_size must be positive")
    normalized = _normalize_text(text)
    if not normalized:
        return []

    chunks: list[str] = []
    start = 0
    total = len(normalized)
    min_cut_offset = max(1, int(chunk_size * 0.6))

    while start < total:
        end = min(total, start + chunk_size)
        if end < total:
            window = normalized[start:end]
            cut: int | None = None
            for sep in ("\n\n", "\n", ". ", " "):
                pos = window.rfind(sep)
                if pos >= min_cut_offset:
                    cut = start + pos + len(sep)
                    break
            if cut is not None and cut > start:
                end = cut

        piece = normalized[start:end].strip()
        if piece:
            chunks.append(piece)
        start = end

    return chunks


def fetch_default_docs(
    docs_dir: Path,
    *,
    transport: httpx.BaseTransport | None = None,
    timeout: float = DEFAULT_HTTP_TIMEOUT,
) -> list[Path]:
    """Download public-domain NIST AMS PDFs into docs_dir, skipping existing files."""
    docs_dir.mkdir(parents=True, exist_ok=True)
    downloaded: list[Path] = []
    with _http_client(transport, timeout) as client:
        for filename, url in DEFAULT_DOC_URLS.items():
            dest = docs_dir / filename
            _download_file(url, dest, client)
            downloaded.append(dest)
    return downloaded


def chunk_document(path: Path, chunk_size: int = DEFAULT_CHUNK_SIZE) -> list[RagChunk]:
    """Chunk a single .pdf or .txt document page-by-page into RagChunk records."""
    doc_path = Path(path)
    if not doc_path.is_file():
        raise NotFoundError(f"Document not found: {doc_path}")

    suffix = doc_path.suffix.lower()
    doc_title = doc_path.stem
    pages: list[tuple[int, str]] = []

    if suffix == ".pdf":
        try:
            reader = PdfReader(str(doc_path))
            for page_no, page in enumerate(reader.pages, start=1):
                pages.append((page_no, page.extract_text() or ""))
        except Exception as exc:
            raise ValidationError(f"Failed to read PDF {doc_path}: {exc}") from exc
    elif suffix == ".txt":
        try:
            raw_text = doc_path.read_text(encoding="utf-8")
        except OSError as exc:
            raise ValidationError(f"Failed to read text document {doc_path}: {exc}") from exc
        for page_no, page_text in enumerate(raw_text.split("\f"), start=1):
            pages.append((page_no, page_text))
    else:
        raise ValidationError(f"Unsupported document extension: {doc_path.name!r}")

    chunks: list[RagChunk] = []
    seen_keys: set[tuple[str, int, str]] = set()
    for page_no, page_text in pages:
        for piece in split_text_chunks(page_text, chunk_size=chunk_size):
            key = (doc_title, page_no, piece)
            if key in seen_keys:
                continue
            seen_keys.add(key)
            chunks.append(
                RagChunk(
                    chunk_id=uuid4(),
                    doc_title=doc_title,
                    page_no=page_no,
                    content_text=piece,
                )
            )
    return chunks


def load_doc_chunks(
    docs_dir: Path,
    *,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    transport: httpx.BaseTransport | None = None,
    timeout: float = DEFAULT_HTTP_TIMEOUT,
) -> list[RagChunk]:
    """Load and chunk all .pdf/.txt docs from docs_dir, fetching NIST PDFs if empty."""
    docs_dir.mkdir(parents=True, exist_ok=True)
    doc_files = sorted(
        p for p in docs_dir.iterdir() if p.is_file() and p.suffix.lower() in {".pdf", ".txt"}
    )
    if not doc_files:
        fetch_default_docs(docs_dir, transport=transport, timeout=timeout)
        doc_files = sorted(
            p for p in docs_dir.iterdir() if p.is_file() and p.suffix.lower() in {".pdf", ".txt"}
        )

    all_chunks: list[RagChunk] = []
    seen_keys: set[tuple[str, int, str]] = set()
    for doc_file in doc_files:
        for chunk in chunk_document(doc_file, chunk_size=chunk_size):
            key = (chunk.doc_title, chunk.page_no, chunk.content_text)
            if key in seen_keys:
                continue
            seen_keys.add(key)
            all_chunks.append(chunk)
    return all_chunks


# --- Base skill -------------------------------------------------------------


def build_base_skill(created_at: datetime | None = None) -> Skill:
    """Build the baseline L0 general-inspection Skill."""
    spec = SkillSpec(
        name="general-inspection",
        description=(
            "General manufacturing inspection baseline for additive manufacturing "
            "and assembly quality verification using telemetry ranges and NIST guidance."
        ),
        version="1.0.0",
        requires=[],
        risk_level=RiskLevel.L0,
        process_type=None,
        exemplar_id=None,
        threshold=None,
        sensor_conditions=[],
        rag_query=(
            "additive manufacturing extrusion flow rate quality monitoring "
            "and assembly inspection guidelines"
        ),
    )
    body = (
        "# General Inspection\n\n"
        "Baseline manufacturing inspection workflow applied across process types.\n\n"
        "## Procedure\n"
        "1. Query session sensor telemetry and compare readings against reference bounds "
        "from verified good sessions.\n"
        "2. Retrieve relevant NIST manufacturing quality guidelines for the inspection context.\n"
        "3. Combine findings with defect-specific visual skills when available.\n"
    )
    full_md = render_skill_md(spec, body)
    return Skill(
        skill_id=uuid4(),
        spec=spec,
        mcp_uri=skill_uri(spec.name),
        body_md=full_md,
        cp_score=cp_score(spec, full_md),
        created_at=created_at or datetime.now(UTC),
    )


# --- Manifest & seeding entry point -----------------------------------------


def manifest_path(settings: Settings) -> Path:
    """Return the path to storage/slice_manifest.json."""
    return settings.storage_dir / MANIFEST_FILENAME


def load_manifest(settings: Settings) -> dict[str, Any]:
    """Load and validate storage/slice_manifest.json."""
    path = manifest_path(settings)
    if not path.is_file():
        raise NotFoundError(f"Slice manifest not found: {path}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValidationError(f"Failed to parse slice manifest {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise ValidationError(f"Slice manifest must be a JSON object: {path}")
    return data


def _clear_generated_storage(storage_dir: Path) -> None:
    """Remove generated files under storage_dir while preserving datasets/ and docs/ caches."""
    storage_dir.mkdir(parents=True, exist_ok=True)
    for subdir in _GENERATED_STORAGE_SUBDIRS:
        target = storage_dir / subdir
        if target.exists():
            shutil.rmtree(target)
        target.mkdir(parents=True, exist_ok=True)
    m_path = storage_dir / MANIFEST_FILENAME
    m_path.unlink(missing_ok=True)


def _resolve_sources(
    sources: Sequence[DatasetSource | str] | None,
) -> list[DatasetSource]:
    if sources is None:
        return list(SOURCES.values())
    resolved: list[DatasetSource] = []
    for item in sources:
        if isinstance(item, str):
            source = SOURCES.get(item)
            if source is None:
                raise ValidationError(f"Unknown dataset source: {item!r}")
            resolved.append(source)
        else:
            resolved.append(item)
    return resolved


def seed(
    settings: Settings,
    repo: Repository,
    embedder: Embedder,
    sources: Sequence[DatasetSource | str] | None = None,
    docs_dir: Path | None = None,
) -> dict[str, int]:
    """Fetch, clean, sample, and load public datasets, docs, and base skill into PostgreSQL.

    Idempotent: resets all 7 database tables and generated storage artifacts while keeping
    downloaded caches under storage/datasets/ and storage/docs/.
    """
    active_sources = _resolve_sources(sources)
    datasets_root = settings.storage_dir / "datasets"
    datasets_root.mkdir(parents=True, exist_ok=True)

    staged_records: list[tuple[str, SliceRecord]] = []
    seen_assets: set[str] = set()
    for source in active_sources:
        cache_dir = datasets_root / source.name
        source.fetch(cache_dir)
        for rec in source.records(cache_dir):
            if rec.asset_code in seen_assets:
                raise ValidationError(f"Duplicate asset_code across sources: {rec.asset_code!r}")
            seen_assets.add(rec.asset_code)
            staged_records.append((source.name, rec))

    target_docs_dir = docs_dir if docs_dir is not None else settings.storage_dir / "docs"
    chunks = load_doc_chunks(target_docs_dir)

    # Prepare embeddings before resetting DB so failures do not leave partial state.
    embedded_chunks = [
        (chunk, embedder.embed_text(chunk.content_text, role="document")) for chunk in chunks
    ]
    now = datetime.now(UTC)
    base_skill = build_base_skill(created_at=now)
    base_skill_emb = embedder.embed_text(base_skill.spec.description, role="document")

    # Clean DB and generated storage directories (preserving datasets/ and docs/).
    repo.reset()
    _clear_generated_storage(settings.storage_dir)

    images_dir = settings.storage_dir / "images"
    manifest: dict[str, dict[str, Any]] = {}
    reading_count = 0

    for idx, (source_name, rec) in enumerate(staged_records):
        suffix = rec.image_path.suffix.lower() or ".png"
        image_filename = f"{rec.asset_code}{suffix}"
        _copy_file_atomic(rec.image_path, images_dir / image_filename)

        status = SessionStatus.GOOD if rec.role == SliceRole.REFERENCE else SessionStatus.PENDING
        created_at = now + timedelta(seconds=idx)
        session = InspectionSession(
            session_id=uuid4(),
            asset_code=rec.asset_code,
            process_type=rec.process_type,
            image_uri=storage_uri(f"images/{image_filename}"),
            status=status,
            created_at=created_at,
        )
        repo.create_session(session)

        if rec.flow_rate_pct is not None:
            repo.add_readings(
                [
                    SensorReading(
                        reading_id=uuid4(),
                        session_id=session.session_id,
                        ts=created_at,
                        bed_temp_c=None,
                        flow_rate_pct=rec.flow_rate_pct,
                        z_offset_mm=None,
                        spindle_amp=None,
                    )
                ]
            )
            reading_count += 1

        manifest[rec.asset_code] = {
            "truth": rec.truth.value,
            "role": rec.role.value,
            "defect_name": rec.defect_name,
            "source": source_name,
            "teaching_bbox": (
                rec.teaching_bbox.model_dump(mode="json")
                if rec.teaching_bbox is not None
                else None
            ),
        }

    if embedded_chunks:
        repo.add_chunks(embedded_chunks)

    repo.publish_skill(base_skill, base_skill_emb)
    skill_md_path = settings.storage_dir / "skills" / base_skill.spec.name / "SKILL.md"
    write_atomic(skill_md_path, base_skill.body_md.encode("utf-8"))

    write_atomic(
        manifest_path(settings),
        (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode("utf-8"),
    )

    counts = {
        "inspection_sessions": len(staged_records),
        "sensor_telemetry": reading_count,
        "fewshot_exemplars": 0,
        "anomaly_detections": 0,
        "rag_chunks": len(embedded_chunks),
        "skill_registry": 1,
        "action_audit_logs": 0,
    }
    logger.info("Seed completed: %s", counts)
    return counts
