"""Adding LOCO categories leaves every existing split and train role unchanged; fetch thumbnails."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from PIL import Image

from src.schemas.common import SampleSplit, TrainRole
from src.services.datasets import DatasetCatalog, ImageVariant
from src.services.datasets import download as download_module
from src.services.datasets.download import (
    MVTEC_ANOMALY_TYPES,
    MVTEC_LOCO_CATEGORIES,
    fetch_mvtec_loco_category,
)
from tests import helpers
from tests.helpers import build_fake_mvtec_loco, make_settings


def _roles(catalog: DatasetCatalog, category: str) -> dict[str, TrainRole]:
    return {
        r.sample_id: role
        for role in TrainRole
        for r in catalog.train_good("mvtec-loco", category, role)
    }


def test_new_categories_do_not_move_any_existing_sample(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(helpers.FAKE_LOCO_LAYOUT["splicing_connectors"], "train", {"good": 60})
    settings = make_settings(tmp_path)
    root = build_fake_mvtec_loco(settings.storage_dir)
    before = DatasetCatalog(settings)
    old_records = {r.sample_id: r for r in before.records("mvtec-loco")}
    old_roles = {c: _roles(before, c) for c in ("splicing_connectors", "pushpins")}
    old_file = json.loads(before.split_file("mvtec-loco").read_text(encoding="utf-8"))

    for label, count in (("good", 9), ("logical_anomalies", 5), ("structural_anomalies", 4)):
        for idx in range(count):
            dest = root / "breakfast_box" / "test" / label / f"{idx:03d}.png"
            dest.parent.mkdir(parents=True, exist_ok=True)
            Image.new("RGB", (9, 7), (idx * 20, 200, len(label))).save(dest)
    for idx in range(45):
        dest = root / "breakfast_box" / "train" / "good" / f"{idx:03d}.png"
        dest.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (9, 7), (idx, 3, 99)).save(dest)

    after = DatasetCatalog(settings)
    records = {r.sample_id: r for r in after.records("mvtec-loco")}
    assert {sid: records[sid] for sid in old_records} == old_records  # split, sha, path
    for category, roles in old_roles.items():
        assert _roles(after, category) == roles
    new = [r for r in records.values() if r.category == "breakfast_box"]
    assert len(new) == 9 + 5 + 4 + 45
    assert {r.split for r in new} == {SampleSplit.TRAIN, SampleSplit.DEV, SampleSplit.HOLDOUT}
    assert len(after.train_good("mvtec-loco", "breakfast_box", TrainRole.CALIBRATION)) == 5
    # The split file lists the old samples exactly as before, plus the new ones.
    new_file = json.loads(after.split_file("mvtec-loco").read_text(encoding="utf-8"))
    kept = [s for s in new_file["samples"] if s["sample_id"] in old_records]
    assert kept == old_file["samples"]


def test_fetch_writes_the_catalog_thumbnails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = make_settings(tmp_path)
    datasets_dir = settings.storage_dir / "datasets"
    cat_dir = datasets_dir / "mvtec-loco-full" / "juice_bottle"
    for rel in ("train/good/000.png", "test/good/000.png", "test/logical_anomalies/000.png"):
        (cat_dir / rel).parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (1600, 800), (10, 20, 30)).save(cat_dir / rel)
    calls: list[tuple[str, tuple[str, ...]]] = []

    def _fake_ensure(datasets: Path, category: str, anomaly_types, **_kwargs) -> Path:
        calls.append((category, tuple(anomaly_types)))
        return datasets / "mvtec-loco-full" / category

    monkeypatch.setattr(download_module, "ensure_mvtec_loco_category", _fake_ensure)
    summary = fetch_mvtec_loco_category(datasets_dir, "juice_bottle")
    assert calls == [("juice_bottle", MVTEC_ANOMALY_TYPES)]
    assert summary.counts == {
        "train/good": 1,
        "test/good": 1,
        "test/logical_anomalies": 1,
        "test/structural_anomalies": 0,
    }
    assert summary.thumbnails == 3
    catalog = DatasetCatalog(settings)
    record = catalog.filter("mvtec-loco", category="juice_bottle")[0]
    thumb = catalog.image_path("mvtec-loco", record.sample_id, ImageVariant.THUMB)
    assert "resized_512" in thumb.parts
    with Image.open(thumb) as img:
        assert img.size == (512, 256)
    assert set(MVTEC_LOCO_CATEGORIES) == {
        "breakfast_box",
        "juice_bottle",
        "pushpins",
        "screw_bag",
        "splicing_connectors",
    }
