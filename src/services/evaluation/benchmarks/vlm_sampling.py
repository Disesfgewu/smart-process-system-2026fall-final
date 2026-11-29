"""Deterministic, leak-free MVTec LOCO sampling for the VLM benchmark (one split per category)."""

from __future__ import annotations

import random
from collections.abc import Sequence
from pathlib import Path

from src.schemas.common import AnomalyKind, SampleLabel, SampleSplit
from src.schemas.dataset import SampleRecord
from src.services.datasets import MvtecLocoAdapter
from src.services.evaluation.benchmarks.base import (
    dedupe_by_content,
    deterministic_seed,
    loco_catalog,
    select_patchcore_references,
)
from src.services.evaluation.benchmarks.vlm_prompts import (
    CATEGORY_CHECKLISTS,
    DEFAULT_N_PER_CLASS,
    DEFAULT_SEED,
    PATCHCORE_NUM_REFERENCES,
    CategorySplit,
)


def validate_split_disjointness(split: CategorySplit) -> None:
    """Assert zero overlap in IDs, paths, or content hashes across refs and test groups."""
    ref_items = (split.good_exemplar, *split.patchcore_references)
    ref_ids = {item.sample_id for item in ref_items}
    ref_paths = {split.image_path(item).resolve() for item in ref_items}
    ref_hashes = {item.sha256 for item in ref_items}

    groups: tuple[tuple[str, tuple[SampleRecord, ...]], ...] = (
        ("test_good", split.test_good),
        ("test_logical", split.test_logical),
        ("test_structural", split.test_structural),
    )

    seen_test_ids: set[str] = set()
    seen_test_paths: set[Path] = set()
    seen_test_hashes: set[str] = set()

    for group_name, items in groups:
        for item in items:
            resolved = split.image_path(item).resolve()
            digest = item.sha256
            if item.sample_id in ref_ids or resolved in ref_paths or digest in ref_hashes:
                raise RuntimeError(
                    f"Data leakage in {split.category}: {group_name} sample "
                    f"{item.sample_id} overlaps train/good references"
                )
            if (
                item.sample_id in seen_test_ids
                or resolved in seen_test_paths
                or digest in seen_test_hashes
            ):
                raise RuntimeError(
                    f"Duplicate test sample detected in {split.category}: {item.sample_id}"
                )
            seen_test_ids.add(item.sample_id)
            seen_test_paths.add(resolved)
            seen_test_hashes.add(digest)


def _validate_split_args(category: str, n_per_class: int, n_patchcore_refs: int) -> None:
    if category not in CATEGORY_CHECKLISTS:
        raise ValueError(
            f"Unsupported category {category!r}; expected one of {tuple(CATEGORY_CHECKLISTS)}"
        )
    if n_per_class < 1:
        raise ValueError(f"n_per_class must be >= 1, got {n_per_class}")
    if n_patchcore_refs < 1:
        raise ValueError(f"n_patchcore_refs must be >= 1, got {n_patchcore_refs}")


def _seeded_sample(
    pool: Sequence[SampleRecord], seed: int, key: str, n: int
) -> tuple[SampleRecord, ...]:
    """Shuffle `pool` with a seed derived from (seed, key) and take the first `n` records."""
    rng = random.Random(deterministic_seed(seed, key))
    shuffled = list(pool)
    rng.shuffle(shuffled)
    return tuple(shuffled[:n])


def _allocate_anomaly_quota(
    category: str,
    n_per_class: int,
    n_logical_available: int,
    n_structural_available: int,
    warnings: list[str],
) -> tuple[int, int]:
    """Split the anomaly quota half logical / half structural, backfilling from the other pool.

    Appends shortfall warnings to `warnings`; raises ValueError when both pools together
    cannot fill `n_per_class`.
    """
    target_logical = n_per_class // 2
    target_structural = n_per_class - target_logical

    n_logical = min(n_logical_available, target_logical)
    n_structural = min(n_structural_available, target_structural)

    if n_logical < target_logical:
        warnings.append(
            f"{category}: test/logical_anomalies has {n_logical_available} image(s) "
            f"(< target {target_logical}); filling remaining anomaly quota from "
            "test/structural_anomalies"
        )
    if n_structural < target_structural:
        warnings.append(
            f"{category}: test/structural_anomalies has {n_structural_available} image(s) "
            f"(< target {target_structural}); filling remaining anomaly quota from "
            "test/logical_anomalies"
        )

    remaining = n_per_class - (n_logical + n_structural)
    extra_struct = min(n_structural_available - n_structural, remaining)
    n_structural += extra_struct
    remaining -= extra_struct
    extra_logic = min(n_logical_available - n_logical, remaining)
    n_logical += extra_logic
    remaining -= extra_logic
    if remaining > 0:
        raise ValueError(
            f"Category {category} has only {n_logical_available + n_structural_available} "
            f"anomalous test images total (requested n_per_class={n_per_class})"
        )
    return n_logical, n_structural


def _category_pools(
    datasets_root: Path, category: str
) -> tuple[list[SampleRecord], list[SampleRecord], list[SampleRecord], list[SampleRecord]]:
    """(train/good, test/good, logical, structural) pools of one category; test pools are
    deduplicated by content."""
    catalog = loco_catalog(datasets_root)
    records = catalog.filter(MvtecLocoAdapter.name, category=category)
    train_good_pool = [r for r in records if r.split is SampleSplit.TRAIN]
    test_records = [r for r in records if r.split is not SampleSplit.TRAIN]

    def _test_pool(kind: AnomalyKind) -> list[SampleRecord]:
        return dedupe_by_content([r for r in test_records if r.anomaly_kind is kind])

    test_good_pool = [r for r in _test_pool(AnomalyKind.NONE) if r.label is SampleLabel.GOOD]
    return (
        train_good_pool,
        test_good_pool,
        _test_pool(AnomalyKind.LOGICAL),
        _test_pool(AnomalyKind.STRUCTURAL),
    )


def _without_hashes(pool: list[SampleRecord], hashes: set[str]) -> list[SampleRecord]:
    return [x for x in pool if x.sha256 not in hashes]


def sample_category_split(
    datasets_root: Path,
    category: str,
    *,
    n_per_class: int = DEFAULT_N_PER_CLASS,
    seed: int = DEFAULT_SEED,
    n_patchcore_refs: int = PATCHCORE_NUM_REFERENCES,
) -> CategorySplit:
    """Deterministically draw train/good references and balanced test images for one category."""
    _validate_split_args(category, n_per_class, n_patchcore_refs)

    cat_dir = Path(datasets_root) / category
    if not cat_dir.is_dir():
        raise FileNotFoundError(f"MVTec LOCO category directory not found: {cat_dir}")

    train_good_pool, test_good_pool, logical_pool, structural_pool = _category_pools(
        Path(datasets_root), category
    )
    if not train_good_pool:
        raise ValueError(f"Category {category} has no images in train/good under {cat_dir}")
    if len(test_good_pool) < n_per_class:
        raise ValueError(
            f"Category {category} has only {len(test_good_pool)} test/good images "
            f"(requested n_per_class={n_per_class})"
        )

    warnings: list[str] = []

    patchcore_references = select_patchcore_references(
        train_good_pool, category, seed=seed, n_refs=n_patchcore_refs
    )
    if len(patchcore_references) < n_patchcore_refs:
        warnings.append(
            f"{category}: train/good has only {len(patchcore_references)} images "
            f"(< target {n_patchcore_refs} PatchCore references)"
        )
    good_exemplar = patchcore_references[0]

    ref_hashes = {item.sha256 for item in patchcore_references}
    test_good_clean = _without_hashes(test_good_pool, ref_hashes)
    logical_clean = _without_hashes(logical_pool, ref_hashes)
    structural_clean = _without_hashes(structural_pool, ref_hashes)

    if len(test_good_clean) < n_per_class:
        raise ValueError(
            f"Category {category} has only {len(test_good_clean)} disjoint test/good images "
            f"(requested {n_per_class})"
        )

    sampled_good = _seeded_sample(test_good_clean, seed, f"{category}:test_good", n_per_class)
    n_logical, n_structural = _allocate_anomaly_quota(
        category, n_per_class, len(logical_clean), len(structural_clean), warnings
    )

    split = CategorySplit(
        category=category,
        good_exemplar=good_exemplar,
        patchcore_references=patchcore_references,
        test_good=sampled_good,
        test_logical=_seeded_sample(logical_clean, seed, f"{category}:test_logical", n_logical),
        test_structural=_seeded_sample(
            structural_clean, seed, f"{category}:test_structural", n_structural
        ),
        dataset_root=Path(datasets_root),
        warnings=tuple(warnings),
    )
    validate_split_disjointness(split)
    return split
