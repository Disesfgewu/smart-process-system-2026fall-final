"""Dataset catalog value objects: sample records, dev/holdout splits, and summary counts."""

from __future__ import annotations

from pydantic import Field

from src.schemas.common import AnomalyKind, SampleLabel, SampleSplit, _FrozenModel

SAMPLE_ID_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9_.-]*$"
SHA256_PATTERN = r"^[0-9a-f]{64}$"


class SampleRecord(_FrozenModel):
    """One image of a local public dataset, identified by a stable, path-derived id."""

    sample_id: str = Field(pattern=SAMPLE_ID_PATTERN)
    dataset: str
    category: str
    split: SampleSplit
    label: SampleLabel
    anomaly_kind: AnomalyKind
    relative_path: str
    sha256: str = Field(pattern=SHA256_PATTERN)
    in_seed_slice: bool = False


class DatasetSummary(_FrozenModel):
    """Per-dataset counts by category, split, label, and anomaly kind."""

    name: str
    total: int
    categories: list[str]
    by_category: dict[str, int]
    by_split: dict[str, int]
    by_label: dict[str, int]
    by_anomaly_kind: dict[str, int]
    by_split_label: dict[str, dict[str, int]]
    in_seed_slice: int


class SamplePage(_FrozenModel):
    """One page of filtered catalog samples."""

    items: list[SampleRecord]
    total: int
    limit: int
    offset: int


__all__ = [
    "SAMPLE_ID_PATTERN",
    "AnomalyKind",
    "DatasetSummary",
    "SampleLabel",
    "SamplePage",
    "SampleRecord",
    "SampleSplit",
]
