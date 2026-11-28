"""Shared benchmark base template, dataset scanning, AUROC, hashing, and JSON output."""

from __future__ import annotations

import asyncio
import hashlib
import json
import math
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from src.core.config import write_atomic
from src.schemas.common import BBox
from src.services.seeding._io import _list_image_files

DEFAULT_DATASETS_DIR = Path("storage/datasets")
DEFAULT_RESULTS_DIR = Path("results")
MVTEC_LOCO_FULL_SUBDIR = "mvtec-loco-full"


@dataclass(frozen=True)
class SampleItem:
    """Single dataset image item shared across vision and VLM benchmarks."""

    sample_id: str
    image_path: Path
    is_anomalous: bool
    bbox: BBox | None = None
    flow_rate: float | None = None


def sha256_file(path: Path) -> str:
    """Return the hex SHA-256 digest of a file's raw bytes."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def deterministic_seed(base: int, key: str) -> int:
    """Derive a reproducible integer seed from a base seed and string key."""
    digest = hashlib.sha256(f"{base}:{key}".encode()).digest()
    return int.from_bytes(digest[:8], "big")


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


def write_benchmark_json(output_path: Path, payload: dict[str, Any]) -> None:
    """Atomically write formatted UTF-8 JSON benchmark results to output_path."""
    write_atomic(
        output_path,
        (json.dumps(payload, indent=2, ensure_ascii=False) + "\n").encode("utf-8"),
    )


def resolve_loco_split_dir(category_dir: Path, rel_dir: str) -> Path:
    """Prefer resized_512/<rel_dir> when populated, else fall back to <rel_dir>."""
    resized = category_dir / "resized_512" / rel_dir
    if _list_image_files(resized):
        return resized
    return category_dir / rel_dir


def scan_loco_split_items(
    category: str,
    category_dir: Path,
    rel_dir: str,
    *,
    is_anomalous: bool,
) -> list[SampleItem]:
    """Scan and content-deduplicate images in an MVTec LOCO split directory."""
    split_dir = resolve_loco_split_dir(category_dir, rel_dir)
    seen_hashes: set[str] = set()
    items: list[SampleItem] = []
    for img_path in _list_image_files(split_dir):
        digest = sha256_file(img_path)
        if digest in seen_hashes:
            continue
        seen_hashes.add(digest)
        items.append(
            SampleItem(
                sample_id=f"{category}:{rel_dir}:{img_path.stem}",
                image_path=img_path.resolve(),
                is_anomalous=is_anomalous,
            )
        )
    return items


class Benchmark[TLoaded, TRaw](ABC):
    """Template method base fixing benchmark flow: load -> score -> aggregate -> report -> write.

    ``report`` runs before ``write`` so the summary reaches stdout even if writing fails.
    """

    @property
    def output_path(self) -> Path | None:
        return None

    def before_run(self) -> None:
        verify_auroc_self_check()

    @abstractmethod
    def load(self) -> TLoaded:
        """Load and validate datasets or splits."""

    @abstractmethod
    def score(self, loaded: TLoaded) -> TRaw:
        """Execute scoring methods against the loaded data."""

    @abstractmethod
    def aggregate(self, loaded: TLoaded, scored: TRaw, elapsed_sec: float) -> dict[str, Any]:
        """Aggregate metrics and assemble the final JSON-serializable payload."""

    def report(self, payload: dict[str, Any]) -> None:
        """Print the human-readable summary (default: nothing)."""
        return None

    def write(self, payload: dict[str, Any]) -> None:
        if self.output_path is not None:
            write_benchmark_json(self.output_path, payload)

    def run(self) -> dict[str, Any]:
        """Run the fixed benchmark pipeline: load -> score -> aggregate -> report -> write."""
        self.before_run()
        t0 = time.perf_counter()
        loaded = self.load()
        scored = self.score(loaded)
        payload = self.aggregate(loaded, scored, time.perf_counter() - t0)
        self.report(payload)
        self.write(payload)
        return payload


class AsyncBenchmark[TLoaded, TRaw](Benchmark[TLoaded, TRaw]):
    """Async Template Method benchmark: load -> await score -> aggregate -> report -> write."""

    @abstractmethod
    async def score(self, loaded: TLoaded) -> TRaw:  # type: ignore[override]
        """Asynchronously score the loaded splits."""

    async def arun(self) -> dict[str, Any]:
        """Run the fixed async benchmark pipeline: load -> score -> aggregate -> report -> write."""
        self.before_run()
        t0 = time.perf_counter()
        loaded = self.load()
        scored = await self.score(loaded)
        payload = self.aggregate(loaded, scored, time.perf_counter() - t0)
        self.report(payload)
        self.write(payload)
        return payload

    def run(self) -> dict[str, Any]:
        return asyncio.run(self.arun())
