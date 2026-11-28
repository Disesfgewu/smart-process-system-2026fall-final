"""Shared benchmark template, catalog helpers, PatchCore references, AUROC, and JSON output."""

from __future__ import annotations

import asyncio
import hashlib
import json
import math
import random
import time
from abc import ABC, abstractmethod
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from src.core.config import get_settings, write_atomic
from src.schemas.common import AnomalyKind
from src.schemas.dataset import SampleRecord
from src.services.datasets import DatasetCatalog, MvtecLocoAdapter

DEFAULT_DATASETS_DIR = Path("storage/datasets")
DEFAULT_RESULTS_DIR = Path("results")
MVTEC_LOCO_FULL_SUBDIR = "mvtec-loco-full"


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


def _ratio(num: int, den: int) -> float | None:
    return num / float(den) if den > 0 else None


@dataclass(frozen=True)
class ConfusionTally:
    """Confusion counts with per-anomaly-kind totals; the one metric core of every evaluation."""

    tp: int = 0
    fp: int = 0
    tn: int = 0
    fn: int = 0
    unparsed: int = 0
    n_by_kind: Counter[AnomalyKind] = field(default_factory=Counter)
    tp_by_kind: Counter[AnomalyKind] = field(default_factory=Counter)

    @property
    def n(self) -> int:
        return self.tp + self.fp + self.tn + self.fn

    @property
    def accuracy(self) -> float | None:
        return _ratio(self.tp + self.tn, self.n)

    def recall(self, kind: AnomalyKind) -> float | None:
        """Defect recall restricted to one anomaly kind (None when the kind is absent)."""
        return _ratio(self.tp_by_kind[kind], self.n_by_kind[kind])

    @property
    def defect_recall(self) -> float | None:
        return _ratio(self.tp, self.tp + self.fn)

    @property
    def good_specificity(self) -> float | None:
        return _ratio(self.tn, self.tn + self.fp)

    @property
    def good_false_alarm_rate(self) -> float | None:
        return _ratio(self.fp, self.tn + self.fp)

    @property
    def balanced_accuracy(self) -> float | None:
        """Mean of defect recall and good specificity over the classes present."""
        rates = [r for r in (self.defect_recall, self.good_specificity) if r is not None]
        return sum(rates) / len(rates) if rates else None


def tally_predictions(
    rows: Iterable[tuple[bool, bool | None, AnomalyKind]],
) -> ConfusionTally:
    """Tally (is_defect, predicted_defect, anomaly_kind) rows.

    ``predicted_defect is None`` means an unparsed answer: it is kept and counted as an
    error (FP for a good sample, FN for a defect), never dropped.
    """
    tp = fp = tn = fn = unparsed = 0
    n_by_kind: Counter[AnomalyKind] = Counter()
    tp_by_kind: Counter[AnomalyKind] = Counter()
    for is_defect, predicted, kind in rows:
        n_by_kind[kind] += 1
        if predicted is None:
            unparsed += 1
            predicted = not is_defect
        if is_defect and predicted:
            tp += 1
            tp_by_kind[kind] += 1
        elif is_defect:
            fn += 1
        elif predicted:
            fp += 1
        else:
            tn += 1
    return ConfusionTally(
        tp=tp,
        fp=fp,
        tn=tn,
        fn=fn,
        unparsed=unparsed,
        n_by_kind=n_by_kind,
        tp_by_kind=tp_by_kind,
    )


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


def loco_catalog(datasets_root: Path) -> DatasetCatalog:
    """DatasetCatalog over one MVTec LOCO copy rooted at datasets_root (no split file written)."""
    adapter = MvtecLocoAdapter(Path(datasets_root))
    return DatasetCatalog(get_settings(), {adapter.name: adapter}, record_splits=False)


def dedupe_by_content(records: Sequence[SampleRecord]) -> list[SampleRecord]:
    """Keep the first record of each distinct SHA-256 digest (catalog order)."""
    seen: set[str] = set()
    unique: list[SampleRecord] = []
    for rec in records:
        if rec.sha256 not in seen:
            seen.add(rec.sha256)
            unique.append(rec)
    return unique


def select_patchcore_references(
    train_good: Sequence[SampleRecord],
    category: str,
    *,
    seed: int,
    n_refs: int,
) -> tuple[SampleRecord, ...]:
    """Deterministically draw up to n_refs content-distinct train/good references."""
    pool = dedupe_by_content(train_good)
    rng = random.Random(deterministic_seed(seed, f"{category}:train_good"))
    rng.shuffle(pool)
    return tuple(pool[:n_refs])


def stratified_sample(
    records: Sequence[SampleRecord],
    n: int,
    *,
    seed: int,
    key: str,
) -> list[SampleRecord]:
    """Draw n records stratified by (label, anomaly_kind), reproducibly; sorted by sample_id.

    Quotas are proportional (largest remainder, ties by stratum name); when n covers every
    stratum each one keeps at least one sample.
    """
    ordered = sorted(records, key=lambda r: r.sample_id)
    if n >= len(ordered):
        return ordered
    strata: dict[tuple[str, str], list[SampleRecord]] = {}
    for rec in ordered:
        strata.setdefault((rec.label.value, rec.anomaly_kind.value), []).append(rec)
    keys = sorted(strata)
    rng = random.Random(deterministic_seed(seed, f"stratified:{key}"))
    for name in keys:
        rng.shuffle(strata[name])

    total = len(ordered)
    exact = {name: n * len(strata[name]) / total for name in keys}
    quota = {name: math.floor(exact[name]) for name in keys}
    by_remainder = sorted(keys, key=lambda name: (-(exact[name] - quota[name]), name))
    for name in by_remainder[: n - sum(quota.values())]:
        quota[name] += 1
    if n >= len(keys):
        for name in keys:
            if quota[name] == 0:
                donor = max(keys, key=lambda other: (quota[other], other))
                quota[donor] -= 1
                quota[name] = 1
    picked = [rec for name in keys for rec in strata[name][: quota[name]]]
    return sorted(picked, key=lambda r: r.sample_id)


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
