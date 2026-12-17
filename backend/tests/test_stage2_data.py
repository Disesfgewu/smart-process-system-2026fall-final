"""階段 2 資料匯入與評測清單驗證測試。"""

from __future__ import annotations

import json
from collections import Counter

import numpy as np
from sqlalchemy import select

from app.config import get_settings
from app.db.models import (
    ClassPrototypeVits14,
    ExpectedItem,
    ExpectedList,
    PartClass,
    SampleEmbeddingVits14,
    SampleImage,
)
from app.db.session import get_session_factory


def test_imported_classes_samples_and_prototypes() -> None:
    settings = get_settings()
    data_dir = settings.data_path
    manifest = json.loads((data_dir / "tless" / "eval_manifest.json").read_text(encoding="utf-8"))
    unseen_ids = set(manifest["all_unseen_ids"])
    assert len(unseen_ids) == 6
    assert {2, 8, 18, 22}.issubset(unseen_ids)

    db = get_session_factory()()
    try:
        classes = db.execute(select(PartClass).where(PartClass.status == "active")).scalars().all()
        assert len(classes) == 24
        dataset_obj_ids = {c.dataset_object_id for c in classes}
        assert len(dataset_obj_ids) == 24
        assert dataset_obj_ids.isdisjoint(unseen_ids)

        samples = db.execute(select(SampleImage)).scalars().all()
        assert len(samples) == 576
        per_class = Counter(s.class_id for s in samples)
        assert all(cnt == 24 for cnt in per_class.values())
        for s in samples[:30]:
            assert not s.file_path.startswith("/")
            assert (data_dir / s.file_path).is_file()
            assert s.source == "dataset"

        embeddings = db.execute(select(SampleEmbeddingVits14)).scalars().all()
        assert len(embeddings) == 576
        for row in embeddings[:30]:
            vec = np.asarray(row.embedding, dtype=np.float32)
            assert vec.shape == (384,)
            assert np.isclose(np.linalg.norm(vec), 1.0, atol=1e-3)

        protos = db.execute(select(ClassPrototypeVits14)).scalars().all()
        assert len(protos) == 24
        for p in protos:
            vec = np.asarray(p.embedding, dtype=np.float32)
            assert vec.shape == (384,)
            assert np.isclose(np.linalg.norm(vec), 1.0, atol=1e-3)
            assert 0.0 < p.threshold <= 1.0
            assert p.sample_count == 24
    finally:
        db.close()


def test_expected_lists_and_eval_manifest_splits() -> None:
    settings = get_settings()
    data_dir = settings.data_path
    manifest = json.loads((data_dir / "tless" / "eval_manifest.json").read_text(encoding="utf-8"))

    db = get_session_factory()()
    try:
        # Work orders can now be created by users (UI / CSV); only the T-LESS scene imports are fixed.
        lists = db.execute(
            select(ExpectedList).where(ExpectedList.source_scene.is_not(None)).order_by(ExpectedList.list_id)
        ).scalars().all()
        assert len(lists) == 20
        assert [el.code for el in lists] == [f"W-{i:04d}" for i in range(1, 21)]
        assert [el.source_scene for el in lists] == list(range(1, 21))

        known_class_ids = {c.class_id for c in db.execute(select(PartClass)).scalars().all()}
        items = db.execute(select(ExpectedItem)).scalars().all()
        assert len(items) > 0
        assert all(it.class_id in known_class_ids and it.quantity > 0 for it in items)

        db_sample_paths = {s.file_path for s in db.execute(select(SampleImage)).scalars().all()}
    finally:
        db.close()

    single_tests = manifest["single_tests"]
    assert len(single_tests) == 600
    assert Counter(row["obj_id"] for row in single_tests) == {oid: 20 for oid in range(1, 31)}
    single_paths = {row["file_path"] for row in single_tests}
    assert len(single_paths) == 600
    assert single_paths.isdisjoint(db_sample_paths)

    scene_tests = manifest["scene_tests"]
    assert len(scene_tests) == 200
    assert len(manifest["tune_scenes"]) == 5
    assert len(manifest["report_scenes"]) == 15
    assert Counter(row["split"] for row in scene_tests) == {"tune": 50, "report": 150}


def test_import_tless_logs_error_with_traceback_on_failure(tmp_path) -> None:
    import logging

    from scripts.import_tless import run_import

    missing_dir = tmp_path / "missing_data"
    try:
        run_import(data_dir_override=missing_dir)
        assert False, "預期應拋出 FileNotFoundError"
    except FileNotFoundError:
        pass

    for h in logging.getLogger("part_inspector").handlers:
        h.flush()

    log_file = get_settings().log_path / "app.log"
    content = log_file.read_text(encoding="utf-8")
    assert " | ERROR | job-import-tless | [job.import_tless.error]: " in content
    assert "FileNotFoundError:" in content
    assert "Traceback (most recent call last):" in content
