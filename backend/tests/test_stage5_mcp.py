"""階段 5 整合與架構測試（上）：MCP 讀取工具、九種失敗情況與程式行數／分層規範。"""

from __future__ import annotations

import asyncio
import re
from pathlib import Path

from sqlalchemy import select

from app.agent.mcp_server import PartInspectorMCPServer
from app.applog import request_id_var
from app.config import get_settings
from app.db.models import Detection, PartClass, SampleImage
from app.db.session import get_engine, get_session_factory
from app.services.tool_audit import ToolExecutionContext, build_step_key, use_tool_context
from tests.stage5_helpers import (
    cleanup_inspection_and_deps,
    cleanup_uploaded_image_and_deps,
    create_temp_candidate,
    get_first_active_class_id,
    get_scene_image_id,
    make_rollback_session_factory,
    make_synthetic_image,
    mcp_call_tool,
    mcp_rpc,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_APP = REPO_ROOT / "backend" / "app"
BACKEND_TESTS = REPO_ROOT / "backend" / "tests"


def test_mcp_protocol_and_six_read_tools() -> None:
    tok = request_id_var.set("pytest-s5-read")
    server = PartInspectorMCPServer()
    sf = get_session_factory()
    created_inspections: list[int] = []
    created_report: Path | None = None
    with sf() as db:
        scene_id = get_scene_image_id(db)

    async def _run() -> None:
        init = await mcp_rpc(server, "initialize", {"protocolVersion": "2025-06-18"}, req_id=1)
        assert init["serverInfo"]["name"] == "part-inspector"
        listed = await mcp_rpc(server, "tools/list", req_id=2)
        names = {t["name"] for t in listed["tools"]}
        assert names == {
            "locate_parts",
            "classify_parts",
            "find_similar",
            "get_expected_list",
            "generate_report",
            "query_tool_calls",
            "list_classes",
            "propose_class",
            "add_sample",
        }

        ok1, loc_all = await mcp_call_tool(server, "locate_parts", {"image_id": scene_id, "find_mode": "all"}, req_id=3)
        assert ok1 and loc_all["count"] >= 1
        created_inspections.append(int(loc_all["inspection_id"]))

        ok2, cls_res = await mcp_call_tool(
            server,
            "classify_parts",
            {"inspection_id": int(loc_all["inspection_id"]), "expected_list_code": "W-0002"},
            req_id=4,
        )
        assert ok2 and cls_res["result"] in {"match", "mismatch", "undetermined"}

        bbox = loc_all["detections"][0]["bbox"]
        det_id_for_sim = int(loc_all["detections"][0]["detection_id"])
        detected_cid = next((int(d["class_id"]) for d in cls_res.get("detections", []) if d.get("class_id") is not None), None)
        with sf() as db:
            if detected_cid is None:
                detected_cid = get_first_active_class_id(db)
            sample_id_for_sim = int(db.execute(select(SampleImage.sample_id).order_by(SampleImage.sample_id.asc()).limit(1)).scalar_one())

        ok_cls, loc_cls = await mcp_call_tool(
            server, "locate_parts", {"image_id": scene_id, "find_mode": "class", "class_id": detected_cid}, req_id=5
        )
        assert ok_cls and loc_cls["count"] >= 1
        created_inspections.append(int(loc_cls["inspection_id"]))

        ok_ex, loc_ex = await mcp_call_tool(
            server, "locate_parts", {"image_id": scene_id, "find_mode": "example", "example_bbox": bbox}, req_id=6
        )
        assert ok_ex and loc_ex["count"] >= 1
        created_inspections.append(int(loc_ex["inspection_id"]))

        ok3, sim_det = await mcp_call_tool(server, "find_similar", {"detection_id": det_id_for_sim}, req_id=7)
        ok4, sim_sam = await mcp_call_tool(server, "find_similar", {"sample_id": sample_id_for_sim}, req_id=8)
        assert ok3 and sim_det["count"] == 5 and ok4 and sim_sam["count"] == 5

        ok5, exp_res = await mcp_call_tool(server, "get_expected_list", {"code": "W-0002"}, req_id=9)
        assert ok5 and exp_res["code"] == "W-0002" and exp_res["items"]

        ok6, rep_res = await mcp_call_tool(
            server, "generate_report", {"start_date": "2020-01-01", "end_date": "2099-12-31"}, req_id=10
        )
        assert ok6 and rep_res["total_rows"] >= 1
        nonlocal created_report
        created_report = get_settings().data_path / rep_res["file_path"]
        assert created_report.is_file()

        ok7, q_res = await mcp_call_tool(server, "query_tool_calls", {"tool_name": "get_expected_list", "status": "ok"}, req_id=11)
        assert ok7 and q_res["total"] >= 1

    try:
        asyncio.run(_run())
    finally:
        with sf() as db:
            for iid in created_inspections:
                cleanup_inspection_and_deps(db, iid)
        if created_report is not None:
            created_report.unlink(missing_ok=True)
        request_id_var.reset(tok)


def test_all_nine_failure_cases_and_downscale_retry() -> None:
    tok = request_id_var.set("pytest-s5-failures")
    server = PartInspectorMCPServer()
    sf = get_session_factory()
    big_img_id: int | None = None
    big_path: Path | None = None
    blank_img_id: int | None = None
    blank_path: Path | None = None
    sim_img_id: int | None = None
    sim_path: Path | None = None

    try:
        big_img_id, big_path = make_synthetic_image((2200, 1650), use_scene_copy=True)
        blank_img_id, blank_path = make_synthetic_image((640, 480), use_scene_copy=False)
        with sf() as db:
            near_cid = get_first_active_class_id(db)
            sim_cand_id, sim_det_id, sim_img_id, sim_path = create_temp_candidate(
                db, similarity=0.92, near_class_id=near_cid
            )
            sim_insp_id = int(db.get(Detection, sim_det_id).inspection_id)
            scene_id = get_scene_image_id(db)

        async def _run() -> None:
            with use_tool_context(ToolExecutionContext()) as ctx:
                ok1, err1 = await mcp_call_tool(server, "locate_parts", {"image_id": big_img_id}, req_id=1)
                assert not ok1 and err1["code"] == "image_too_large"
                assert "2000" in err1["fix_hint"]
                ok1_retry, res1_retry = await mcp_call_tool(
                    server, "locate_parts", {"image_id": big_img_id, "allow_downscale": True}, req_id=2
                )
                assert ok1_retry and res1_retry["count"] >= 1
                skey = build_step_key("locate_parts", {"image_id": big_img_id, "find_mode": "all"})
                assert ctx.consecutive_failures[skey] == 0

                ok2, err2 = await mcp_call_tool(server, "locate_parts", {"image_id": blank_img_id}, req_id=3)
                assert not ok2 and err2["code"] == "no_parts_found"

                ok3, err3 = await mcp_call_tool(
                    server,
                    "locate_parts",
                    {"image_id": scene_id, "find_mode": "example", "example_bbox": [10, 10, 8, 8]},
                    req_id=4,
                )
                assert not ok3 and err3["code"] == "example_box_too_small"

            ok5, err5 = await mcp_call_tool(server, "get_expected_list", {"code": "W-9999"}, req_id=5)
            assert not ok5 and err5["code"] == "expected_list_not_found"
            assert len(re.findall(r"W-\d{4}", err5["fix_hint"])) == 3

            ok6, err6 = await mcp_call_tool(
                server, "generate_report", {"start_date": "2000-01-01", "end_date": "2000-01-02"}, req_id=6
            )
            assert not ok6 and err6["code"] == "no_inspections_in_range"

            ok7, err7 = await mcp_call_tool(server, "propose_class", {"candidate_id": sim_cand_id}, req_id=7)
            assert not ok7 and err7["code"] == "too_similar_to_existing"
            assert str(near_cid) in err7["error_reason"] and str(near_cid) in err7["fix_hint"]

            ok8, err8 = await mcp_call_tool(server, "add_sample", {"detection_id": sim_det_id, "class_id": 999999}, req_id=8)
            assert not ok8 and err8["code"] == "class_not_found"

            for idx, (tname, args) in enumerate(
                [
                    ("find_similar", {"detection_id": 999999}),
                    ("classify_parts", {"inspection_id": 999999}),
                    ("propose_class", {"candidate_id": 999999}),
                ],
                start=9,
            ):
                ok9, err9 = await mcp_call_tool(server, tname, args, req_id=idx)
                assert not ok9 and err9["code"] == "record_not_found"

        asyncio.run(_run())
        engine = get_engine()
        with engine.connect() as conn:
            tx = conn.begin()
            try:
                rb_sf = make_rollback_session_factory(conn)
                rb_server = PartInspectorMCPServer(session_factory=rb_sf)
                with rb_sf() as db:
                    for pcls in db.execute(select(PartClass)).scalars().all():
                        pcls.status = "merged"
                    db.flush()
                ok4, err4 = asyncio.run(
                    mcp_call_tool(rb_server, "classify_parts", {"inspection_id": sim_insp_id}, req_id=12)
                )
                assert not ok4 and err4["code"] == "no_classes_yet"
            finally:
                tx.rollback()
    finally:
        with sf() as db:
            if big_img_id is not None and big_path is not None:
                cleanup_uploaded_image_and_deps(db, big_img_id, big_path)
            if blank_img_id is not None and blank_path is not None:
                cleanup_uploaded_image_and_deps(db, blank_img_id, blank_path)
            if sim_img_id is not None and sim_path is not None:
                cleanup_uploaded_image_and_deps(db, sim_img_id, sim_path)
        request_id_var.reset(tok)


def test_architecture_line_limits_and_layer_isolation() -> None:
    for py_file in (*BACKEND_APP.rglob("*.py"), *BACKEND_TESTS.rglob("*.py")):
        lines = py_file.read_text(encoding="utf-8").splitlines()
        assert len(lines) < 300, f"{py_file} 超過 300 行（目前 {len(lines)} 行）"

    for py_file in (BACKEND_APP / "agent").rglob("*.py"):
        src = py_file.read_text(encoding="utf-8")
        assert "db.add(" not in src and "db.delete(" not in src, f"{py_file} 不應在 agent 層直接異動資料庫"
