"""list_classes 唯讀工具：類別目錄摘要、單一類別細節、找不到類別與停用阻斷。"""

from __future__ import annotations

import asyncio
import json

from sqlalchemy import func, select

from app.agent.mcp_server import PartInspectorMCPServer
from app.applog import request_id_var
from app.db.models import PartClass, SampleImage, ToolCall
from app.db.session import get_session_factory, seed_initial_data
from app.services.tool_audit import set_tool_enabled_service
from tests.stage5_helpers import mcp_call_tool, mcp_rpc


def _active_class_sample_counts() -> dict[int, int]:
    with get_session_factory()() as db:
        cids = db.execute(select(PartClass.class_id).where(PartClass.status == "active")).scalars().all()
        rows = db.execute(
            select(SampleImage.class_id, func.count()).group_by(SampleImage.class_id)
        ).all()
    counts = {int(cid): int(n) for cid, n in rows}
    return {int(cid): counts.get(int(cid), 0) for cid in cids}


def test_list_classes_summary_detail_and_errors(monkeypatch) -> None:
    # No real vision-model call in tests.
    monkeypatch.setattr("app.agent.mcp_catalog_tool.describe_class_appearance", lambda db, cid: "圓形白色零件")
    tok = request_id_var.set("pytest-list-classes")
    with get_session_factory()() as db:
        seed_initial_data(db)
    expected = _active_class_sample_counts()
    first_cid = min(expected)
    server = PartInspectorMCPServer()

    async def _run() -> None:
        listed = await mcp_rpc(server, "tools/list", req_id=1)
        assert "list_classes" in {t["name"] for t in listed["tools"]}

        ok, summary = await mcp_call_tool(server, "list_classes", {}, req_id=2)
        assert ok, summary
        assert summary["class_count"] == len(expected)
        assert {c["class_id"]: c["sample_count"] for c in summary["classes"]} == expected
        assert summary["sample_count"] == sum(expected.values())
        for item in summary["classes"]:
            assert item["needs_more_samples"] == (item["sample_count"] < 3)
            assert 0 < item["threshold_pct"] <= 100
            assert item["origin"] in {"dataset", "approved_new_class"}
            assert all(c["similarity_pct"] >= summary["confusion_threshold_pct"] for c in item["confusable_with"])
            assert all(c["class_id"] != item["class_id"] for c in item["confusable_with"])
        # The model only gets verifiable numbers: no file paths, URLs or invented part names.
        raw = json.dumps(summary, ensure_ascii=False)
        assert "/api/files" not in raw and "file_path" not in raw and "name" not in raw

        ok_d, detail = await mcp_call_tool(server, "list_classes", {"class_id": first_cid}, req_id=3)
        assert ok_d, detail
        assert detail["class"]["class_id"] == first_cid
        assert detail["class"]["appearance"] == "圓形白色零件"
        assert detail["class"]["sample_count"] == expected[first_cid]
        assert len(detail["class"]["confusable_with"]) <= 5

        ok_m, missing = await mcp_call_tool(server, "list_classes", {"class_id": 999999}, req_id=4)
        assert not ok_m and missing["code"] == "class_not_found"

    try:
        asyncio.run(_run())
        with get_session_factory()() as db:
            last = db.execute(
                select(ToolCall).where(ToolCall.tool_name == "list_classes").order_by(ToolCall.call_id.desc())
            ).scalars().first()
            assert last is not None and last.status == "error"
    finally:
        request_id_var.reset(tok)


def test_list_classes_blocked_when_disabled() -> None:
    tok = request_id_var.set("pytest-list-classes-off")
    with get_session_factory()() as db:
        seed_initial_data(db)
        set_tool_enabled_service(db, "list_classes", enabled=False)
    server = PartInspectorMCPServer()
    try:
        listed = asyncio.run(mcp_rpc(server, "tools/list", req_id=1))
        assert "list_classes" not in {t["name"] for t in listed["tools"]}
        ok, res = asyncio.run(mcp_call_tool(server, "list_classes", {}, req_id=2))
        assert not ok and res["code"] == "tool_disabled"
    finally:
        with get_session_factory()() as db:
            set_tool_enabled_service(db, "list_classes", enabled=True)
        request_id_var.reset(tok)
