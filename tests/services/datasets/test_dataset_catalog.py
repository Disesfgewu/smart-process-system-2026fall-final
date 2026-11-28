"""DatasetCatalog / MvtecLocoAdapter tests over a fake on-disk MVTec LOCO tree."""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from pathlib import Path

import pytest

from src.core.errors import NotFoundError
from src.schemas.dataset import AnomalyKind, SampleLabel, SampleSplit
from src.services.datasets import (
    DatasetCatalog,
    ImageVariant,
    MvtecLocoAdapter,
    SourceSplit,
    assign_splits,
)
from src.services.datasets.base import resolve_inside
from tests.helpers import FAKE_LOCO_LAYOUT, build_fake_mvtec_loco, make_settings

SEED_FILES = (
    "splicing_connectors/train/good/000.png",
    "splicing_connectors/test/good/000.png",
    "splicing_connectors/test/good/001.png",
    "splicing_connectors/test/good/002.png",
    "splicing_connectors/test/logical_anomalies/003.png",
)
TOTAL = sum(
    n for splits in FAKE_LOCO_LAYOUT.values() for labels in splits.values() for n in labels.values()
)


def _catalog(tmp_path: Path, seed_files: tuple[str, ...] = SEED_FILES) -> DatasetCatalog:
    settings = make_settings(tmp_path)
    build_fake_mvtec_loco(settings.storage_dir, seed_files=seed_files)
    return DatasetCatalog(settings)


def test_adapter_scans_layout_labels_and_hashes(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    root = build_fake_mvtec_loco(settings.storage_dir)
    # Noise that must be ignored: non-image file, unknown label dir, helper dirs, symlink.
    (root / "splicing_connectors" / "test" / "good" / "notes.txt").write_text("x")
    (root / "splicing_connectors" / "test" / "weird").mkdir()
    (root / "splicing_connectors" / "test" / "weird" / "000.png").write_bytes(b"png")
    (root / "_tree_cache").mkdir()
    outside = tmp_path / "outside.png"
    outside.write_bytes(b"secret")
    (root / "pushpins" / "test" / "good" / "999.png").symlink_to(outside)

    adapter = MvtecLocoAdapter.from_settings(settings)
    samples = adapter.scan()

    assert len(samples) == TOTAL
    assert [s.sample_id for s in samples] == sorted(s.sample_id for s in samples)
    assert len({s.sample_id for s in samples}) == TOTAL
    by_id = {s.sample_id: s for s in samples}

    good = by_id["splicing_connectors-test-good-000"]
    assert good.label is SampleLabel.GOOD and good.anomaly_kind is AnomalyKind.NONE
    assert good.source_split is SourceSplit.TEST
    assert good.relative_path == "splicing_connectors/test/good/000.png"
    assert good.sha256 == hashlib.sha256((root / good.relative_path).read_bytes()).hexdigest()

    logical = by_id["splicing_connectors-test-logical_anomalies-000"]
    assert (logical.label, logical.anomaly_kind) == (SampleLabel.DEFECT, AnomalyKind.LOGICAL)
    structural = by_id["pushpins-test-structural_anomalies-001"]
    assert (structural.label, structural.anomaly_kind) == (
        SampleLabel.DEFECT,
        AnomalyKind.STRUCTURAL,
    )
    assert by_id["pushpins-train-good-000"].source_split is SourceSplit.TRAIN
    assert not any(
        s.anomaly_kind is AnomalyKind.LOGICAL for s in samples if s.category == "pushpins"
    )
    assert "pushpins-test-good-999" not in by_id
    assert not any("weird" in s.sample_id for s in samples)

    # Same tree scanned again yields identical records.
    assert adapter.scan() == samples
    # Seed overlap needs a manifest naming the seed source; none was written here.
    assert adapter.seed_slice_hashes() == frozenset()


def test_split_is_reproducible_stratified_and_disjoint(tmp_path: Path) -> None:
    catalog = _catalog(tmp_path)
    records = catalog.records("mvtec-loco")
    assert len(records) == TOTAL

    dev = {r.sample_id for r in records if r.split is SampleSplit.DEV}
    holdout = {r.sample_id for r in records if r.split is SampleSplit.HOLDOUT}
    train = {r.sample_id for r in records if r.split is SampleSplit.TRAIN}
    assert dev.isdisjoint(holdout)
    assert train == {r.sample_id for r in records if "-train-" in r.sample_id}
    assert dev | holdout == {r.sample_id for r in records if "-test-" in r.sample_id}

    # Stratified 50/50: each (category, label, anomaly_kind) stratum puts floor(n/2) in dev.
    strata = Counter(
        (r.category, r.label, r.anomaly_kind) for r in records if r.sample_id in dev | holdout
    )
    dev_strata = Counter(
        (r.category, r.label, r.anomaly_kind) for r in records if r.sample_id in dev
    )
    for key, n in strata.items():
        assert dev_strata[key] == n // 2, key

    # Reproducible: a fresh catalog over the same files gives the same split and file bytes.
    split_file = catalog.split_file("mvtec-loco")
    first_bytes = split_file.read_bytes()
    again = DatasetCatalog(make_settings(tmp_path))
    assert [(r.sample_id, r.split) for r in again.records("mvtec-loco")] == [
        (r.sample_id, r.split) for r in records
    ]
    assert split_file.read_bytes() == first_bytes
    payload = json.loads(first_bytes)
    assert payload["seed"] == 42 and payload["total"] == TOTAL
    assert {s["sample_id"]: s["split"] for s in payload["samples"]} == {
        r.sample_id: r.split.value for r in records
    }


def test_seed_slice_samples_marked_and_never_in_dev(tmp_path: Path) -> None:
    catalog = _catalog(tmp_path)
    records = catalog.records("mvtec-loco")
    seeded = {r.relative_path: r for r in records if r.in_seed_slice}
    assert set(seeded) == set(SEED_FILES)
    assert all(r.split is not SampleSplit.DEV for r in seeded.values())
    assert seeded["splicing_connectors/train/good/000.png"].split is SampleSplit.TRAIN
    assert seeded["splicing_connectors/test/good/000.png"].split is SampleSplit.HOLDOUT
    # The good stratum keeps floor(n/2) dev samples even with three seed samples locked out.
    good_dev = [
        r
        for r in records
        if r.category == "splicing_connectors"
        and r.label is SampleLabel.GOOD
        and r.split is SampleSplit.DEV
    ]
    assert len(good_dev) == 10 // 2
    assert catalog.summary("mvtec-loco").in_seed_slice == len(SEED_FILES)


def test_assign_splits_never_puts_locked_samples_in_dev(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    build_fake_mvtec_loco(settings.storage_dir)
    samples = MvtecLocoAdapter.from_settings(settings).scan()
    pushpin_defects = [
        s for s in samples if s.category == "pushpins" and s.label is SampleLabel.DEFECT
    ]
    locked = frozenset(s.sha256 for s in pushpin_defects[:3])  # 3 of 4 locked
    splits = assign_splits(samples, locked)
    assert [splits[s.sample_id] for s in pushpin_defects[:3]] == [SampleSplit.HOLDOUT] * 3
    assert splits[pushpin_defects[3].sample_id] is SampleSplit.DEV
    assert assign_splits(samples, locked) == splits
    assert assign_splits(samples, locked, seed=7) != assign_splits(samples, locked, seed=42)


def test_summary_filter_and_image_paths(tmp_path: Path) -> None:
    catalog = _catalog(tmp_path)
    summary = catalog.summary("mvtec-loco")
    assert summary.total == TOTAL
    assert summary.by_category == {"pushpins": 15, "splicing_connectors": 25}
    assert summary.by_label == {"defect": 15, "good": 25}
    assert summary.by_anomaly_kind == {"logical": 6, "none": 25, "structural": 9}
    assert summary.by_split["train"] == 7
    assert summary.by_split["dev"] + summary.by_split["holdout"] == TOTAL - 7
    for split in ("dev", "holdout"):
        assert summary.by_split_label[split]["good"] > 0
        assert summary.by_split_label[split]["defect"] > 0

    logical_dev = catalog.filter(
        "mvtec-loco", split=SampleSplit.DEV, anomaly_kind=AnomalyKind.LOGICAL
    )
    assert len(logical_dev) == 3
    assert all(r.category == "splicing_connectors" for r in logical_dev)
    assert catalog.filter("mvtec-loco", category="pushpins", label=SampleLabel.GOOD)

    root = catalog.adapter("mvtec-loco").root
    original = catalog.image_path("mvtec-loco", "pushpins-test-good-000")
    assert original == (root / "pushpins/test/good/000.png").resolve()
    # Without a resized copy the thumbnail falls back to the original.
    assert (
        catalog.image_path("mvtec-loco", "pushpins-test-good-000", ImageVariant.THUMB) == original
    )
    thumb = root / "pushpins" / "resized_512" / "test" / "good" / "000.png"
    thumb.parent.mkdir(parents=True)
    thumb.write_bytes(b"small")
    assert (
        catalog.image_path("mvtec-loco", "pushpins-test-good-000", ImageVariant.THUMB)
        == thumb.resolve()
    )

    with pytest.raises(NotFoundError):
        catalog.get("mvtec-loco", "nope")
    with pytest.raises(NotFoundError):
        catalog.summary("tl-caxton")
    assert resolve_inside(root, "../outside.png") is None
    assert resolve_inside(root, "pushpins/test/good/../../../../x.png") is None
    assert resolve_inside(root, "/etc/passwd") is None


def test_missing_dataset_root_is_empty_and_writes_nothing(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    catalog = DatasetCatalog(settings)
    assert catalog.summary("mvtec-loco").total == 0
    assert not catalog.split_file("mvtec-loco").exists()
