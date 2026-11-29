"""process_type <-> dataset category mapping (config/process_datasets.json)."""

from __future__ import annotations

from pathlib import Path

import pytest

from src.core.config import Settings
from src.core.errors import ValidationError
from src.services.datasets import DatasetCatalog, DatasetCategory, ProcessDatasetMap
from tests.helpers import build_fake_mvtec_loco, make_settings

LOCO = {
    "datasets": {
        "mvtec-loco": {
            "process_prefix": "assembly-",
            "process_by_category": {"splicing_connectors": "assembly"},
        }
    }
}


def test_the_shipped_mapping_keeps_the_import_naming_rule() -> None:
    mapping = ProcessDatasetMap.load(Settings(_env_file=None).process_datasets_file)
    assert mapping.process_type("mvtec-loco", "splicing_connectors") == "assembly"
    assert mapping.process_type("mvtec-loco", "pushpins") == "assembly-pushpins"
    assert mapping.category_of("assembly") == DatasetCategory("mvtec-loco", "splicing_connectors")
    assert mapping.category_of("assembly-pushpins") == DatasetCategory("mvtec-loco", "pushpins")


@pytest.mark.parametrize("process_type", ["am", "assembly-", "machining", ""])
def test_unmapped_processes_map_to_no_category(process_type: str) -> None:
    assert ProcessDatasetMap.from_mapping(LOCO).category_of(process_type) is None


def test_every_imported_category_maps_back_to_itself() -> None:
    mapping = ProcessDatasetMap.from_mapping(LOCO)
    for category in ("splicing_connectors", "pushpins", "breakfast_box"):
        process = mapping.process_type("mvtec-loco", category)
        assert mapping.category_of(process) == DatasetCategory("mvtec-loco", category)


def test_invalid_or_ambiguous_mappings_are_rejected(tmp_path: Path) -> None:
    with pytest.raises(ValidationError, match="Invalid"):
        ProcessDatasetMap.from_mapping({"datasets": {"d": {"process_prefix": ""}}})
    clash = {
        "datasets": {
            "a": {"process_prefix": "a-", "process_by_category": {"x": "shared"}},
            "b": {"process_prefix": "b-", "process_by_category": {"y": "shared"}},
        }
    }
    with pytest.raises(ValidationError, match="Ambiguous"):
        ProcessDatasetMap.from_mapping(clash)
    with pytest.raises(ValidationError, match="No process mapping"):
        ProcessDatasetMap.from_mapping(LOCO).process_type("other", "x")
    with pytest.raises(ValidationError, match="Cannot read"):
        ProcessDatasetMap.load(tmp_path / "missing.json")


def test_catalog_names_imports_and_resolves_processes_from_the_mapping(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    build_fake_mvtec_loco(settings.storage_dir)
    renamed = ProcessDatasetMap.from_mapping(
        {"datasets": {"mvtec-loco": {"process_prefix": "line-", "process_by_category": {}}}}
    )
    catalog = DatasetCatalog(settings, processes=renamed)
    record = next(r for r in catalog.records("mvtec-loco") if r.category == "pushpins")
    assert catalog.process_type(record) == "line-pushpins"
    assert catalog.category_of("line-pushpins") == DatasetCategory("mvtec-loco", "pushpins")
    assert catalog.category_of("assembly") is None
    unknown = ProcessDatasetMap.from_mapping(
        {"datasets": {"not-catalogued": {"process_prefix": "x-"}}}
    )
    assert DatasetCatalog(settings, processes=unknown).category_of("x-a") is None
