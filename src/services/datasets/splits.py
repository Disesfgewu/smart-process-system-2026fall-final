"""Fixed, reproducible dev/holdout split of a dataset's test images and its JSON record."""

from __future__ import annotations

import json
import random
from collections import defaultdict
from collections.abc import Iterable, Sequence
from pathlib import Path

from src.core.config import write_atomic
from src.schemas.common import SampleLabel, SampleSplit, TrainRole
from src.schemas.dataset import SampleRecord
from src.services.datasets.base import ScannedSample, SourceSplit

SPLIT_SEED = 42
SPLIT_STRATEGY = (
    "test images stratified by (category, label, anomaly_kind); per stratum shuffled with "
    "random.Random(f'{seed}|{category}|{label}|{anomaly_kind}'); floor(n/2) to dev, rest to "
    "holdout; seed-slice images are never placed in dev; train stays train"
)


def assign_splits(
    samples: Iterable[ScannedSample],
    seed_hashes: frozenset[str],
    *,
    seed: int = SPLIT_SEED,
) -> dict[str, SampleSplit]:
    """Map sample_id -> split. Depends only on sample ids, hashes, and the seed."""
    result: dict[str, SampleSplit] = {}
    strata: dict[tuple[str, str, str], list[ScannedSample]] = defaultdict(list)
    for sample in samples:
        if sample.source_split is SourceSplit.TRAIN:
            result[sample.sample_id] = SampleSplit.TRAIN
        else:
            strata[(sample.category, sample.label.value, sample.anomaly_kind.value)].append(sample)

    for key in sorted(strata):
        members = sorted(strata[key], key=lambda s: s.sample_id)
        locked = [m for m in members if m.sha256 in seed_hashes]
        free = [m for m in members if m.sha256 not in seed_hashes]
        rng = random.Random(f"{seed}|{'|'.join(key)}")
        rng.shuffle(free)
        n_dev = min(len(members) // 2, len(free))
        for member in free[:n_dev]:
            result[member.sample_id] = SampleSplit.DEV
        for member in (*free[n_dev:], *locked):
            result[member.sample_id] = SampleSplit.HOLDOUT
    return result


CALIBRATION_SIZE = 20
MIN_REFERENCE_POOL = 40
TRAIN_ROLE_STRATEGY = (
    "train/good images per category sorted by sample_id and shuffled with "
    "random.Random(f'{seed}|train-role|{category}'); the first "
    "min(20, max(0, n - 40)) form the calibration set, the rest the reference pool "
    "(the pool always keeps at least 40, or every image when n <= 40)"
)


def assign_train_roles(
    records: Iterable[SampleRecord],
    *,
    seed: int = SPLIT_SEED,
) -> dict[str, TrainRole]:
    """Map each train/good sample_id to calibration or reference (disjoint, reproducible)."""
    by_category: dict[str, list[SampleRecord]] = defaultdict(list)
    for rec in records:
        if rec.split is SampleSplit.TRAIN and rec.label is SampleLabel.GOOD:
            by_category[rec.category].append(rec)
    roles: dict[str, TrainRole] = {}
    for category in sorted(by_category):
        members = sorted(by_category[category], key=lambda r: r.sample_id)
        random.Random(f"{seed}|train-role|{category}").shuffle(members)
        n_calibration = min(CALIBRATION_SIZE, max(0, len(members) - MIN_REFERENCE_POOL))
        for idx, rec in enumerate(members):
            roles[rec.sample_id] = (
                TrainRole.CALIBRATION if idx < n_calibration else TrainRole.REFERENCE
            )
    return roles


def render_split_file(
    dataset: str,
    records: Sequence[SampleRecord],
    *,
    seed: int = SPLIT_SEED,
) -> bytes:
    """Deterministic JSON bytes (no timestamps) describing the split."""
    counts: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for rec in records:
        counts[rec.split.value][f"{rec.category}/{rec.label.value}/{rec.anomaly_kind.value}"] += 1
    payload = {
        "dataset": dataset,
        "seed": seed,
        "strategy": SPLIT_STRATEGY,
        "total": len(records),
        "counts": {split: dict(sorted(c.items())) for split, c in sorted(counts.items())},
        "samples": [
            {
                "sample_id": rec.sample_id,
                "split": rec.split.value,
                "relative_path": rec.relative_path,
                "sha256": rec.sha256,
                "in_seed_slice": rec.in_seed_slice,
            }
            for rec in sorted(records, key=lambda r: r.sample_id)
        ],
    }
    return (json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=False) + "\n").encode()


def write_split_file(path: Path, content: bytes) -> bool:
    """Write content atomically unless the file already holds exactly these bytes."""
    if path.is_file() and path.read_bytes() == content:
        return False
    write_atomic(path, content)
    return True


__all__ = [
    "CALIBRATION_SIZE",
    "MIN_REFERENCE_POOL",
    "SPLIT_SEED",
    "SPLIT_STRATEGY",
    "TRAIN_ROLE_STRATEGY",
    "assign_splits",
    "assign_train_roles",
    "render_split_file",
    "write_split_file",
]
