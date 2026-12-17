"""資料集匯入：結構解析、zip 安全檢查、zip／資料夾端對端匯入、辨識範圍切換與刪除清理。"""

from __future__ import annotations

import io
import zipfile
from uuid import uuid4

import numpy as np
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.config import get_settings
from app.db.models import ClassPrototypeVits14, Dataset, PartClass, SampleImage
from app.db.session import get_session_factory
from app.errors import AppError
from app.main import app
from app.services import dataset_import
from app.services.dataset_import import recover_interrupted_imports_service, resolve_import_folder, start_folder_import_service
from app.services.dataset_layout import LayoutError, group_by_class, scan_zip
from app.services.inspection_classify import find_similar_service
from app.services.vision_db import get_active_image_model_name, load_active_prototypes, query_similar_samples
from tests.dataset_helpers import build_zip, restore_and_delete, wait_for_import, write_folder_dataset


def _zip_of(entries: dict[str, bytes]) -> zipfile.ZipFile:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return zipfile.ZipFile(io.BytesIO(buf.getvalue()))


def test_layout_grouping_and_zip_safety() -> None:
    groups = group_by_class([("wrap", "a", "1.png"), ("wrap", "a", "2.JPG"), ("wrap", "b", "x.webp"), ("wrap", "b", "n.txt")])
    assert list(groups) == ["a", "b"] and len(groups["a"]) == 2 and len(groups["b"]) == 1
    assert group_by_class([("a", "1.png"), (".hidden", "2.png"), ("__MACOSX", "3.png")]) == {"a": [("a", "1.png")]}
    assert group_by_class([("loose.png",)]) == {}
    assert list(scan_zip(_zip_of({"d/a/1.png": b"x", "d/b/2.bmp": b"y"}))) == ["a", "b"]
    for bad in ("../evil/1.png", "/abs/a/1.png", "C:/x/a/1.png", "a/../../1.png"):
        with pytest.raises(LayoutError):
            scan_zip(_zip_of({bad: b"x"}))
    link = zipfile.ZipInfo("a/link.png")
    link.external_attr = (0o120777 << 16)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(link, "target")
    with pytest.raises(LayoutError):
        scan_zip(zipfile.ZipFile(io.BytesIO(buf.getvalue())))


def test_import_folder_path_validation() -> None:
    for bad in ("", "../x", "/etc", "a/../../b", "C:/data", "."):
        with pytest.raises(AppError) as exc:
            resolve_import_folder(bad)
        assert exc.value.code == "dataset_folder_invalid"
    with pytest.raises(AppError) as missing:
        resolve_import_folder(f"pytest_missing_{uuid4().hex[:6]}")
    assert missing.value.code == "dataset_folder_not_found" and missing.value.status_code == 404


def test_import_request_errors() -> None:
    client = TestClient(app)
    name = f"pytest-bad-{uuid4().hex[:6]}"
    not_zip = client.post("/api/datasets/import-zip", data={"name": name}, files={"file": ("a.zip", b"nope", "application/zip")})
    assert not_zip.status_code == 400 and not_zip.json()["code"] == "dataset_zip_invalid"
    no_class = io.BytesIO()
    with zipfile.ZipFile(no_class, "w") as zf:
        zf.writestr("loose.png", b"x")
    empty = client.post("/api/datasets/import-zip", data={"name": name}, files={"file": ("a.zip", no_class.getvalue(), "application/zip")})
    assert empty.status_code == 400 and empty.json()["code"] == "dataset_layout_invalid" and "類別資料夾" in empty.json()["hint"]
    taken = client.post("/api/datasets/import-zip", data={"name": "t-less"}, files={"file": ("a.zip", b"x", "application/zip")})
    assert taken.status_code == 409 and taken.json()["code"] == "dataset_name_taken"
    blank = client.post("/api/datasets/import-folder", json={"name": " ", "folder": "x"})
    assert blank.status_code == 400 and blank.json()["code"] == "dataset_name_invalid"
    trav = client.post("/api/datasets/import-folder", json={"name": name, "folder": "../backups"})
    assert trav.status_code == 400 and trav.json()["code"] == "dataset_folder_invalid"
    gone = client.post("/api/datasets/import-folder", json={"name": name, "folder": "no_such_dir_pytest"})
    assert gone.status_code == 404 and gone.json()["code"] == "dataset_folder_not_found"
    assert client.post("/api/datasets/999999/activate").json()["code"] == "dataset_not_found"
    assert tmp_zip_count() == 0


def tmp_zip_count() -> int:
    return len(list((get_settings().data_path / "tmp").glob("dataset_upload_*.zip")))


def test_zip_import_end_to_end_scope_and_delete() -> None:
    client = TestClient(app)
    name = f"pytest-zip-{uuid4().hex[:6]}"
    ds_id: int | None = None
    try:
        resp = client.post(
            "/api/datasets/import-zip",
            data={"name": name, "description": "合成測試"},
            files={"file": ("shapes.zip", build_zip(), "application/zip")},
        )
        assert resp.status_code == 202, resp.text
        body = resp.json()
        ds_id = int(body["dataset_id"])
        assert body["status"] in ("importing", "ready") and body["source"] == "zip" and body["is_active"] is False
        done = wait_for_import(ds_id)
        assert done["status"] == "ready", done
        assert done["status_message"] == "已匯入 3 個類別、12 張樣本，略過 1 張無法讀取的影像"
        assert (done["class_count"], done["sample_count"], done["order_count"]) == (3, 12, 0)
        assert tmp_zip_count() == 0

        listed = client.get(f"/api/classes?dataset_id={ds_id}").json()
        assert listed["total"] == 3 and {c["source_label"] for c in listed["items"]} == {"circle", "square", "triangle"}
        assert all(c["dataset_id"] == ds_id for c in listed["items"])
        default_ids = {c["class_id"] for c in client.get("/api/classes?page_size=200").json()["items"]}
        new_ids = {c["class_id"] for c in listed["items"]}
        assert not (default_ids & new_ids)
        assert min(new_ids) > max(default_ids)  # 類別編號全域連續編號
        detail = client.get(f"/api/classes/{min(new_ids)}").json()
        assert detail["dataset_id"] == ds_id and detail["source_label"] == "circle" and detail["sample_count"] == 4
        assert all(c["class_id"] in new_ids for c in detail["confusing_classes"])
        with get_session_factory()() as db:
            assert db.execute(select(func.count()).select_from(ClassPrototypeVits14).where(ClassPrototypeVits14.class_id.in_(new_ids))).scalar_one() == 3
            files = db.execute(select(SampleImage.file_path).join(PartClass).where(PartClass.dataset_id == ds_id)).scalars().all()
            assert all(f.startswith(f"samples/ds{ds_id}/") and (get_settings().data_path / f).is_file() for f in files)

        act = client.post(f"/api/datasets/{ds_id}/activate")
        assert act.status_code == 200 and act.json()["is_active"] is True
        assert client.get("/api/health").json()["active_dataset"] == {"dataset_id": ds_id, "name": name}
        assert {c["class_id"] for c in client.get("/api/classes").json()["items"]} == new_ids
        with get_session_factory()() as db:
            model = get_active_image_model_name(db)
            assert {cid for cid, _v, _t in load_active_prototypes(db, model)} == new_ids
            some_sample = db.execute(select(SampleImage.sample_id).join(PartClass).where(PartClass.dataset_id == ds_id)).scalars().first()
            sims = find_similar_service(db, sample_id=int(some_sample), top_k=5)
            assert sims and all(s["class_id"] in new_ids for s in sims)
            builtin_id = db.execute(select(Dataset.dataset_id).where(Dataset.source == "builtin")).scalar_one()
            tless_only = query_similar_samples(db, np.ones(384, dtype=np.float32), model, top_k=5, dataset_id=builtin_id)
            assert all(s["class_id"] not in new_ids for s in tless_only)
        in_use = client.delete(f"/api/datasets/{ds_id}")
        assert in_use.status_code == 409 and in_use.json()["code"] == "dataset_in_use"
    finally:
        restore_and_delete([ds_id] if ds_id is not None else [])
    with get_session_factory()() as db:
        assert db.get(Dataset, ds_id) is None
        assert db.execute(select(func.count()).select_from(PartClass).where(PartClass.dataset_id == ds_id)).scalar_one() == 0
    assert not (get_settings().data_path / "samples" / f"ds{ds_id}").exists()


def test_folder_import_sync_success_failure_and_recovery(monkeypatch) -> None:
    monkeypatch.setattr(dataset_import, "_spawn_worker", lambda target, **kw: target(**kw))
    root = get_settings().data_path / "datasets"
    good, bad = root / f"pytest_good_{uuid4().hex[:6]}", root / f"pytest_bad_{uuid4().hex[:6]}"
    write_folder_dataset(good / "inner", per_class=2)
    write_folder_dataset(bad, corrupt=True)
    created: list[int] = []
    try:
        with get_session_factory()() as db:
            ok = start_folder_import_service(db, f"pytest-folder-{uuid4().hex[:6]}", None, f"{good.name}/inner")
            created.append(int(ok["dataset_id"]))
            failed = start_folder_import_service(db, f"pytest-broken-{uuid4().hex[:6]}", "x", bad.name)
            created.append(int(failed["dataset_id"]))
            db.expire_all()
            ok_row, failed_row = db.get(Dataset, created[0]), db.get(Dataset, created[1])
            assert ok_row.status == "ready" and ok_row.source == "folder" and ok_row.status_message == "已匯入 3 個類別、6 張樣本"
            assert failed_row.status == "failed" and failed_row.status_message == "沒有任何可讀取的影像，未建立類別"
            assert not (get_settings().data_path / "samples" / f"ds{created[1]}").exists()
            assert (good / "inner" / "circle" / "0.png").is_file()  # 原資料夾保留
            notready = TestClient(app).post(f"/api/datasets/{created[1]}/activate")
            assert notready.status_code == 409 and notready.json()["code"] == "dataset_not_ready"

            stale = Dataset(name=f"pytest-stale-{uuid4().hex[:6]}", source="zip", status="importing")
            db.add(stale)
            db.commit()
            created.append(int(stale.dataset_id))
            assert recover_interrupted_imports_service(db)["failed"] >= 1
            db.refresh(stale)
            assert stale.status == "failed" and "中斷" in (stale.status_message or "")
    finally:
        restore_and_delete(created, [good, bad])
