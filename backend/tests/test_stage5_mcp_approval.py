"""階段 5 整合測試（下）：工具停用封鎖、重試上限、密鑰遮罩與寫入核准流程。"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

from sqlalchemy import func, select

from disesfgewuAgent import MCPClient

from app.agent.mcp_server import PartInspectorMCPServer
from app.applog import _redact_text, request_id_var
from app.db.models import Approval, Candidate, ClassPrototypeVits14, PartClass, SampleImage, ToolCall
from app.db.session import get_session_factory
from app.services.approval import decide_approval_service
from app.services.inspection_classify import commit_and_log
from app.services.tool_audit import (
    ToolExecutionContext,
    create_tool_call_record,
    set_tool_enabled_service,
    use_tool_context,
)
from tests.stage5_helpers import (
    cleanup_added_sample,
    cleanup_created_class,
    cleanup_uploaded_image_and_deps,
    create_temp_candidate,
    get_first_active_class_id,
    mcp_call_tool,
    mcp_rpc,
)

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_disabled_tool_retry_cap_and_redaction() -> None:
    tok = request_id_var.set("pytest-s5-guards")
    server = PartInspectorMCPServer()
    sf = get_session_factory()

    with sf() as db:
        set_tool_enabled_service(db, "find_similar", enabled=False)

    async def _run() -> None:
        listed = await mcp_rpc(server, "tools/list", req_id=1)
        assert "find_similar" not in {t["name"] for t in listed["tools"]}

        ok_dis, err_dis = await mcp_call_tool(server, "find_similar", {"detection_id": 1}, req_id=2)
        assert not ok_dis and err_dis["code"] == "tool_disabled"

        with use_tool_context(ToolExecutionContext()):
            for attempt in range(1, 4):
                ok_r, err_r = await mcp_call_tool(server, "get_expected_list", {"code": "W-NONE"}, req_id=10 + attempt)
                assert not ok_r and err_r["code"] == "expected_list_not_found"
            ok_cap, err_cap = await mcp_call_tool(server, "get_expected_list", {"code": "W-NONE"}, req_id=14)
            assert not ok_cap and err_cap["code"] == "max_retries_exceeded"
            ok_diff, exp_diff = await mcp_call_tool(server, "get_expected_list", {"code": "W-0002"}, req_id=15)
            assert ok_diff and exp_diff["code"] == "W-0002"

        async with MCPClient(
            "part_inspector_test",
            command=[sys.executable, "-m", "app.agent.mcp_server"],
            cwd=str(REPO_ROOT / "backend"),
            env={"APP_REQUEST_ID": "pytest-s5-stdio"},
            inheritEnv=True,
        ) as mcp:
            stdio_tools = await mcp.listTools()
            assert "find_similar" not in {t["name"] for t in stdio_tools}

        secret_probe = "sk-ant-test-secret-1234567890"
        await mcp_call_tool(server, "get_expected_list", {"code": secret_probe}, req_id=20)
        assert "[REDACTED]" in _redact_text(secret_probe)
        with sf() as db:
            latest = db.execute(select(ToolCall).order_by(ToolCall.call_id.desc()).limit(1)).scalars().first()
            assert latest is not None and secret_probe not in json.dumps(latest.arguments)

    try:
        asyncio.run(_run())
    finally:
        with sf() as db:
            set_tool_enabled_service(db, "find_similar", enabled=True)
        request_id_var.reset(tok)


def test_write_tool_approval_approve_reject_and_timeout() -> None:
    tok = request_id_var.set("pytest-s5-approval")
    server = PartInspectorMCPServer()
    sf = get_session_factory()
    with sf() as db:
        target_cid = get_first_active_class_id(db)
        cand_id, det_id, img_id, img_path = create_temp_candidate(db, similarity=0.52, near_class_id=target_cid)
        before_cls = int(db.execute(select(func.count()).select_from(PartClass)).scalar_one())
        before_samp = int(db.execute(select(func.count()).select_from(SampleImage).where(SampleImage.class_id == target_cid)).scalar_one())

    created_class_id: int | None = None
    added_sample_id: int | None = None

    async def _run() -> None:
        with use_tool_context(ToolExecutionContext(approval_timeout_seconds=0.2)):
            ok_to, err_to = await mcp_call_tool(server, "propose_class", {"candidate_id": cand_id}, req_id=1)
            assert not ok_to and err_to["code"] == "approval_timeout"
        with sf() as db:
            assert db.get(Candidate, cand_id).status == "pending"
            assert int(db.execute(select(func.count()).select_from(PartClass)).scalar_one()) == before_cls

        pending_aids: list[int] = []

        async def _trigger_and_decide(tool_name: str, args: dict, *, approved: bool, rid: int):
            with sf() as db:
                snap_cls = int(db.execute(select(func.count()).select_from(PartClass)).scalar_one())
            ctx = ToolExecutionContext(on_approval_required=lambda ev: pending_aids.append(int(ev["approval_id"])))
            with use_tool_context(ctx):
                task = asyncio.create_task(mcp_call_tool(server, tool_name, args, req_id=rid))
                try:
                    for _ in range(100):
                        if pending_aids:
                            break
                        await asyncio.sleep(0.02)
                    assert pending_aids, "預期觸發 on_approval_required"
                    aid = pending_aids.pop(0)
                    with sf() as db:
                        ap = db.get(Approval, aid)
                        tc = db.get(ToolCall, int(ap.call_id))
                        assert ap.status == "pending" and tc.status == "held"
                        assert int(db.execute(select(func.count()).select_from(PartClass)).scalar_one()) == snap_cls
                        decide_approval_service(db, aid, approved=approved)
                    return await task
                except BaseException:
                    task.cancel()
                    raise

        ok_rej, err_rej = await _trigger_and_decide("propose_class", {"candidate_id": cand_id}, approved=False, rid=2)
        assert not ok_rej and err_rej["code"] == "approval_denied"

        ok_app, res_app = await _trigger_and_decide("propose_class", {"candidate_id": cand_id}, approved=True, rid=3)
        assert ok_app
        nonlocal created_class_id
        created_class_id = int(res_app["class_id"])
        with sf() as db:
            assert db.get(PartClass, created_class_id) is not None
            assert db.get(Candidate, cand_id).status == "approved"
            assert db.get(ClassPrototypeVits14, created_class_id).sample_count == 1

        ok_ar, err_ar = await _trigger_and_decide("add_sample", {"detection_id": det_id, "class_id": target_cid}, approved=False, rid=4)
        assert not ok_ar and err_ar["code"] == "approval_denied"
        ok_aa, res_aa = await _trigger_and_decide("add_sample", {"detection_id": det_id, "class_id": target_cid}, approved=True, rid=5)
        assert ok_aa
        nonlocal added_sample_id
        added_sample_id = int(res_aa["sample_id"])
        with sf() as db:
            after_samp = int(db.execute(select(func.count()).select_from(SampleImage).where(SampleImage.class_id == target_cid)).scalar_one())
            assert after_samp == before_samp + 1
            assert db.get(ClassPrototypeVits14, target_cid).sample_count == after_samp

        with sf() as db:
            offline_cand_id, _offline_det_id, offline_img_id, offline_path = create_temp_candidate(db, similarity=0.45, near_class_id=target_cid)
            offline_call_id = create_tool_call_record(
                db, tool_name="propose_class", attempt_no=1, arguments={"candidate_id": offline_cand_id}, status="held"
            )
            offline_ap = Approval(call_id=offline_call_id, candidate_id=offline_cand_id, action="create_class", status="pending")
            db.add(offline_ap)
            db.flush()
            commit_and_log(db, [("approval", int(offline_ap.approval_id), "insert")])
            dec_res = decide_approval_service(db, int(offline_ap.approval_id), approved=True)
            assert dec_res["has_waiter"] is False and dec_res["approved"] is True
            refreshed_cand = db.get(Candidate, offline_cand_id)
            assert refreshed_cand.status == "approved" and refreshed_cand.result_class_id is not None
            offline_new_cls = int(refreshed_cand.result_class_id)
            assert db.get(PartClass, offline_new_cls) is not None
            cleanup_created_class(db, offline_new_cls)
            cleanup_uploaded_image_and_deps(db, offline_img_id, offline_path)

    try:
        asyncio.run(_run())
    finally:
        with sf() as db:
            if added_sample_id is not None:
                cleanup_added_sample(db, added_sample_id, target_cid)
            if created_class_id is not None:
                cleanup_created_class(db, created_class_id)
            cleanup_uploaded_image_and_deps(db, img_id, img_path)
        request_id_var.reset(tok)
