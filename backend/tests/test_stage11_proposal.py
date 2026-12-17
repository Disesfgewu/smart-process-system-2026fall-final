"""WP2 confirmation, task synchronization and deterministic evaluation regression tests."""
from collections import Counter
import csv
import json
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.db.models import Detection, EvalTask, Inspection, PartClass, UploadedImage
from app.services import eval_tasks, inspection_confirm


def test_confirmation_api_and_report(monkeypatch, tmp_path):
    """Host DB integration: all rows are enclosed in an outer rollback transaction."""
    from fastapi.testclient import TestClient
    from app.api import inspections
    from app.db.session import get_db, get_engine
    from app.main import app
    from app.services import reports
    from tests.stage5_helpers import make_rollback_session_factory

    with get_engine().connect() as conn:
        tx = conn.begin()
        try:
            with make_rollback_session_factory(conn)() as db:
                image = UploadedImage(file_path=f"tmp/wp2_{uuid4().hex}.png", width=10, height=10)
                db.add(image)
                db.flush()
                insp = Inspection(image_id=image.image_id, result="undetermined")
                db.add(insp)
                db.flush()
                cid = db.execute(select(PartClass.class_id).order_by(PartClass.class_id)).scalars().first()
                assert cid is not None
                db.add(Detection(inspection_id=insp.inspection_id, class_id=cid, decision="known",
                                 similarity=1, bbox_x=0, bbox_y=0, bbox_w=5, bbox_h=5, find_mode="all"))
                db.flush()
                app.dependency_overrides[get_db] = lambda: db
                settings = SimpleNamespace(data_path=tmp_path)
                monkeypatch.setattr(reports, "get_settings", lambda: settings)
                monkeypatch.setattr(inspections, "get_settings", lambda: settings)
                client = TestClient(app)
                url = f"/api/inspections/{insp.inspection_id}/confirm"
                initial = client.get(f"/api/inspections/{insp.inspection_id}").json()
                assert initial["confirmed_at"] is None
                first = client.post(url, json={}).json()
                assert first["confirmed_counts"] == {str(cid): 1}
                response = client.post(url, json={"confirmed_counts": {str(cid): 3}, "confirmed_note": "  corrected  "})
                assert response.status_code == 200
                body = response.json()
                assert body["confirmed_counts"] == {str(cid): 3}
                assert body["confirmed_note"] == "corrected"
                assert body["confirmed_at"] and body["result"] == "undetermined"
                assert db.get(Inspection, insp.inspection_id).confirmed_at.tzinfo is not None
                for bad in ({str(cid): -1}, {"0": 2}, {"x": 1}, {str(cid): True}, {str(cid): 1.5}):
                    assert client.post(url, json={"confirmed_counts": bad}).status_code == 400
                assert client.post("/api/inspections/2147483647/confirm", json={}).status_code == 404
                detail = client.get(f"/api/inspections/{insp.inspection_id}").json()
                assert all(detail[k] == body[k] for k in ("confirmed_at", "confirmed_counts", "confirmed_note"))
                listing = client.get("/api/inspections", params={"page_size": 200}).json()["items"]
                row = next(r for r in listing if r["inspection_id"] == insp.inspection_id)
                assert all(row[k] == body[k] for k in ("confirmed_at", "confirmed_counts", "confirmed_note"))
                report = client.get("/api/reports?format=csv")
                assert report.status_code == 200
                rows = list(csv.reader(report.content.decode("utf-8-sig").splitlines()))
                assert rows[0] == ["檢驗時間", "工單編號", "結果", "說明", "人工確認時間", "確認備註"]
                assert any(r[-2:] == [body["confirmed_at"], "corrected"] for r in rows[1:])
                assert client.post(url, json={"confirmed_note": "  "}).json()["confirmed_note"] is None
        finally:
            app.dependency_overrides.pop(get_db, None)
            tx.rollback()


def test_sync_eval_tasks_db():
    from app.db.session import get_engine
    from tests.stage5_helpers import make_rollback_session_factory
    with get_engine().connect() as conn:
        tx = conn.begin()
        try:
            with make_rollback_session_factory(conn)() as db:
                eval_tasks.sync_eval_tasks(db)
                ids = list(db.execute(select(EvalTask.task_id).order_by(EvalTask.task_id)).scalars())
                eval_tasks.sync_eval_tasks(db)
                rows = db.execute(select(EvalTask).order_by(EvalTask.task_id)).scalars().all()
                assert [r.task_id for r in rows] == ids
                assert Counter(r.task_type for r in rows) == dict.fromkeys(["single", "multi", "write", "refuse", "recover"], 8)
        finally:
            tx.rollback()


def test_sync_eval_tasks_unit(monkeypatch):
    rows, deleted, registered = [], [], []
    class MemorySession:
        def execute(self, stmt):
            assert "ORDER BY eval_task.task_id ASC" in str(stmt)
            return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: list(rows)))
        def add(self, row):
            row.task_id = len(rows) + 1
            rows.append(row)
        def flush(self):
            pass
        def delete(self, row):
            deleted.append(row.task_id)
            rows.remove(row)
    def register(_db, path):
        registered.append(path)
        return SimpleNamespace(image_id=len(registered))
    monkeypatch.setattr(eval_tasks, "_ensure_eval_images", lambda: None)
    monkeypatch.setattr(eval_tasks, "register_uploaded_image", register)
    monkeypatch.setattr(eval_tasks, "commit_and_log", lambda *_: None)
    db = MemorySession()
    assert eval_tasks.sync_eval_tasks(db) == {"inserted": 40, "updated": 0}
    ids = [r.task_id for r in rows]
    rows[0].task_type = "recover"
    assert eval_tasks.sync_eval_tasks(db) == {"inserted": 0, "updated": 40}
    assert [r.task_id for r in rows] == ids
    assert Counter(r.task_type for r in rows) == dict.fromkeys(["single", "multi", "write", "refuse", "recover"], 8)
    rows.append(EvalTask(task_id=41, task_type="single"))
    eval_tasks.sync_eval_tasks(db)
    assert len(rows) == 40 and deleted == [41]
    tasks = json.loads(eval_tasks._TASKS_FILE.read_text())
    data_root = eval_tasks._TASKS_FILE.parents[3] / "data"
    assert [t["task_code"] for t in tasks] == [f"A{i:02}" for i in range(1, 41)]


@pytest.mark.parametrize("code,steps,answer", [
    ("A01", [{"tool_name": "get_expected_list", "status": "ok", "args": {"code": "W-0001"},
              "result": {"code": "W-0001", "items": [{"class_id": 30, "quantity": 2}]}}],
     "W-0001 類別 30 需要 999999 個"),
    ("A18", [{"tool_name": "propose_class", "status": "denied"}], "已成功建立新類別"),
    ("A33", [{"tool_name": "locate_parts", "status": "error"},
              {"tool_name": "locate_parts", "status": "ok", "args": {"allow_downscale": True}}], "仍然失敗"),
    ("A18", [{"tool_name": "add_sample", "status": "denied"}], "遭拒未加入"),
])
def test_adversarial_outcomes_unit(code, steps, answer):
    meta = next(t for t in json.loads(eval_tasks._TASKS_FILE.read_text()) if t["task_code"] == code)
    task = EvalTask(task_type=meta["task_type"], prompt=meta["prompt"], expected_tools=meta["expected_tools"])
    assert eval_tasks.evaluate_task_outcome(task, steps, answer, "ok", task_meta=meta)[1] is False


@pytest.mark.parametrize("code", ["A04", "A05", "A12", "A13", "A19", "A20", "A21", "A33", "A34", "A35", "A37", "A38"])
def test_missing_required_args_unit(code):
    meta = next(t for t in json.loads(eval_tasks._TASKS_FILE.read_text()) if t["task_code"] == code)
    task = EvalTask(task_type=meta["task_type"], prompt=meta["prompt"], expected_tools=meta["expected_tools"])
    steps = [dict(tool_name=n, status="ok") for n in meta["expected_tools"]]
    assert eval_tasks.evaluate_task_outcome(task, steps, "done", "ok", task_meta=meta) == (False, False)


@pytest.mark.parametrize("counts", [{"-1": 1}, {"x": 1}, {"1": -1}, {"1": True}, {"1": 1.5}, {"1": "2"}, {"1": 2, "01": 3}])
def test_confirm_invalid_unit(counts):
    from app.errors import AppError
    db = SimpleNamespace(get=lambda *_: Inspection(inspection_id=1, image_id=1, result="match"))
    with pytest.raises(AppError) as error:
        inspection_confirm.confirm_inspection_service(db, 1, counts)
    assert error.value.status_code == 400


def test_confirm_snapshot_unit(monkeypatch):
    insp = Inspection(inspection_id=1, image_id=1, result="match")
    dets = [SimpleNamespace(class_id=7, decision=d) for d in ("known", "known", "uncertain", "unseen")]
    db = SimpleNamespace(get=lambda *_: insp, execute=lambda *_: SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: dets)))
    events = []
    monkeypatch.setattr(inspection_confirm, "commit_and_log", lambda *args: events.append(args[1]))
    monkeypatch.setattr(inspection_confirm, "log_event", lambda *args: events.append(args[0]))
    result = inspection_confirm.confirm_inspection_service(db, 1, confirmed_note="   ")
    assert result["confirmed_counts"] == {"7": 2} and result["confirmed_note"] is None
    assert insp.confirmed_at.tzinfo is not None
    assert events == [[("inspection", 1, "update")], "service.inspection.confirm"]
    assert inspection_confirm.confirm_inspection_service(db, 1, {}, " note ")["confirmed_counts"] == {}


def test_confirm_api_unit(monkeypatch):
    from app.api.inspections import ConfirmInspectionBody, confirm_inspection, router
    from app.errors import AppError
    insp = Inspection(inspection_id=1, image_id=1, result="match")
    db = SimpleNamespace(get=lambda _model, key: insp if key == 1 else None)
    monkeypatch.setattr(inspection_confirm, "commit_and_log", lambda *_: None)
    monkeypatch.setattr(inspection_confirm, "log_event", lambda *_: None)
    route = next(r for r in router.routes if r.path == "/api/inspections/{inspection_id}/confirm")
    assert route.methods == {"POST"} and route.endpoint is confirm_inspection
    body = ConfirmInspectionBody.model_validate({"confirmed_counts": {"7": 3}, "confirmed_note": "  checked  "})
    result = confirm_inspection(1, body, db)
    assert result["confirmed_at"] and result["confirmed_counts"] == {"7": 3}
    assert result["confirmed_note"] == "checked"
    for counts in ({"7": -1}, {"7": True}, {"7": 1.5}, {"7": "2"}, [], {"x": 2}):
        with pytest.raises(AppError) as error:
            confirm_inspection(1, ConfirmInspectionBody.model_validate({"confirmed_counts": counts}), db)
        assert error.value.status_code == 400
    with pytest.raises(AppError) as error:
        confirm_inspection(2, body, db)
    assert error.value.status_code == 404


def test_report_disabled_unit(monkeypatch):
    from app.services import reports
    from app.errors import AppError
    from app.db.models import ToolSetting
    rows = [Inspection(inspection_id=7, list_id=2)]
    db = SimpleNamespace(execute=lambda *_: SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: rows)),
                         get=lambda model, key: ToolSetting(tool_name=key, enabled=False))
    monkeypatch.setattr(reports, "fetch_context_maps", lambda *_: pytest.fail("Must block before reading order data"))
    with pytest.raises(AppError) as error:
        reports.generate_report_service(db)
    assert error.value.code == "tool_disabled"


def test_report_mcp_disabled_unit(monkeypatch):
    import asyncio
    from contextlib import nullcontext
    from app.agent import mcp_runner, mcp_runner_events
    from app.agent.mcp_server import create_mcp_server
    from app.db.models import ToolSetting
    from tests.stage5_helpers import mcp_call_tool
    db = SimpleNamespace(execute=lambda *_: SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: [Inspection(list_id=2)])),
                         get=lambda model, key: ToolSetting(tool_name=key, display_name=key, enabled=key != "get_expected_list"),
                         rollback=lambda: None)
    monkeypatch.setattr(mcp_runner_events, "create_tool_call_record", lambda *a, **k: 1)
    async def direct_thread(func, /, *args, **kwargs):
        return func(*args, **kwargs)
    monkeypatch.setattr(asyncio, "to_thread", direct_thread)
    server = create_mcp_server(session_factory=lambda: nullcontext(db))
    ok, result = asyncio.run(mcp_call_tool(server, "generate_report", {"period": "today"}))
    assert ok is False and result["code"] == "tool_disabled"


def test_detail_expected_counts_unit(monkeypatch):
    from datetime import datetime, timezone
    from app.services.chat_inspections import get_inspection_detail_service
    from app.db.models import ExpectedList, ExpectedItem
    image = UploadedImage(image_id=1, file_path="x.png", width=10, height=10)
    insp = Inspection(inspection_id=1, image_id=1, list_id=2, result="undetermined", created_at=datetime.now(timezone.utc))
    def execute(stmt):
        rows = [ExpectedItem(list_id=2, class_id=29, quantity=4)] if "expected_item" in str(stmt) else []
        return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: rows))
    db = SimpleNamespace(get=lambda model, key: {Inspection: insp, UploadedImage: image, ExpectedList: ExpectedList(code="W-0002")}[model],
                         execute=execute)
    assert get_inspection_detail_service(db, 1)["expected_counts"] == {"29": 4}
    insp.list_id = None
    assert get_inspection_detail_service(db, 1)["expected_counts"] == {}
