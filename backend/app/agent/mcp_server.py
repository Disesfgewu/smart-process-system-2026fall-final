"""零件檢驗助理 MCP 伺服器：計畫書八個工具加上 list_classes 類別目錄查詢（SPEC 第 6.1–6.3 節）。"""

from __future__ import annotations

import asyncio
import os
import sys
from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from disesfgewuAgent import IRREVERSIBLE, REVERSIBLE, MCPServer

from app.agent.mcp_catalog_tool import register_catalog_tool
from app.agent.mcp_runner import execute_read_tool, execute_write_tool
from app.agent.tool_schemas import TOOL_SCHEMAS
from app.applog import log_event, request_id_var, setup_logging
from app.db.session import get_session_factory
from app.services.candidate import approve_candidate_service, validate_propose_class_service
from app.services.sample_ops import add_detection_sample_service, validate_add_sample_service
from app.services.expected_list import query_expected_lists_service, resolve_classify_list_id
from app.services.inspection import classify_parts_service, find_similar_service, locate_parts_service
from app.services.reports import generate_report_service
from app.services.tool_audit import (  # noqa: E501
    get_enabled_tool_names, query_tool_calls_service, tool_context_var,
)


class PartInspectorMCPServer(MCPServer):
    """對外提供九個檢驗工具的 MCP 伺服器（動態過濾已停用工具並共用 services）。"""

    def __init__(
        self,
        session_factory: sessionmaker[Session] | None = None,
        tool_timeout: float = 660.0,
    ) -> None:
        super().__init__(
            name="part-inspector",
            version="0.1.0",
            instructions="零件檢驗助理 MCP 工具伺服器：負責零件定位、辨識、工單查詢、報表與核准入庫。",
            toolTimeout=tool_timeout,
        )
        self._session_factory = session_factory or get_session_factory()
        self._register_all_tools()

    async def _call(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        """覆寫 initialize / tools/list 以記錄跨行程日誌並過濾已停用工具。"""
        if method == "initialize":
            res = await super()._call(method, params)
            log_event("mcp.initialize", {"protocol": params.get("protocolVersion")}, {"server": self.name}, 0)
            return res
        if method == "tools/list":
            with self._session_factory() as db:
                enabled = get_enabled_tool_names(db)
            tools = [
                {
                    "name": spec.name,
                    "description": spec.description,
                    "inputSchema": spec.input_schema or {"type": "object", "properties": {}},
                }
                for spec in self._box.specs()
                if spec.name in enabled
            ]
            log_event("mcp.tools_list", None, {"count": len(tools), "tools": [t["name"] for t in tools]}, 0)
            return {"tools": tools}
        return await super()._call(method, params)

    def _register_all_tools(self) -> None:
        sf = self._session_factory
        register_catalog_tool(self, sf)

        @self.tool(
            name="locate_parts",
            description="找出照片中的零件。find_mode 可為 all（全部）、class（指定 class_id）或 example（依 example_bbox）。若照片過大（長邊 > 2000 像素），可設 allow_downscale=true 縮小後重試。",
            input_schema=TOOL_SCHEMAS["locate_parts"],
            effect=REVERSIBLE,
        )
        async def locate_parts(
            image_id: int,
            find_mode: str | None = "all",
            class_id: int | None = None,
            example_bbox: list[int] | None = None,
            allow_downscale: bool | None = False,
        ) -> dict[str, Any]:
            find_mode, allow_downscale = find_mode or "all", bool(allow_downscale)  # models send unused fields as null
            bbox_tuple: tuple[int, int, int, int] | None = None
            if example_bbox is not None:
                if len(example_bbox) != 4:
                    bbox_tuple = (0, 0, 1, 1)
                else:
                    bbox_tuple = (int(example_bbox[0]), int(example_bbox[1]), int(example_bbox[2]), int(example_bbox[3]))
            args = {
                "image_id": image_id,
                "find_mode": find_mode,
                "class_id": class_id,
                "example_bbox": example_bbox,
                "allow_downscale": allow_downscale,
            }
            ctx = tool_context_var.get()
            msg_id = ctx.message_id if ctx is not None else None
            return await asyncio.to_thread(
                execute_read_tool,
                sf,
                tool_name="locate_parts",
                arguments=args,
                fn=lambda db: locate_parts_service(
                    db,
                    image_id=int(image_id),
                    find_mode=str(find_mode),
                    class_id=int(class_id) if class_id is not None else None,
                    example_bbox=bbox_tuple,
                    allow_downscale=bool(allow_downscale),
                    message_id=msg_id,
                ),
            )

        @self.tool(
            name="classify_parts",
            description="辨識一次檢驗中的所有零件類別，並可選填工單編號 expected_list_code 比對數量。",
            input_schema=TOOL_SCHEMAS["classify_parts"],
            effect=REVERSIBLE,
        )
        async def classify_parts(
            inspection_id: int,
            expected_list_code: str | None = None,
        ) -> dict[str, Any]:
            args = {"inspection_id": inspection_id, "expected_list_code": expected_list_code}

            def _run(db: Session) -> dict[str, Any]:
                list_id = resolve_classify_list_id(db, int(inspection_id), expected_list_code)
                return classify_parts_service(db, inspection_id=int(inspection_id), expected_list_id=list_id)

            return await asyncio.to_thread(
                execute_read_tool, sf, tool_name="classify_parts", arguments=args, fn=_run
            )

        @self.tool(
            name="find_similar",
            description="依偵測編號 detection_id 或樣本編號 sample_id 找出最相近的 5 張樣本。",
            input_schema=TOOL_SCHEMAS["find_similar"],
            effect=REVERSIBLE,
        )
        async def find_similar(
            detection_id: int | None = None,
            sample_id: int | None = None,
        ) -> dict[str, Any]:
            args = {"detection_id": detection_id, "sample_id": sample_id}

            def _run(db: Session) -> dict[str, Any]:
                rows = find_similar_service(
                    db,
                    detection_id=int(detection_id) if detection_id is not None else None,
                    sample_id=int(sample_id) if sample_id is not None else None,
                    top_k=5,
                )
                return {"count": len(rows), "items": rows}

            return await asyncio.to_thread(
                execute_read_tool, sf, tool_name="find_similar", arguments=args, fn=_run
            )

        @self.tool(
            name="get_expected_list",
            description="依工單編號查詢應有的零件類別與數量；不給編號時列出所有工單與點交進度（各類別還差幾個），可用 class_id 找出含有某類別的工單。",
            input_schema=TOOL_SCHEMAS["get_expected_list"],
            effect=REVERSIBLE,
        )
        async def get_expected_list(code: str | None = None, class_id: int | None = None) -> dict[str, Any]:
            cid = int(class_id) if class_id is not None else None
            return await asyncio.to_thread(
                execute_read_tool,
                sf,
                tool_name="get_expected_list",
                arguments={"code": code, "class_id": cid},
                fn=lambda db: query_expected_lists_service(db, code=code, class_id=cid),
            )

        @self.tool(
            name="generate_report",
            description="依起訖日期或快捷期間（today / week / month）產生檢驗摘要與 CSV 報表下載位置。",
            input_schema=TOOL_SCHEMAS["generate_report"],
            effect=REVERSIBLE,
        )
        async def generate_report(
            start_date: str | None = None,
            end_date: str | None = None,
            period: str | None = "today",
        ) -> dict[str, Any]:
            eff_period = period or "today"
            args = {"start_date": start_date, "end_date": end_date, "period": eff_period}
            def _run(db: Session) -> dict[str, Any]:
                return generate_report_service(db, period=eff_period, start_date=start_date, end_date=end_date)
            return await asyncio.to_thread(
                execute_read_tool,
                sf,
                tool_name="generate_report",
                arguments=args,
                fn=_run,
            )

        @self.tool(
            name="query_tool_calls",
            description="查詢工具執行紀錄（可依期間、狀態與工具名稱篩選）。",
            input_schema=TOOL_SCHEMAS["query_tool_calls"],
            effect=REVERSIBLE,
        )
        async def query_tool_calls(
            period: str | None = None,
            start_date: str | None = None,
            end_date: str | None = None,
            status: str | None = None,
            tool_name: str | None = None,
            page: int | None = 1,
            page_size: int | None = 20,
        ) -> dict[str, Any]:
            page, page_size = page or 1, page_size or 20
            args = {
                "period": period,
                "start_date": start_date,
                "end_date": end_date,
                "status": status,
                "tool_name": tool_name,
                "page": page,
                "page_size": page_size,
            }
            return await asyncio.to_thread(
                execute_read_tool,
                sf,
                tool_name="query_tool_calls",
                arguments=args,
                fn=lambda db: query_tool_calls_service(
                    db,
                    period=period,
                    start_date=start_date,
                    end_date=end_date,
                    status=status,
                    tool_name=tool_name,
                    page=int(page),
                    page_size=int(page_size),
                ),
            )

        @self.tool(
            name="propose_class",
            description="將新零件候選送審以建立新類別（寫入資料，需經使用者核准）。",
            input_schema=TOOL_SCHEMAS["propose_class"],
            effect=IRREVERSIBLE,
        )
        async def propose_class(candidate_id: int) -> dict[str, Any]:
            cid = int(candidate_id)
            return await execute_write_tool(
                sf,
                tool_name="propose_class",
                action="create_class",
                arguments={"candidate_id": cid},
                candidate_id=cid,
                validate_fn=lambda db: validate_propose_class_service(db, cid),
                execute_fn=lambda db: approve_candidate_service(db, cid),
            )

        @self.tool(
            name="add_sample",
            description="把指定偵測到的零件裁切照片加入既有類別作為新樣本（寫入資料，需經使用者核准）。",
            input_schema=TOOL_SCHEMAS["add_sample"],
            effect=IRREVERSIBLE,
        )
        async def add_sample(detection_id: int, class_id: int) -> dict[str, Any]:
            did, cid = int(detection_id), int(class_id)
            return await execute_write_tool(
                sf,
                tool_name="add_sample",
                action="add_sample",
                arguments={"detection_id": did, "class_id": cid},
                candidate_id=None,
                validate_fn=lambda db: validate_add_sample_service(db, did, cid),
                execute_fn=lambda db: add_detection_sample_service(db, did, cid),
            )


def create_mcp_server(session_factory: sessionmaker[Session] | None = None) -> PartInspectorMCPServer:
    """建立九個工具皆已註冊的 PartInspectorMCPServer 實例。"""
    return PartInspectorMCPServer(session_factory=session_factory)


if __name__ == "__main__":
    # stdio 傳輸時先將一般 stdout 導向 stderr，確保 JSON-RPC 管道純淨且跨行程繼承 request_id
    raw_stdout = sys.stdout.buffer
    sys.stdout = sys.stderr
    req_id = (os.environ.get("APP_REQUEST_ID") or "").strip() or "mcp-stdio"
    tok = request_id_var.set(req_id)
    setup_logging()
    log_event("mcp.stdio.start", {"transport": "stdio"}, {"status": "ready"}, 0)
    try:
        server = create_mcp_server()
        asyncio.run(server.serveStdio(stdout=raw_stdout))
    finally:
        log_event("mcp.stdio.stop", {"transport": "stdio"}, {"status": "stopped"}, 0)
        request_id_var.reset(tok)
