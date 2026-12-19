"""工單管理：服務層與 API 的新增、修改、刪除、驗證錯誤與 CSV 全有或全無匯入。"""

from __future__ import annotations

from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, func, select

from app.db.models import Dataset, ExpectedList, Inspection, PartClass, UploadedImage
from app.db.session import get_session_factory
from app.errors import AppError
from app.main import app
from app.services.expected_list_admin import (
    create_work_order_service,
    delete_work_order_service,
    get_work_order_service,
    list_work_orders_service,
    update_work_order_service,
)
from app.services.expected_list_csv import import_work_orders_csv_service, parse_work_order_csv

PREFIX = "PYTEST-WO-"


@pytest.fixture()
def tless():
    """回傳 (內建資料集編號, 兩個使用中類別編號)，結束時刪除測試工單。"""
    sf = get_session_factory()
    with sf() as db:
        ds_id = int(db.execute(select(Dataset.dataset_id).where(Dataset.source == "builtin")).scalar_one())
        cids = db.execute(
            select(PartClass.class_id).where(PartClass.dataset_id == ds_id, PartClass.status == "active").order_by(PartClass.class_id).limit(2)
        ).scalars().all()
    yield ds_id, [int(c) for c in cids]
    with sf() as db:
        ids = db.execute(select(ExpectedList.list_id).where(ExpectedList.code.like(f"{PREFIX}%"))).scalars().all()
        if ids:
            db.execute(delete(Inspection).where(Inspection.list_id.in_(ids)))
            db.execute(delete(UploadedImage).where(UploadedImage.file_path.like("pytest_wo/%")))
            db.execute(delete(ExpectedList).where(ExpectedList.list_id.in_(ids)))
            db.commit()


def _code(tag: str) -> str:
    return f"{PREFIX}{tag}-{uuid4().hex[:6]}"


def _err(fn, *args) -> AppError:
    with pytest.raises(AppError) as exc:
        fn(*args)
    return exc.value


def test_service_crud_and_validation(tless) -> None:
    ds_id, (c1, c2) = tless
    code = _code("A")
    with get_session_factory()() as db:
        made = create_work_order_service(db, f"  {code} ", ds_id, [{"class_id": c2, "quantity": 2}, {"class_id": c1, "quantity": 1}])
        assert made == {
            "code": code, "dataset_id": ds_id, "dataset_name": "T-LESS", "total_quantity": 3,
            "items": [{"class_id": c1, "quantity": 1}, {"class_id": c2, "quantity": 2}], "inspection_count": 0,
            "progress": {
                "status": "none", "missing_total": 3, "extra": [],
                "lines": [
                    {"class_id": c1, "quantity": 1, "received": 0, "missing": 1},
                    {"class_id": c2, "quantity": 2, "received": 0, "missing": 2},
                ],
                "confirmed_photo_count": 0, "unconfirmed_photo_count": 0,
            },
        }
        assert get_work_order_service(db, code.lower())["code"] == code
        assert code in [o["code"] for o in list_work_orders_service(db, dataset_id=ds_id)["items"]]
        assert list_work_orders_service(db, dataset_id=999999)["items"] == []
        assert _err(create_work_order_service, db, code.lower(), ds_id, [{"class_id": c1, "quantity": 1}]).code == "expected_list_code_taken"
        assert _err(create_work_order_service, db, "", ds_id, [{"class_id": c1, "quantity": 1}]).code == "expected_list_invalid"
        assert _err(create_work_order_service, db, "X" * 41, ds_id, [{"class_id": c1, "quantity": 1}]).code == "expected_list_invalid"
        assert _err(create_work_order_service, db, _code("B"), 999999, [{"class_id": c1, "quantity": 1}]).code == "dataset_not_found"
        assert _err(create_work_order_service, db, _code("B"), ds_id, []).code == "expected_list_invalid"
        assert _err(create_work_order_service, db, _code("B"), ds_id, [{"class_id": c1, "quantity": 0}]).code == "expected_list_invalid"
        assert _err(create_work_order_service, db, _code("B"), ds_id, [{"class_id": c1, "quantity": "2"}]).code == "expected_list_invalid"
        dup = _err(create_work_order_service, db, _code("B"), ds_id, [{"class_id": c1, "quantity": 1}, {"class_id": c1, "quantity": 2}])
        assert dup.code == "expected_list_invalid" and str(c1) in dup.hint
        bad = _err(create_work_order_service, db, _code("B"), ds_id, [{"class_id": 999999, "quantity": 1}])
        assert bad.code == "expected_list_invalid" and "999999" in bad.hint

        updated = update_work_order_service(db, code, [{"class_id": c1, "quantity": 5}])
        assert updated["items"] == [{"class_id": c1, "quantity": 5}] and updated["total_quantity"] == 5
        assert _err(update_work_order_service, db, code, [{"class_id": 999998, "quantity": 1}]).code == "expected_list_invalid"
        assert _err(get_work_order_service, db, _code("missing")).code == "expected_list_not_found"

        img = UploadedImage(file_path=f"pytest_wo/{uuid4().hex}.png", width=10, height=10)
        db.add(img)
        db.flush()
        list_id = db.execute(select(ExpectedList.list_id).where(ExpectedList.code == code)).scalar_one()
        db.add(Inspection(image_id=img.image_id, list_id=list_id, result="undetermined"))
        db.commit()
        assert get_work_order_service(db, code)["inspection_count"] == 1
        assert _err(delete_work_order_service, db, code).code == "expected_list_in_use"

        other = _code("C")
        create_work_order_service(db, other, ds_id, [{"class_id": c1, "quantity": 1}])
        assert delete_work_order_service(db, other.lower()) == {"deleted": True, "code": other}
        assert db.execute(select(func.count()).select_from(ExpectedList).where(ExpectedList.code == other)).scalar_one() == 0


def test_csv_parse_and_all_or_nothing_import(tless) -> None:
    ds_id, (c1, c2) = tless
    a, b = _code("CSVA"), _code("CSVB")
    good = f"工單編號,類別編號,數量\n{a},{c1},2\n{a},{c2},1\n\n{b},{c1},4\n".encode("utf-8-sig")
    orders, problems = parse_work_order_csv(good)
    assert not problems and len(orders) == 2
    with get_session_factory()() as db:
        assert import_work_orders_csv_service(db, ds_id, good) == {"created": 2, "codes": [a, b]}
        assert get_work_order_service(db, a)["total_quantity"] == 3
        again = _err(import_work_orders_csv_service, db, ds_id, good)
        assert again.code == "expected_list_csv_invalid" and "已存在" in again.hint

        c = _code("CSVC")
        bad = f"code,class_id,quantity\n{c},{c1},1\n{c},{c1},2\n{c},abc,1\n{c},999999,1\n,{c1},1\n{c},{c2},-1\n".encode()
        err = _err(import_work_orders_csv_service, db, ds_id, bad)
        assert err.code == "expected_list_csv_invalid"
        for line in ("第 3 列", "第 4 列", "第 5 列", "第 6 列", "第 7 列"):
            assert line in err.hint
        assert db.execute(
            select(func.count()).select_from(ExpectedList).where(ExpectedList.code == c)
        ).scalar_one() == 0
        assert _err(import_work_orders_csv_service, db, ds_id, b"foo,bar\n1,2\n").code == "expected_list_csv_invalid"
        assert _err(import_work_orders_csv_service, db, ds_id, "￾".encode("utf-16")).code == "expected_list_csv_invalid"
        assert _err(import_work_orders_csv_service, db, ds_id, b"x" * (2 * 1024 * 1024 + 1)).code == "expected_list_csv_invalid"
        assert _err(import_work_orders_csv_service, db, 999999, good).code == "dataset_not_found"


def test_work_order_api_endpoints(tless) -> None:
    ds_id, (c1, c2) = tless
    client = TestClient(app)
    code = _code("API")
    created = client.post("/api/expected-lists", json={"code": code, "dataset_id": ds_id, "items": [{"class_id": c1, "quantity": 3}]})
    assert created.status_code == 201 and created.json()["dataset_name"] == "T-LESS"
    assert client.post("/api/expected-lists", json={"code": code, "dataset_id": ds_id, "items": [{"class_id": c1, "quantity": 3}]}).json()["code"] == "expected_list_code_taken"
    bad = client.post("/api/expected-lists", json={"code": _code("X"), "dataset_id": ds_id, "items": [{"class_id": c1, "quantity": "x"}]})
    assert bad.status_code == 400 and bad.json()["code"] == "expected_list_invalid"
    listed = client.get(f"/api/expected-lists?dataset_id={ds_id}").json()["items"]
    assert code in [o["code"] for o in listed] and [o["code"] for o in listed] == sorted(o["code"] for o in listed)
    assert client.get(f"/api/expected-lists/{code}").json()["items"] == [{"class_id": c1, "quantity": 3}]
    put = client.put(f"/api/expected-lists/{code}", json={"items": [{"class_id": c2, "quantity": 1}]})
    assert put.status_code == 200 and put.json()["items"] == [{"class_id": c2, "quantity": 1}]
    missing = client.get(f"/api/expected-lists/{_code('none')}")
    assert missing.status_code == 404 and missing.json()["code"] == "expected_list_not_found"
    csv_code = _code("UP")
    up = client.post(
        "/api/expected-lists/import-csv",
        data={"dataset_id": str(ds_id)},
        files={"file": ("o.csv", f"code,class_id,quantity\n{csv_code},{c1},2\n".encode(), "text/csv")},
    )
    assert up.status_code == 200 and up.json() == {"created": 1, "codes": [csv_code]}
    deleted = client.delete(f"/api/expected-lists/{code}")
    assert deleted.status_code == 200 and deleted.json() == {"deleted": True, "code": code}


def test_progress_sums_latest_confirmation_per_photo(tless) -> None:
    """還差幾個：每張照片只採最後一次人工確認；未確認的照片不算數；多出的類別另列。"""
    ds_id, (c1, c2) = tless
    code = _code("PROG")
    with get_session_factory()() as db:
        create_work_order_service(db, code, ds_id, [{"class_id": c1, "quantity": 3}, {"class_id": c2, "quantity": 1}])
        list_id = db.execute(select(ExpectedList.list_id).where(ExpectedList.code == code)).scalar_one()
        imgs = [UploadedImage(file_path=f"pytest_wo/{uuid4().hex}.png", width=10, height=10) for _ in range(3)]
        db.add_all(imgs)
        db.flush()
        now = func.now()
        db.add_all([
            # Photo 0 compared twice: the older confirmation must be replaced by the newer one.
            Inspection(image_id=imgs[0].image_id, list_id=list_id, result="mismatch",
                       confirmed_at=now, confirmed_counts={str(c1): 5}),
            Inspection(image_id=imgs[0].image_id, list_id=list_id, result="mismatch",
                       confirmed_at=now, confirmed_counts={str(c1): 1, "999999": 2}),
            Inspection(image_id=imgs[1].image_id, list_id=list_id, result="match",
                       confirmed_at=now, confirmed_counts={str(c1): 1}),
            Inspection(image_id=imgs[2].image_id, list_id=list_id, result="match"),  # not confirmed
        ])
        db.commit()
        prog = get_work_order_service(db, code)["progress"]
        assert prog["status"] == "partial" and prog["missing_total"] == 2
        assert prog["lines"] == [
            {"class_id": c1, "quantity": 3, "received": 2, "missing": 1},
            {"class_id": c2, "quantity": 1, "received": 0, "missing": 1},
        ]
        assert prog["extra"] == [{"class_id": 999999, "quantity": 2}]
        assert prog["confirmed_photo_count"] == 2 and prog["unconfirmed_photo_count"] == 1

        db.add(Inspection(image_id=imgs[2].image_id, list_id=list_id, result="match",
                          confirmed_at=now, confirmed_counts={str(c1): 1, str(c2): 1}))
        db.commit()
        done = get_work_order_service(db, code)["progress"]
        assert done["status"] == "complete" and done["missing_total"] == 0
