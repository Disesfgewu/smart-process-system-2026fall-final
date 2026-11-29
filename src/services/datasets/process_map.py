"""ProcessDatasetMap: the single process_type <-> dataset category table.

The table lives in config/process_datasets.json. Importing a dataset sample names its
session's process_type with it; the online locate tool reads it backwards to find the
category whose reference pool the session is compared with.
Per dataset, a category maps to its explicit process name, else ``process_prefix + category``.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import cache
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field
from pydantic import ValidationError as PydanticValidationError

from src.core.errors import ValidationError


class _DatasetProcesses(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    process_prefix: str = Field(min_length=1)
    process_by_category: dict[str, str] = Field(default_factory=dict)


class _ProcessDatasetsFile(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    datasets: dict[str, _DatasetProcesses]


@dataclass(frozen=True, slots=True)
class DatasetCategory:
    dataset: str
    category: str


class ProcessDatasetMap:
    """Bidirectional process_type <-> (dataset, category) mapping."""

    def __init__(self, datasets: dict[str, _DatasetProcesses]) -> None:
        self._datasets = datasets
        self._explicit: dict[str, DatasetCategory] = {}
        for dataset, entry in datasets.items():
            for category, process in entry.process_by_category.items():
                if process in self._explicit or self._prefixed(process) is not None:
                    raise ValidationError(f"Ambiguous process_type in the mapping: {process!r}")
                self._explicit[process] = DatasetCategory(dataset, category)

    @classmethod
    def from_mapping(cls, raw: object) -> ProcessDatasetMap:
        try:
            return cls(_ProcessDatasetsFile.model_validate(raw).datasets)
        except PydanticValidationError as exc:
            raise ValidationError(f"Invalid process/dataset mapping: {exc}") from exc

    @classmethod
    def load(cls, path: Path) -> ProcessDatasetMap:
        return _load(Path(path).resolve())

    def _prefixed(self, process_type: str) -> DatasetCategory | None:
        for dataset, entry in self._datasets.items():
            category = process_type.removeprefix(entry.process_prefix)
            if category != process_type and category:
                return DatasetCategory(dataset, category)
        return None

    def process_type(self, dataset: str, category: str) -> str:
        """Process type of an imported sample of ``dataset``/``category``."""
        entry = self._datasets.get(dataset)
        if entry is None:
            raise ValidationError(f"No process mapping for dataset {dataset!r}")
        return entry.process_by_category.get(category, f"{entry.process_prefix}{category}")

    def category_of(self, process_type: str) -> DatasetCategory | None:
        """The dataset category a process_type maps to, or None when it maps to none."""
        return self._explicit.get(process_type) or self._prefixed(process_type)


@cache
def _load(path: Path) -> ProcessDatasetMap:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValidationError(f"Cannot read the process/dataset mapping {path}: {exc}") from exc
    return ProcessDatasetMap.from_mapping(raw)


__all__ = ["DatasetCategory", "ProcessDatasetMap"]
