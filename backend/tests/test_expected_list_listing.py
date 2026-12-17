"""查詢工單工具：不帶編號列出工單、依類別篩選，帶編號仍查單一工單。"""

from __future__ import annotations

import asyncio

from sqlalchemy import select

from app.agent.mcp_server import PartInspectorMCPServer
from app.applog import request_id_var
from app.db.models import ExpectedItem, ExpectedList
from app.db.session import get_session_factory
from app.services.expected_list import list_expected_lists_service
from tests.stage5_helpers import mcp_call_tool


def test_list_and_filter_expected_lists() -> None:
    with get_session_factory()() as db:
        codes = list(db.execute(select(ExpectedList.code).order_by(ExpectedList.code)).scalars().all())
        item = db.execute(select(ExpectedItem).order_by(ExpectedItem.list_id, ExpectedItem.class_id)).scalars().first()
        assert codes and item is not None
        everything = list_expected_lists_service(db)
        assert [o["code"] for o in everything["orders"]] == codes and everything["order_count"] == len(codes)
        cid = int(item.class_id)
        filtered = list_expected_lists_service(db, class_id=cid)
        assert filtered["class_id"] == cid and 0 < filtered["order_count"] <= len(codes)
        assert all(any(i["class_id"] == cid for i in o["items"]) for o in filtered["orders"])
        assert list_expected_lists_service(db, class_id=999999)["orders"] == []


def test_tool_lists_without_code_and_keeps_single_lookup() -> None:
    tok = request_id_var.set("pytest-expected-list-listing")
    server = PartInspectorMCPServer()

    async def run() -> None:
        ok, listing = await mcp_call_tool(server, "get_expected_list", {}, req_id=1)
        assert ok and listing["order_count"] > 0
        # Models often send unused optional fields as null.
        ok_null, by_null = await mcp_call_tool(server, "get_expected_list", {"code": None, "class_id": None}, req_id=4)
        assert ok_null and by_null["order_count"] == listing["order_count"]
        code = listing["orders"][0]["code"]
        ok_one, one = await mcp_call_tool(server, "get_expected_list", {"code": code}, req_id=2)
        assert ok_one and one["code"] == code and "items" in one
        ok_blank, blank = await mcp_call_tool(server, "get_expected_list", {"code": ""}, req_id=3)
        assert not ok_blank and blank["code"] == "expected_list_not_found"

    try:
        asyncio.run(run())
    finally:
        request_id_var.reset(tok)


def test_optional_tool_fields_accept_null() -> None:
    """Models often send unused optional fields as null; the agent library must not reject them."""
    from disesfgewuAgent.tools import validate_input

    from app.agent.tool_schemas import TOOL_SCHEMAS

    for name, schema in TOOL_SCHEMAS.items():
        required = set(schema.get("required", []))
        for field, spec in schema.get("properties", {}).items():
            if field not in required:
                assert not validate_input({field: None}, {"type": "object", "properties": {field: spec}}), (name, field)


def test_listing_step_summary_counts_orders():
    from app.services.tool_audit import summarize_tool_step

    assert summarize_tool_step("get_expected_list", {"order_count": 3, "orders": []}) == "列出工單共 3 張"
    assert summarize_tool_step("get_expected_list", {"order_count": 2, "orders": [], "class_id": 9}) == "含類別 9 的工單共 2 張"
    assert summarize_tool_step("get_expected_list", {"code": "A", "items": [{}, {}]}) == "工單 A 共需 2 種零件"
