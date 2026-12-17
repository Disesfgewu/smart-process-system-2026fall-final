"""資料集範圍：使用中資料集解析、資料集清單／切換／刪除防護與各查詢回傳的資料集欄位。"""

from __future__ import annotations

from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.db.models import Dataset, ExpectedList, PartClass
from app.db.session import get_session_factory, seed_builtin_dataset
from app.errors import AppError
from app.main import app
from app.services.catalog import get_class_detail_service, get_classes_summary_service, list_classes_service
from app.services.class_catalog_tool import list_classes_tool_service
from app.services.dataset_scope import (
    dataset_id_for_candidate,
    dataset_id_for_class,
    dataset_id_for_inspection,
    dataset_id_for_list,
    dataset_name_map,
    get_active_dataset_brief,
    get_active_dataset_id,
    resolve_dataset_id,
)
from app.services.datasets import activate_dataset_service, delete_dataset_service, list_datasets_service
from app.services.expected_list import get_expected_list_service, list_expected_lists_service


@pytest.fixture()
def db():
    with get_session_factory()() as session:
        yield session


def _builtin(db) -> Dataset:
    return db.execute(select(Dataset).where(Dataset.source == "builtin")).scalars().one()


def test_active_dataset_resolution(db) -> None:
    ds = _builtin(db)
    assert ds.is_active and get_active_dataset_id(db) == ds.dataset_id
    assert get_active_dataset_brief(db) == {"dataset_id": ds.dataset_id, "name": "T-LESS"}
    assert resolve_dataset_id(db, None) == ds.dataset_id and resolve_dataset_id(db, 777) == 777
    el = db.execute(select(ExpectedList).order_by(ExpectedList.list_id)).scalars().first()
    assert dataset_id_for_list(db, el.list_id) == el.dataset_id and dataset_id_for_list(db, None) == ds.dataset_id
    assert dataset_id_for_inspection(db, None) == ds.dataset_id
    cid = db.execute(select(PartClass.class_id).where(PartClass.dataset_id == ds.dataset_id)).scalars().first()
    assert dataset_id_for_class(db, cid) == ds.dataset_id and dataset_id_for_class(db, 999999) == ds.dataset_id
    assert dataset_id_for_candidate(db, SimpleNamespace(nearest_class_id=cid)) == ds.dataset_id
    assert dataset_id_for_candidate(db, SimpleNamespace(nearest_class_id=None)) == ds.dataset_id
    assert dataset_name_map(db)[ds.dataset_id] == "T-LESS"
    assert seed_builtin_dataset(db) is None


def test_dataset_list_activate_and_delete_guards(db) -> None:
    items = list_datasets_service(db)["items"]
    builtin = next(d for d in items if d["source"] == "builtin")
    assert builtin["is_active"] and builtin["status"] == "ready" and builtin["class_count"] > 0
    assert builtin["sample_count"] >= builtin["class_count"] and builtin["order_count"] > 0
    assert [d["dataset_id"] for d in items] == sorted(d["dataset_id"] for d in items)
    assert activate_dataset_service(db, builtin["dataset_id"])["is_active"] is True

    for spec in (("dataset_not_found", lambda: activate_dataset_service(db, 999999)),
                 ("dataset_not_found", lambda: delete_dataset_service(db, 999999)),
                 ("dataset_in_use", lambda: delete_dataset_service(db, builtin["dataset_id"]))):
        with pytest.raises(AppError) as exc:
            spec[1]()
        assert exc.value.code == spec[0]

    tmp = Dataset(name=f"pytest-scope-{uuid4().hex[:6]}", source="folder", status="importing")
    db.add(tmp)
    db.commit()
    try:
        with pytest.raises(AppError) as busy:
            delete_dataset_service(db, int(tmp.dataset_id))
        assert busy.value.code == "dataset_in_use"
        with pytest.raises(AppError) as notready:
            activate_dataset_service(db, int(tmp.dataset_id))
        assert notready.value.code == "dataset_not_ready" and notready.value.status_code == 409
        tmp.status = "ready"
        db.commit()
        empty = TestClient(app).get(f"/api/classes?dataset_id={tmp.dataset_id}&page_size=500").json()
        assert empty["total"] == 0 and empty["items"] == [] and empty["page_size"] == 500
        assert TestClient(app).get("/api/classes?page_size=501").status_code == 422
        assert get_classes_summary_service(db, dataset_id=int(tmp.dataset_id))["class_count"] == 0
    finally:
        db.rollback()
        assert delete_dataset_service(db, int(tmp.dataset_id)) == {"deleted": True, "dataset_id": int(tmp.dataset_id)}


def test_payloads_carry_dataset_fields(db) -> None:
    ds = _builtin(db)
    listing = list_classes_service(db, page=1, page_size=200)
    assert listing["dataset_id"] == ds.dataset_id
    assert all(it["dataset_id"] == ds.dataset_id and "source_label" in it for it in listing["items"])
    detail = get_class_detail_service(db, listing["items"][0]["class_id"])
    assert detail["dataset_id"] == ds.dataset_id and "source_label" in detail
    assert get_classes_summary_service(db)["dataset_id"] == ds.dataset_id

    orders = list_expected_lists_service(db)["orders"]
    assert orders and all(o["dataset"] == "T-LESS" for o in orders)
    one = get_expected_list_service(db, orders[0]["code"])
    assert one["dataset"] == "T-LESS" and one["dataset_id"] == ds.dataset_id

    summary = list_classes_tool_service(db)
    assert summary["dataset"] == "T-LESS" and summary["class_count"] == listing["total"]
    assert list_classes_tool_service(db, class_id=listing["items"][0]["class_id"])["dataset"] == "T-LESS"

    health = TestClient(app).get("/api/health").json()
    assert health["active_dataset"] == {"dataset_id": ds.dataset_id, "name": "T-LESS"}
    datasets = TestClient(app).get("/api/datasets").json()["items"]
    assert any(d["name"] == "T-LESS" and d["is_active"] for d in datasets)
