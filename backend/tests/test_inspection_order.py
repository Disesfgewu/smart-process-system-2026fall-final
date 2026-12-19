"""沒有指定工單的檢驗：建議可歸入的工單、歸入後更新點交進度、重新比對結果，以及各種拒絕情形。"""

from __future__ import annotations

from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select

from app.db.models import Dataset, Detection, ExpectedList, Inspection, PartClass, UploadedImage
from app.db.session import get_session_factory
from app.errors import AppError
from app.main import app
from app.services.expected_list import list_expected_lists_service
from app.services.expected_list_admin import create_work_order_service, get_work_order_service
from app.services.inspection_order import assign_inspection_order_service, order_suggestions_service

PREFIX = "PYTEST-ASSIGN-"
IMG_DIR = "pytest_assign/"


@pytest.fixture()
def setup():
    """兩張工單 A（c1×2、c2×1）與 B（c2×1），以及一張沒有指定工單、找到 1 個 c1 的檢驗。"""
    sf = get_session_factory()
    tag = uuid4().hex[:6]
    with sf() as db:
        ds_id = int(db.execute(select(Dataset.dataset_id).where(Dataset.source == "builtin")).scalar_one())
        c1, c2 = [int(c) for c in db.execute(
            select(PartClass.class_id).where(PartClass.dataset_id == ds_id, PartClass.status == "active")
            .order_by(PartClass.class_id).limit(2)
        ).scalars().all()]
        codes = {"A": f"{PREFIX}A-{tag}", "B": f"{PREFIX}B-{tag}"}
        create_work_order_service(db, codes["A"], ds_id, [{"class_id": c1, "quantity": 2}, {"class_id": c2, "quantity": 1}])
        create_work_order_service(db, codes["B"], ds_id, [{"class_id": c2, "quantity": 1}])
        ids = {k: int(db.execute(select(ExpectedList.list_id).where(ExpectedList.code == v)).scalar_one()) for k, v in codes.items()}
        img = UploadedImage(file_path=f"{IMG_DIR}{uuid4().hex}.png", width=10, height=10)
        db.add(img)
        db.flush()
        insp = Inspection(image_id=img.image_id, list_id=None, result="undetermined")
        db.add(insp)
        db.flush()
        db.add(Detection(inspection_id=insp.inspection_id, class_id=c1, decision="known", similarity=0.95,
                         bbox_x=0, bbox_y=0, bbox_w=5, bbox_h=5, find_mode="all"))
        db.commit()
        insp_id = int(insp.inspection_id)
    yield {"insp": insp_id, "ids": ids, "codes": codes, "c1": c1, "c2": c2}
    with sf() as db:
        db.execute(delete(Inspection).where(Inspection.inspection_id == insp_id))
        db.execute(delete(UploadedImage).where(UploadedImage.file_path.like(f"{IMG_DIR}%")))
        db.execute(delete(ExpectedList).where(ExpectedList.code.like(f"{PREFIX}%")))
        db.commit()


def test_suggestions_rank_orders_that_still_need_this_part(setup) -> None:
    with get_session_factory()() as db:
        res = order_suggestions_service(db, setup["insp"])
    assert res["assigned_code"] is None and res["photo_counts"] == {str(setup["c1"]): 1}
    mine = [o for o in res["orders"] if o["code"] in setup["codes"].values()]
    a = next(o for o in mine if o["code"] == setup["codes"]["A"])
    b = next(o for o in mine if o["code"] == setup["codes"]["B"])
    assert a["fills"] == [{"class_id": setup["c1"], "count": 1}] and a["status"] == "none" and a["missing_total"] == 3
    assert b["fills"] == []
    order = [o["code"] for o in res["orders"]]
    assert order.index(a["code"]) < order.index(b["code"])


def test_confirm_with_order_updates_progress_and_result(setup) -> None:
    client = TestClient(app)
    res = client.post(f"/api/inspections/{setup['insp']}/confirm", json={"list_id": setup["ids"]["A"]})
    assert res.status_code == 200, res.text
    with get_session_factory()() as db:
        insp = db.get(Inspection, setup["insp"])
        assert insp.list_id == setup["ids"]["A"] and insp.result == "mismatch" and insp.confirmed_at is not None
        prog = get_work_order_service(db, setup["codes"]["A"])["progress"]
        assert prog["status"] == "partial" and prog["missing_total"] == 2
        assert {ln["class_id"]: ln["received"] for ln in prog["lines"]} == {setup["c1"]: 1, setup["c2"]: 0}
        listed = list_expected_lists_service(db, class_id=setup["c1"])
        a = next(o for o in listed["orders"] if o["code"] == setup["codes"]["A"])
        assert a["progress"] == {"status": "partial", "missing": [
            {"class_id": setup["c1"], "missing": 1}, {"class_id": setup["c2"], "missing": 1}]}
        # Same order again is a no-op; a different order is refused.
        assert assign_inspection_order_service(db, setup["insp"], setup["ids"]["A"])["code"] == setup["codes"]["A"]
        with pytest.raises(AppError) as exc:
            assign_inspection_order_service(db, setup["insp"], setup["ids"]["B"])
        assert exc.value.status_code == 409
    assert client.get(f"/api/inspections/{setup['insp']}/order-suggestions").json()["assigned_code"] == setup["codes"]["A"]


def test_assign_after_confirm_and_rejections(setup) -> None:
    client = TestClient(app)
    assert client.post(f"/api/inspections/{setup['insp']}/confirm", json={}).status_code == 200
    bad = client.post(f"/api/inspections/{setup['insp']}/assign-order", json={"list_id": 2147483647})
    assert bad.status_code == 404
    assert client.post("/api/inspections/2147483647/assign-order", json={"list_id": setup["ids"]["B"]}).status_code == 404
    # Invalid counts must not leave the photo filed under an order.
    res = client.post(f"/api/inspections/{setup['insp']}/confirm",
                      json={"list_id": setup["ids"]["B"], "confirmed_counts": {"x": 1}})
    assert res.status_code == 400
    with get_session_factory()() as db:
        assert db.get(Inspection, setup["insp"]).list_id is None
    ok = client.post(f"/api/inspections/{setup['insp']}/assign-order", json={"list_id": setup["ids"]["B"]})
    assert ok.status_code == 200 and ok.json()["code"] == setup["codes"]["B"] and ok.json()["result"] == "mismatch"
    with get_session_factory()() as db:
        prog = get_work_order_service(db, setup["codes"]["B"])["progress"]
        assert prog["extra"] == [{"class_id": setup["c1"], "quantity": 1}] and prog["missing_total"] == 1
