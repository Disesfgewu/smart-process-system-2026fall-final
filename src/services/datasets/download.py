"""MVTec LOCO download from the Hugging Face mirror into storage/datasets/mvtec-loco-full/<cat>.

The single download path for the full local copy: ``evoskill fetch-dataset`` and the vision
benchmarks both call ``ensure_mvtec_loco_category``. Each file is fetched once (a non-empty
local file is never re-downloaded), with retries, under a total byte cap; directory listings
are cached under ``<cat>/_tree_cache``. ``materialize_resized`` writes the 512px thumbnail the
catalog serves as ``ImageVariant.THUMB`` (same preprocessing as the seed slice).
"""

from __future__ import annotations

import hashlib
import itertools
import json
import logging
import random
import shutil
import time
from collections.abc import Callable, Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

import numpy as np
from PIL import Image

from src.core.config import write_atomic
from src.services.datasets.base import list_images
from src.services.datasets.mvtec_loco import LABEL_DIRS, MVTEC_LOCO_FULL_DIRNAME, THUMB_DIRNAME
from src.services.seeding._io import (
    _download_file,
    _fetch_json,
    _http_client,
    _list_image_files,
    _safe_cache_dest,
    _save_png_atomic,
    _scaled_dimensions,
)
from src.services.seeding.sources import MVTEC_LOCO_MAX_LONG_SIDE
from src.services.vision.base import IMAGE_SUFFIXES

logger = logging.getLogger(__name__)

MVTEC_TREE_API_BASE = "https://huggingface.co/api/datasets/Rafa612/mvtec_loco/tree/main"
MVTEC_RESOLVE_BASE = "https://huggingface.co/datasets/Rafa612/mvtec_loco/resolve/main"
# The five LOCO categories on the mirror.
MVTEC_LOCO_CATEGORIES: tuple[str, ...] = (
    "breakfast_box",
    "juice_bottle",
    "pushpins",
    "screw_bag",
    "splicing_connectors",
)
MVTEC_ANOMALY_TYPES: tuple[str, ...] = tuple(
    name for name in LABEL_DIRS if name != "good"
)
MVTEC_TRAIN_REF_POOL_SIZE = 60
MVTEC_EXEMPLAR_POOL_SIZE = 15
MAX_TOTAL_DOWNLOAD_BYTES = 1_800_000_000
# Seed of the ground-truth mask subset (defect exemplar candidates) fetched per anomaly type.
EXEMPLAR_SEED = 2026
DEFAULT_DOWNLOAD_TIMEOUT = 60.0


def slice_seed(base: int, key: str) -> int:
    digest = hashlib.sha256(key.encode("utf-8")).digest()
    return base + (int.from_bytes(digest[:4], "big") % 100_000)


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


def ensure_mvtec_loco_category(
    datasets_dir: Path,
    category: str,
    anomaly_types: Sequence[str],
    *,
    allow_download: bool,
    timeout: float,
    budget_tracker: dict[str, int],
) -> Path:
    """Download/cache required MVTec LOCO splits inside storage/datasets/mvtec-loco-full/<cat>.

    train/good is thinned to ``MVTEC_TRAIN_REF_POOL_SIZE`` evenly spaced images; test/good and
    every requested anomaly type are fetched in full, plus the ground-truth masks of a seeded
    subset per anomaly type (the benchmarks' defect exemplar candidates).
    """
    cat_dir = datasets_dir / MVTEC_LOCO_FULL_DIRNAME / category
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
        exemplar_stems_by_type[anom_type] = _exemplar_stems(category, anom_type, entries)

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
        ground_truth = _missing_ground_truth(
            category,
            cat_dir,
            anom_type,
            exemplar_stems_by_type[anom_type],
            allow_download=allow_download,
            timeout=timeout,
        )
        for e in itertools.chain(entries, ground_truth):
            _enqueue(e)

    _download_planned(
        category,
        cat_dir,
        planned_files,
        allow_download=allow_download,
        timeout=timeout,
        budget_tracker=budget_tracker,
    )
    return cat_dir


def _exemplar_stems(category: str, anom_type: str, entries: list[dict[str, Any]]) -> list[str]:
    """Seeded shuffle of an anomaly type's image stems: its exemplar mask candidates."""
    rng = random.Random(slice_seed(EXEMPLAR_SEED, f"{category}:{anom_type}"))
    stems = [PurePosixPath(e["path"]).stem for e in entries]
    rng.shuffle(stems)
    return stems[: MVTEC_EXEMPLAR_POOL_SIZE + 5]


def _missing_ground_truth(
    category: str,
    cat_dir: Path,
    anom_type: str,
    stems: Sequence[str],
    *,
    allow_download: bool,
    timeout: float,
) -> Iterator[dict[str, Any]]:
    """Remote ground-truth mask entries of every stem without a local mask yet."""
    for stem in stems:
        gt_subpath = f"ground_truth/{anom_type}/{stem}"
        if _list_image_files(_safe_cache_dest(cat_dir, gt_subpath)):
            continue
        yield from _list_hf_tree_cached(
            category, gt_subpath, cat_dir, allow_download=allow_download, timeout=timeout
        )


def _download_planned(
    category: str,
    cat_dir: Path,
    planned_files: list[tuple[str, Path, int]],
    *,
    allow_download: bool,
    timeout: float,
    budget_tracker: dict[str, int],
) -> None:
    """Fetch the planned (remote path, destination, size) files under the total byte cap."""
    if not planned_files:
        return
    planned_bytes = sum(sz for _, _, sz in planned_files)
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


def materialize_resized(src_path: Path, resized_path: Path) -> tuple[int, int]:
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


@dataclass(frozen=True)
class FetchSummary:
    category: str
    directory: Path
    counts: dict[str, int]
    thumbnails: int


def fetch_mvtec_loco_category(
    datasets_dir: Path,
    category: str,
    anomaly_types: Sequence[str] = MVTEC_ANOMALY_TYPES,
    *,
    timeout: float = DEFAULT_DOWNLOAD_TIMEOUT,
    budget_tracker: dict[str, int] | None = None,
    on_progress: Callable[[str], None] | None = None,
) -> FetchSummary:
    """Download one category (idempotent) and write the catalog's 512px thumbnails."""
    cat_dir = ensure_mvtec_loco_category(
        datasets_dir,
        category,
        anomaly_types,
        allow_download=True,
        timeout=timeout,
        budget_tracker=budget_tracker if budget_tracker is not None else {"bytes": 0},
    )
    counts: dict[str, int] = {}
    thumbnails = 0
    for split_label in ("train/good", "test/good", *(f"test/{a}" for a in anomaly_types)):
        images = list_images(cat_dir / split_label)
        counts[split_label] = len(images)
        for image in images:
            materialize_resized(image, cat_dir / THUMB_DIRNAME / split_label / f"{image.stem}.png")
            thumbnails += 1
        if on_progress is not None:
            on_progress(f"{category}/{split_label}: {len(images)} images")
    return FetchSummary(category=category, directory=cat_dir, counts=counts, thumbnails=thumbnails)


__all__ = [
    "DEFAULT_DOWNLOAD_TIMEOUT",
    "EXEMPLAR_SEED",
    "MAX_TOTAL_DOWNLOAD_BYTES",
    "MVTEC_ANOMALY_TYPES",
    "MVTEC_EXEMPLAR_POOL_SIZE",
    "MVTEC_LOCO_CATEGORIES",
    "MVTEC_RESOLVE_BASE",
    "MVTEC_TRAIN_REF_POOL_SIZE",
    "MVTEC_TREE_API_BASE",
    "FetchSummary",
    "ensure_mvtec_loco_category",
    "fetch_mvtec_loco_category",
    "materialize_resized",
    "slice_seed",
]
