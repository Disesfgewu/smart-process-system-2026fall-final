"""Dataset source interface, default sampling seed, and shared slice allocation."""

from __future__ import annotations

from pathlib import Path
from typing import Protocol

from src.core.errors import ValidationError
from src.schemas.inspection import SliceRecord

DEFAULT_SEED = 42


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
