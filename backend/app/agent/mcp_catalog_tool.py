"""list_classes 工具註冊（計畫書八個工具之外新增的唯讀工具，與既有工具共用稽核與停用檢查）。"""

from __future__ import annotations

import asyncio
from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from disesfgewuAgent import REVERSIBLE, MCPServer

from app.agent.appearance import describe_class_appearance
from app.agent.mcp_runner import execute_read_tool
from app.agent.tool_schemas import TOOL_SCHEMAS
from app.services.class_catalog_tool import list_classes_tool_service


def register_catalog_tool(server: MCPServer, sf: sessionmaker[Session]) -> None:
    """在 MCP 伺服器上註冊 list_classes。"""

    @server.tool(
        name="list_classes",
        description=(
            "查詢使用中資料集有哪些零件類別與各類別的特徵（樣本數、判定門檻、容易混淆的類別），dataset 為使用中資料集名稱。"
            "帶 class_id 查詢單一類別時，另附 appearance：看樣本照片寫出的外觀描述。"
            "使用者問外觀、特徵或長什麼樣子時要帶 class_id。類別只有編號，沒有零件名稱或用途。不需要使用者提供照片。"
        ),
        input_schema=TOOL_SCHEMAS["list_classes"],
        effect=REVERSIBLE,
    )
    async def list_classes(class_id: int | None = None) -> dict[str, Any]:
        cid = int(class_id) if class_id is not None else None
        def run(db: Session) -> dict[str, Any]:
            payload = list_classes_tool_service(db, class_id=cid)
            if cid is not None:
                text = describe_class_appearance(db, cid)
                key = "appearance" if text else "appearance_unavailable"
                payload["class"][key] = text or "目前使用中的對話模型無法看圖描述外觀。"
            return payload

        return await asyncio.to_thread(
            execute_read_tool,
            sf,
            tool_name="list_classes",
            arguments={"class_id": cid},
            fn=run,
        )
