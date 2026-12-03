"""階段 5 直接呼叫實測腳本：stdio MCP 握手、八個工具、九種失敗、停用與核准流程。"""

from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path

from sqlalchemy import select

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from disesfgewuAgent import MCPClient  # noqa: E402

from app.agent.mcp_server import PartInspectorMCPServer  # noqa: E402
from app.applog import log_error, log_event, request_id_var  # noqa: E402
from app.config import get_settings  # noqa: E402
from app.db.models import PartClass  # noqa: E402
from app.db.session import get_engine, get_session_factory  # noqa: E402
from app.services.approval import decide_approval_service  # noqa: E402
from app.services.tool_audit import ToolExecutionContext, set_tool_enabled_service, use_tool_context  # noqa: E402
from tests.stage5_helpers import (  # noqa: E402
    cleanup_added_sample,
    cleanup_created_class,
    cleanup_inspection_and_deps,
    cleanup_uploaded_image_and_deps,
    create_temp_candidate,
    make_rollback_session_factory,
    make_synthetic_image,
    mcp_call_tool,
    mcp_rpc,
)


async def _stdio_smoke() -> list[str]:
    cmd = [sys.executable, "-m", "app.agent.mcp_server"]
    async with MCPClient(
        "part_inspector",
        command=cmd,
        cwd=str(BACKEND_DIR),
        env={"APP_REQUEST_ID": request_id_var.get() or "stage5-mcp-verify"},
        inheritEnv=True,
    ) as mcp:
        tools = await mcp.listTools()
        return [str(t["name"]) for t in tools]


async def _run_all() -> dict[str, object]:
    server = PartInspectorMCPServer()
    sf = get_session_factory()
    summary: dict[str, object] = {}

    # 0. 真實 MCP stdio 子程序握手與 tools/list
    stdio_names = await _stdio_smoke()
    summary["stdio_tools"] = stdio_names

    # 1. 六個唯讀工具成功呼叫
    created_insps: list[int] = []
    ok_loc, loc = await mcp_call_tool(server, "locate_parts", {"image_id": 1, "find_mode": "all"}, req_id=1)
    created_insps.append(int(loc["inspection_id"]))
    ok_cls, cls_res = await mcp_call_tool(
        server, "classify_parts", {"inspection_id": int(loc["inspection_id"]), "expected_list_code": "W-0002"}, req_id=2
    )
    ok_sim, sim_res = await mcp_call_tool(server, "find_similar", {"detection_id": 1}, req_id=3)
    ok_exp, exp_res = await mcp_call_tool(server, "get_expected_list", {"code": "W-0002"}, req_id=4)
    ok_rep, rep_res = await mcp_call_tool(
        server, "generate_report", {"start_date": "2020-01-01", "end_date": "2099-12-31"}, req_id=5
    )
    ok_q, q_res = await mcp_call_tool(server, "query_tool_calls", {"tool_name": "locate_parts", "page_size": 5}, req_id=6)
    summary["read_tools_ok"] = all([ok_loc, ok_cls, ok_sim, ok_exp, ok_rep, ok_q])
    summary["read_report_file"] = rep_res.get("file_path")

    # 2. 九種失敗情況（含 >2000px 縮小重試）
    big_id, big_path = make_synthetic_image((2200, 1650), use_scene_copy=True)
    blank_id, blank_path = make_synthetic_image((640, 480), use_scene_copy=False)
    with sf() as db:
        sim_cand, _d, sim_img, sim_path = create_temp_candidate(db, similarity=0.92, near_class_id=30)

    failures: dict[str, object] = {}
    try:
        with use_tool_context(ToolExecutionContext()):
            _, e1 = await mcp_call_tool(server, "locate_parts", {"image_id": big_id}, req_id=10)
            ok1r, r1r = await mcp_call_tool(server, "locate_parts", {"image_id": big_id, "allow_downscale": True}, req_id=11)
            failures["1_image_too_large"] = e1["code"]
            failures["1_downscale_retry_ok"] = ok1r and r1r["count"] >= 1
            _, e2 = await mcp_call_tool(server, "locate_parts", {"image_id": blank_id}, req_id=12)
            failures["2_no_parts_found"] = e2["code"]
            _, e3 = await mcp_call_tool(server, "locate_parts", {"image_id": 1, "find_mode": "example", "example_bbox": [10, 10, 8, 8]}, req_id=13)
            failures["3_example_too_small"] = e3["code"]

        _, e5 = await mcp_call_tool(server, "get_expected_list", {"code": "W-9999"}, req_id=14)
        failures["5_expected_not_found"] = {"code": e5["code"], "hint": e5["fix_hint"]}
        _, e6 = await mcp_call_tool(server, "generate_report", {"start_date": "2000-01-01", "end_date": "2000-01-02"}, req_id=15)
        failures["6_no_inspections"] = e6["code"]
        _, e7 = await mcp_call_tool(server, "propose_class", {"candidate_id": sim_cand}, req_id=16)
        failures["7_too_similar"] = e7["code"]
        _, e8 = await mcp_call_tool(server, "add_sample", {"detection_id": 1, "class_id": 999999}, req_id=17)
        failures["8_class_not_found"] = e8["code"]
        _, e9 = await mcp_call_tool(server, "find_similar", {"detection_id": 999999}, req_id=18)
        failures["9_record_not_found"] = e9["code"]

        with get_engine().connect() as conn:
            tx = conn.begin()
            try:
                rb_sf = make_rollback_session_factory(conn)
                rb_srv = PartInspectorMCPServer(session_factory=rb_sf)
                with rb_sf() as db:
                    for p in db.execute(select(PartClass)).scalars().all():
                        p.status = "merged"
                    db.flush()
                _, e4 = await mcp_call_tool(rb_srv, "classify_parts", {"inspection_id": 1}, req_id=19)
                failures["4_no_classes_yet"] = e4["code"]
            finally:
                tx.rollback()
    finally:
        with sf() as db:
            for iid in created_insps:
                cleanup_inspection_and_deps(db, iid)
            cleanup_uploaded_image_and_deps(db, big_id, big_path)
            cleanup_uploaded_image_and_deps(db, blank_id, blank_path)
            cleanup_uploaded_image_and_deps(db, sim_img, sim_path)

    # 3. 停用工具與重試上限
    with sf() as db:
        set_tool_enabled_service(db, "find_similar", enabled=False)
    try:
        listed = await mcp_rpc(server, "tools/list", req_id=20)
        _, edis = await mcp_call_tool(server, "find_similar", {"detection_id": 1}, req_id=21)
        summary["disabled_tool_filtered"] = "find_similar" not in {t["name"] for t in listed["tools"]}
        summary["disabled_tool_error"] = edis["code"]
    finally:
        with sf() as db:
            set_tool_enabled_service(db, "find_similar", enabled=True)

    with use_tool_context(ToolExecutionContext()):
        for r in range(3):
            await mcp_call_tool(server, "get_expected_list", {"code": "W-NONE"}, req_id=30 + r)
        _, ecap = await mcp_call_tool(server, "get_expected_list", {"code": "W-NONE"}, req_id=33)
        summary["retry_cap_error"] = ecap["code"]

    # 4. 寫入工具人工核准（拒絕、逾時、核准建立類別＋加入樣本）
    with sf() as db:
        cand_id, det_id, img_id, img_path = create_temp_candidate(db, similarity=0.52, near_class_id=30)
    new_cls_id: int | None = None
    added_sid: int | None = None
    try:
        with use_tool_context(ToolExecutionContext(approval_timeout_seconds=0.2)):
            _, eto = await mcp_call_tool(server, "propose_class", {"candidate_id": cand_id}, req_id=40)
        aids: list[int] = []

        async def _drive(tname: str, args: dict, approved: bool, rid: int):
            ctx = ToolExecutionContext(on_approval_required=lambda ev: aids.append(int(ev["approval_id"])))
            with use_tool_context(ctx):
                task = asyncio.create_task(mcp_call_tool(server, tname, args, req_id=rid))
                while not aids:
                    await asyncio.sleep(0.02)
                aid = aids.pop(0)
                with sf() as db:
                    decide_approval_service(db, aid, approved=approved)
                return await task

        ok_r, er = await _drive("propose_class", {"candidate_id": cand_id}, False, 41)
        ok_a, ra = await _drive("propose_class", {"candidate_id": cand_id}, True, 42)
        new_cls_id = int(ra["class_id"])
        ok_sa, rsa = await _drive("add_sample", {"detection_id": det_id, "class_id": 30}, True, 43)
        added_sid = int(rsa["sample_id"])
        summary["write_tools"] = {
            "timeout": eto["code"],
            "reject": (not ok_r and er["code"]),
            "approve_class_id": new_cls_id,
            "add_sample_id": added_sid,
        }
    finally:
        with sf() as db:
            if added_sid is not None:
                cleanup_added_sample(db, added_sid, 30)
            if new_cls_id is not None:
                cleanup_created_class(db, new_cls_id)
            cleanup_uploaded_image_and_deps(db, img_id, img_path)

    summary["failures"] = failures
    return summary


def main() -> int:
    t0 = time.perf_counter()
    tok = request_id_var.set("stage5-mcp-verify")
    try:
        res = asyncio.run(_run_all())
        log_event("script.verify_stage5_mcp", None, res, (time.perf_counter() - t0) * 1000)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0
    except BaseException as exc:
        log_error("script.verify_stage5_mcp", None, exc, (time.perf_counter() - t0) * 1000)
        raise
    finally:
        request_id_var.reset(tok)


if __name__ == "__main__":
    raise SystemExit(main())
