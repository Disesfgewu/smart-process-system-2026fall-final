"""階段 6 對話助理、圖片上傳、SSE 即時事件與人工核准整合測試。"""

from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.agent.events import AppLlmAuditBridge, chat_event_bus
from app.agent.mcp_runner import execute_write_tool
from app.applog import request_id_var, summarize_value
from app.config import get_settings
from app.db.models import Approval, Conversation, Detection, Inspection, Message, PartClass, ToolCall
from app.db.session import get_session_factory
from app.main import app
from app.services.candidate import approve_candidate_service, validate_propose_class_service
from app.services.chat import delete_conversation_service
from app.services.tool_audit import ToolExecutionContext, summarize_tool_step, use_tool_context
from tests.stage5_helpers import (
    cleanup_created_class,
    cleanup_inspection_and_deps,
    cleanup_uploaded_image_and_deps,
    create_temp_candidate,
    make_synthetic_image,
)

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_stage6_image_upload_and_conversation_delete_preserves_audit() -> None:
    tok = request_id_var.set("pytest-s6-crud")
    sf = get_session_factory()
    created_image: tuple[int, Path] | None = None
    try:
        with TestClient(app) as client:
            bad = client.post("/api/images", files={"file": ("empty.png", b"", "image/png")})
            assert bad.status_code == 400 and bad.json()["code"] == "empty_image"

            scene_bytes = (REPO_ROOT / "data/tless/test_primesense/000002/rgb/000003.png").read_bytes()
            up = client.post("/api/images", files={"file": ("scene.png", scene_bytes, "image/png")})
            assert up.status_code == 200, up.text
            up_data = up.json()
            assert up_data["width"] > 0 and up_data["height"] > 0
            rel = up_data["image_url"].removeprefix("/api/files/")
            created_image = (int(up_data["image_id"]), REPO_ROOT / "data" / rel)

            conv_res = client.post("/api/conversations")
            assert conv_res.status_code == 200
            cid = int(conv_res.json()["conversation_id"])

            detail_res = client.get(f"/api/conversations/{cid}")
            assert detail_res.status_code == 200
            assert detail_res.json()["messages"] == []

            with sf() as db:
                from app.services.chat import create_user_message_service
                from app.services.inspection import locate_parts_service

                umsg = create_user_message_service(db, cid, content="檢查這張照片", image_id=created_image[0])
                mid = int(umsg["message_id"])
                loc = locate_parts_service(
                    db, image_id=created_image[0], find_mode="all", allow_downscale=True, message_id=mid
                )
                iid = int(loc["inspection_id"])

            insp_res = client.get(f"/api/inspections/{iid}")
            assert insp_res.status_code == 200
            insp_data = insp_res.json()
            assert insp_data["image_id"] == created_image[0]
            assert len(insp_data["detections"]) >= 1

            first_det_id = int(insp_data["detections"][0]["detection_id"])
            fs_res = client.post(f"/api/inspections/{iid}/find-same", json={"detection_id": first_det_id})
            assert fs_res.status_code == 200
            fs_data = fs_res.json()
            assert fs_data["count"] >= 1
            assert first_det_id in fs_data["matched_detection_ids"]

            del_res = client.delete(f"/api/conversations/{cid}")
            assert del_res.status_code == 200 and del_res.json()["deleted"] is True

            assert client.get(f"/api/conversations/{cid}").status_code == 404
            with sf() as db:
                assert db.get(Conversation, cid) is None
                assert db.get(Message, mid) is None
                kept_insp = db.get(Inspection, iid)
                assert kept_insp is not None and kept_insp.message_id is None
    finally:
        with sf() as db:
            if created_image is not None:
                cleanup_uploaded_image_and_deps(db, created_image[0], created_image[1])
        request_id_var.reset(tok)


def test_stage6_sse_bus_and_http_approval_unblocks_write_tool() -> None:
    tok = request_id_var.set("pytest-s6-sse-approve")
    sf = get_session_factory()
    with sf() as db:
        cand_id, det_id, img_id, img_path = create_temp_candidate(db, similarity=0.6)
        det_row = db.get(Detection, det_id)
        insp_id = int(det_row.inspection_id) if det_row is not None else 0
    new_class_id: int | None = None

    async def _run() -> list[tuple[str, dict[str, object]]]:
        seen: list[tuple[str, dict[str, object]]] = []
        sub = chat_event_bus.subscribe(999001)
        _loop, queue = sub

        async def _consumer() -> None:
            while len(seen) < 4:
                item = await asyncio.wait_for(queue.get(), timeout=15.0)
                seen.append((item["event"], item["data"]))

        async def _worker() -> dict[str, object]:
            ctx = ToolExecutionContext(
                message_id=None,
                approval_timeout_seconds=15.0,
                on_step_started=lambda p: chat_event_bus.publish(999001, "step_started", p),
                on_step_finished=lambda p: chat_event_bus.publish(999001, "step_finished", p),
                on_approval_required=lambda p: chat_event_bus.publish(999001, "approval_required", p),
                on_approval_resolved=lambda p: chat_event_bus.publish(999001, "approval_resolved", p),
            )
            with use_tool_context(ctx):
                return await execute_write_tool(
                    sf,
                    tool_name="propose_class",
                    action="create_class",
                    arguments={"candidate_id": cand_id},
                    candidate_id=cand_id,
                    validate_fn=lambda db: validate_propose_class_service(db, cand_id),
                    execute_fn=lambda db: approve_candidate_service(db, cand_id),
                )

        async def _approver() -> None:
            while True:
                if any(ev == "approval_required" for ev, _ in seen):
                    break
                await asyncio.sleep(0.05)
            aid = next(int(d["approval_id"]) for ev, d in seen if ev == "approval_required")

            def _post_approve() -> int:
                with TestClient(app) as client:
                    r = client.post(f"/api/approvals/{aid}/approve")
                    return r.status_code

            code = await asyncio.to_thread(_post_approve)
            assert code == 200

        try:
            cons = asyncio.create_task(_consumer())
            work = asyncio.create_task(_worker())
            appr = asyncio.create_task(_approver())
            res, _, _ = await asyncio.gather(work, appr, cons)
            assert int(res["class_id"]) >= 1
            return seen
        finally:
            chat_event_bus.unsubscribe(999001, sub)

    try:
        events = asyncio.run(_run())
        names = [e for e, _ in events]
        assert names == ["step_started", "approval_required", "approval_resolved", "step_finished"]
        with sf() as db:
            from app.db.models import Candidate

            cand = db.get(Candidate, cand_id)
            assert cand is not None and cand.status == "approved"
            new_class_id = int(cand.result_class_id)
    finally:
        with sf() as db:
            if new_class_id is not None:
                cleanup_created_class(db, new_class_id)
            cleanup_inspection_and_deps(db, insp_id)
            cleanup_uploaded_image_and_deps(db, img_id, img_path)
        request_id_var.reset(tok)


def test_stage6_line_limits_and_frontend_rules() -> None:
    targets = [
        *(REPO_ROOT / "backend/app/agent").glob("*.py"),
        *(REPO_ROOT / "backend/app/services").glob("chat*.py"),
        REPO_ROOT / "backend/app/api/chat.py",
        REPO_ROOT / "backend/app/api/inspections.py",
        REPO_ROOT / "frontend/src/pages/ChatPage.tsx",
        REPO_ROOT / "frontend/src/hooks/useChatSession.ts",
        *(REPO_ROOT / "frontend/src/components").glob("Chat*.tsx"),
        REPO_ROOT / "frontend/src/api/chat.ts",
        REPO_ROOT / "frontend/src/i18n/chat.ts",
        REPO_ROOT / "frontend/src/i18n/zh-TW.ts",
        REPO_ROOT / "frontend/src/styles/tokens.css",
        REPO_ROOT / "frontend/src/styles/chat.css",
    ]
    cjk_re = re.compile(r"[\u3000-\u303F\u4e00-\u9fff\uFF00-\uFFEF]")
    color_re = re.compile(r"#[0-9a-fA-F]{3,8}\b|rgb\(|rgba\(")

    for path in targets:
        text = path.read_text(encoding="utf-8")
        lines = len(text.splitlines())
        assert lines < 300, f"{path} 超出 300 行限制：{lines}"
        if path.suffix == ".tsx":
            assert not cjk_re.search(text), f"{path} 不得硬編碼中文"
            assert "style=" not in text, f"{path} 不得使用 inline style"
        if path.as_posix().endswith("frontend/src/api/chat.ts"):
            assert not cjk_re.search(text), f"{path} 不得含中文字元"
        if path.suffix in (".tsx", ".ts", ".css") and path.name != "tokens.css":
            assert not color_re.search(text), f"{path} 不得出現硬編碼顏色"


def test_stage6_logging_redaction_and_step_summaries() -> None:
    tok = request_id_var.set("pytest-s6-log")
    try:
        redacted = summarize_value(
            {"input_tokens": 120, "output_tokens": 35, "api_key": "sk-secret99", "token": "raw-tok-123"}
        )
        assert "120" in redacted and "35" in redacted
        assert "sk-secret99" not in redacted and "raw-tok-123" not in redacted
        assert summarize_tool_step("locate_parts", {"count": 4}) == "在照片中找到 4 個零件"
        assert "已辨識" in summarize_tool_step(
            "classify_parts", {"detections": [{"decision": "known"}, {"decision": "unseen"}]}
        )
        bridge = AppLlmAuditBridge()
        bridge.bind(session="s-test")
        bridge.record(
            {
                "kind": "model",
                "model": "qwen2.5:3b",
                "protocol": "ollama",
                "attempt": 1,
                "request": {"messages": [1], "tools": [1, 2]},
                "response": {
                    "stop_reason": "tool_calls",
                    "tool_calls": [{"name": "get_expected_list", "input": {"code": "W-0002"}}],
                    "text": "",
                    "usage": {"input_tokens": 10},
                },
                "duration_ms": 12,
            }
        )
        log_file = get_settings().log_path / "app.log"
        log_tail = log_file.read_text(encoding="utf-8").splitlines()[-1]
        assert "get_expected_list(" in log_tail and "W-0002" in log_tail
    finally:
        request_id_var.reset(tok)
