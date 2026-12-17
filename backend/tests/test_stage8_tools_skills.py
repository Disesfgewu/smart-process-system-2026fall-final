"""階段 8 工具權限、執行紀錄、兩個流程 Skill 與 NVIDIA Embedding 測試。"""

from __future__ import annotations

import asyncio
import re
from pathlib import Path

from fastapi.testclient import TestClient

from app.agent.mcp_server import PartInspectorMCPServer
from app.applog import log_event, request_id_var
from app.config import get_settings
from app.main import app
from app.services.tools_mgmt import TOOL_ORDER, get_skills_loader
from tests.stage5_helpers import mcp_rpc

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_stage8_tools_list_toggle_and_mcp_enforcement() -> None:
    tok = request_id_var.set("pytest-s8-tools")
    try:
        with TestClient(app) as client:
            res = client.get("/api/tools")
            assert res.status_code == 200, res.text
            items = res.json()["items"]
            assert [it["tool_name"] for it in items] == list(TOOL_ORDER)
            assert sum(1 for it in items if it["requires_approval"]) == 2

            miss = client.patch("/api/tools/no_such_tool", json={"enabled": False})
            assert miss.status_code == 404

            off_res = client.patch("/api/tools/find_similar", json={"enabled": False})
            assert off_res.status_code == 200, off_res.text
            assert off_res.json()["enabled"] is False

            async def _list_mcp_names() -> list[str]:
                srv = PartInspectorMCPServer()
                await mcp_rpc(srv, "initialize", {"protocolVersion": "2025-06-18"}, req_id=1)
                listed = await mcp_rpc(srv, "tools/list", {}, req_id=2)
                return [t["name"] for t in listed["tools"]]

            active_names = asyncio.run(_list_mcp_names())
            assert "find_similar" not in active_names
            assert len(active_names) == 8  # 9 tools, find_similar disabled
    finally:
        with TestClient(app) as client:
            on_res = client.patch("/api/tools/find_similar", json={"enabled": True})
            assert on_res.status_code == 200 and on_res.json()["enabled"] is True
        request_id_var.reset(tok)


def test_stage8_tool_calls_filter_and_validation() -> None:
    tok = request_id_var.set("pytest-s8-calls")
    try:
        with TestClient(app) as client:
            bad = client.get("/api/tool-calls?status=bogus")
            assert bad.status_code == 400
            assert bad.json()["code"] == "invalid_tool_call_status"

            failed = client.get("/api/tool-calls?status=failed&page=1&page_size=10")
            assert failed.status_code == 200, failed.text
            fdata = failed.json()
            assert fdata["total"] >= 1
            for row in fdata["items"]:
                assert row["status"] in ("error", "denied")
                assert "arguments" not in row
                assert row["display_name"]

            ok_res = client.get("/api/tool-calls?status=ok&page=1&page_size=5")
            assert ok_res.status_code == 200
            for row in ok_res.json()["items"]:
                assert row["status"] == "ok"

            for secret in get_settings().secret_values():
                assert secret not in failed.text
    finally:
        request_id_var.reset(tok)


def test_stage8_skills_api_and_live_nvidia_embedding_match() -> None:
    tok = request_id_var.set("pytest-s8-skills")
    try:
        with TestClient(app) as client:
            res = client.get("/api/skills")
            assert res.status_code == 200, res.text
            data = res.json()
            assert data["embedding_ready"] is True, data
            assert data["embedding_model"] == "nvidia/nemotron-3.5-embed-1b"
            assert [it["skill_id"] for it in data["items"]] == ["scene-inspection", "add-class"]
            for it in data["items"]:
                assert len(it["steps"]) == 5
                assert it["has_embedding"] is True

        loader = get_skills_loader(with_skills=True)
        q_scene = "請幫我檢查這張照片裡的零件對不對，並比對工單 W-0002"
        q_add = "我要把沒看過的零件建成一個新的類別，送審前先看會不會和既有類別太像"
        m_scene = loader.search(q_scene, top_k=2, min_score=0.2)
        m_add = loader.search(q_add, top_k=2, min_score=0.2)
        assert m_scene and m_scene[0]["skill_name"] == "scene-inspection"
        assert m_add and m_add[0]["skill_name"] == "add-class"

        log_event(
            "stage8.skills.embedding_search",
            {"model": data["embedding_model"]},
            {
                "scene_top": m_scene[0]["skill_name"],
                "scene_score": round(float(m_scene[0]["score"]), 4),
                "add_top": m_add[0]["skill_name"],
                "add_score": round(float(m_add[0]["score"]), 4),
            },
            0,
        )

        empty_loader = get_skills_loader(with_skills=False)
        assert empty_loader.load() == []
    finally:
        request_id_var.reset(tok)


def test_stage8_line_limits_and_frontend_rules() -> None:
    files = [
        REPO_ROOT / "backend/skills/scene-inspection.md",
        REPO_ROOT / "backend/skills/add-class.md",
        REPO_ROOT / "backend/app/errors.py",
        REPO_ROOT / "backend/app/agent/client.py",
        REPO_ROOT / "backend/app/services/tools_mgmt.py",
        REPO_ROOT / "backend/app/api/tools.py",
        REPO_ROOT / "backend/tests/test_stage8_tools_skills.py",
        REPO_ROOT / "frontend/src/styles/tools.css",
        REPO_ROOT / "frontend/src/api/tools.ts",
        REPO_ROOT / "frontend/src/i18n/tools.ts",
        REPO_ROOT / "frontend/src/components/ToolActionsPanel.tsx",
        REPO_ROOT / "frontend/src/components/RecentFailuresPanel.tsx",
        REPO_ROOT / "frontend/src/components/SkillsWorkflowPanel.tsx",
        REPO_ROOT / "frontend/src/pages/ToolsPage.tsx",
    ]
    for fp in files:
        line_count = len(fp.read_text(encoding="utf-8").splitlines())
        assert line_count < 300, f"{fp} exceeds 300 lines: {line_count}"

    api_src = (REPO_ROOT / "backend/app/api/tools.py").read_text(encoding="utf-8")
    assert "db.add" not in api_src and "db.delete" not in api_src and "db.commit" not in api_src

    cjk_re = re.compile(r"[\u4e00-\u9fff]")
    hex_re = re.compile(r"#[0-9a-fA-F]{3,8}")
    for fp in [
        REPO_ROOT / "frontend/src/components/ToolActionsPanel.tsx",
        REPO_ROOT / "frontend/src/components/RecentFailuresPanel.tsx",
        REPO_ROOT / "frontend/src/components/SkillsWorkflowPanel.tsx",
        REPO_ROOT / "frontend/src/pages/ToolsPage.tsx",
    ]:
        src = fp.read_text(encoding="utf-8")
        assert "style=" not in src, f"inline style= found in {fp}"
        assert not hex_re.search(src), f"hardcoded hex color in {fp}"
        assert not cjk_re.search(src), f"hardcoded CJK text in {fp}"

    css_src = (REPO_ROOT / "frontend/src/styles/tools.css").read_text(encoding="utf-8")
    assert not hex_re.search(css_src), "hardcoded hex color found in tools.css"
