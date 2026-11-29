"""DatasetCatalog: name -> DatasetAdapter registry with cached, split sample records."""

from __future__ import annotations

import threading
from collections import Counter, defaultdict
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from src.core.config import Settings
from src.core.errors import NotFoundError
from src.schemas.common import AnomalyKind, SampleLabel, SampleSplit, TrainRole
from src.schemas.dataset import DatasetSummary, SampleRecord
from src.services.datasets.base import DatasetAdapter, ImageVariant
from src.services.datasets.mvtec_loco import MvtecLocoAdapter
from src.services.datasets.process_map import DatasetCategory, ProcessDatasetMap
from src.services.datasets.splits import (
    assign_splits,
    assign_train_roles,
    render_split_file,
    write_split_file,
)

AdapterFactory = Callable[[Settings], DatasetAdapter]

# Registry: dataset name -> adapter factory. TL-Caxton is intentionally not catalogued.
ADAPTER_FACTORIES: dict[str, AdapterFactory] = {
    MvtecLocoAdapter.name: MvtecLocoAdapter.from_settings,
}


@dataclass(frozen=True, slots=True)
class _Loaded:
    records: tuple[SampleRecord, ...]
    by_id: Mapping[str, SampleRecord]
    train_roles: Mapping[str, TrainRole]


class DatasetCatalog:
    """Scans each registered dataset once, assigns the fixed split, and records it on disk."""

    def __init__(
        self,
        settings: Settings,
        adapters: Mapping[str, DatasetAdapter] | None = None,
        *,
        record_splits: bool = True,
        processes: ProcessDatasetMap | None = None,
    ) -> None:
        self._settings = settings
        self._record_splits = record_splits
        self._processes = (
            processes
            if processes is not None
            else ProcessDatasetMap.load(settings.process_datasets_file)
        )
        self._adapters: dict[str, DatasetAdapter] = (
            dict(adapters)
            if adapters is not None
            else {name: factory(settings) for name, factory in ADAPTER_FACTORIES.items()}
        )
        self._cache: dict[str, _Loaded] = {}
        self._lock = threading.Lock()

    def names(self) -> list[str]:
        return sorted(self._adapters)

    def adapter(self, name: str) -> DatasetAdapter:
        adapter = self._adapters.get(name)
        if adapter is None:
            raise NotFoundError(f"Unknown dataset: {name!r}")
        return adapter

    def split_file(self, name: str) -> Path:
        return self._settings.dataset_splits_dir / f"{name}.json"

    def _load(self, name: str) -> _Loaded:
        adapter = self.adapter(name)
        with self._lock:
            cached = self._cache.get(name)
            if cached is not None:
                return cached
            scanned = adapter.scan()
            seed_hashes = adapter.seed_slice_hashes()
            splits = assign_splits(scanned, seed_hashes)
            records = tuple(
                SampleRecord(
                    sample_id=s.sample_id,
                    dataset=name,
                    category=s.category,
                    split=splits[s.sample_id],
                    label=s.label,
                    anomaly_kind=s.anomaly_kind,
                    relative_path=s.relative_path,
                    sha256=s.sha256,
                    in_seed_slice=s.sha256 in seed_hashes,
                )
                for s in scanned
            )
            if records and self._record_splits:
                write_split_file(self.split_file(name), render_split_file(name, records))
            loaded = _Loaded(
                records=records,
                by_id={r.sample_id: r for r in records},
                train_roles=assign_train_roles(records),
            )
            self._cache[name] = loaded
            return loaded

    def refresh(self, name: str | None = None) -> None:
        """Drop cached scans so the next access rescans the file system."""
        with self._lock:
            if name is None:
                self._cache.clear()
            else:
                self._cache.pop(name, None)

    def records(self, name: str) -> tuple[SampleRecord, ...]:
        return self._load(name).records

    def get(self, name: str, sample_id: str) -> SampleRecord:
        record = self._load(name).by_id.get(sample_id)
        if record is None:
            raise NotFoundError(f"Sample not found in {name!r}: {sample_id!r}")
        return record

    def train_good(self, name: str, category: str, role: TrainRole) -> tuple[SampleRecord, ...]:
        """The category's train/good images in one role (calibration set or reference pool).

        PatchCore and nearest-neighbour references come only from the reference pool; the
        calibration set is scored only to calibrate the VLM threshold.
        """
        loaded = self._load(name)
        return tuple(
            r
            for r in loaded.records
            if r.category == category and loaded.train_roles.get(r.sample_id) is role
        )

    def filter(
        self,
        name: str,
        *,
        category: str | None = None,
        split: SampleSplit | None = None,
        label: SampleLabel | None = None,
        anomaly_kind: AnomalyKind | None = None,
    ) -> list[SampleRecord]:
        return [
            rec
            for rec in self.records(name)
            if (category is None or rec.category == category)
            and (split is None or rec.split == split)
            and (label is None or rec.label == label)
            and (anomaly_kind is None or rec.anomaly_kind == anomaly_kind)
        ]

    def summary(self, name: str) -> DatasetSummary:
        records = self.records(name)
        by_split_label: dict[str, Counter[str]] = defaultdict(Counter)
        for rec in records:
            by_split_label[rec.split.value][rec.label.value] += 1
        return DatasetSummary(
            name=name,
            total=len(records),
            categories=sorted({r.category for r in records}),
            by_category=dict(sorted(Counter(r.category for r in records).items())),
            by_split=dict(sorted(Counter(r.split.value for r in records).items())),
            by_label=dict(sorted(Counter(r.label.value for r in records).items())),
            by_anomaly_kind=dict(sorted(Counter(r.anomaly_kind.value for r in records).items())),
            by_split_label={k: dict(sorted(v.items())) for k, v in sorted(by_split_label.items())},
            in_seed_slice=sum(1 for r in records if r.in_seed_slice),
        )

    def summaries(self) -> list[DatasetSummary]:
        return [self.summary(name) for name in self.names()]

    def image_path(
        self,
        name: str,
        sample_id: str,
        variant: ImageVariant = ImageVariant.ORIGINAL,
    ) -> Path:
        record = self.get(name, sample_id)
        return self.adapter(name).image_path(record.relative_path, variant)

    def process_type(self, record: SampleRecord) -> str:
        """Inspection process_type used when this sample is imported."""
        return self._processes.process_type(record.dataset, record.category)

    def category_of(self, process_type: str) -> DatasetCategory | None:
        """The catalogued dataset category a process_type maps to, or None."""
        found = self._processes.category_of(process_type)
        if found is None or found.dataset not in self._adapters:
            return None
        return found


__all__ = ["ADAPTER_FACTORIES", "AdapterFactory", "DatasetCatalog"]
