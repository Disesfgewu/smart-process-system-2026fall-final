"""階段 6 實機端對端驗證腳本（真實 FastAPI 28401 + Vite 28402 + Ollama + PostgreSQL）。"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import func, select

from app.applog import request_id_var
from app.db.models import Candidate, Conversation, Detection, Inspection, Message, PartClass, ToolCall, UploadedImage
from app.db.session import get_session_factory
from tests.stage5_helpers import cleanup_inspection_and_deps, cleanup_uploaded_image_and_deps, create_temp_candidate

API_BASE = "http://127.0.0.1:28401"
WEB_BASE = "http://127.0.0.1:28402"
REPO_ROOT = Path(__file__).resolve().parents[2]


async def _read_sse_until(
    client: httpx.AsyncClient,
    conv_id: int,
    stop_events: set[str],
    on_event: Any = None,
    timeout_sec: float = 180.0,
) -> list[tuple[str, dict[str, Any]]]:
    events: list[tuple[str, dict[str, Any]]] = []
    cur_event = ""
    async with client.stream("GET", f"{API_BASE}/api/conversations/{conv_id}/events", timeout=timeout_sec) as resp:
        resp.raise_for_status()
        async for line in resp.aiter_lines():
            if line.startswith("event:"):
                cur_event = line.removeprefix("event:").strip()
            elif line.startswith("data:") and cur_event:
                data = json.loads(line.removeprefix("data:").strip())
                events.append((cur_event, data))
                if on_event is not None:
                    await on_event(cur_event, data)
                if cur_event in stop_events:
                    break
                cur_event = ""
    return events


async def main() -> None:
    tok = request_id_var.set("stage6-live-cleanup")
    sf = get_session_factory()
    req_ids: dict[str, str] = {}
    created_img_ids: list[tuple[int, Path]] = []
    extra_insp_ids: list[int] = []
    temp_cand_insp_id: int | None = None

    try:
        async with httpx.AsyncClient(timeout=60.0) as client:
            # 0. 確認前端 Vite 開發伺服器與代理健康端點
            web_res = await client.get(f"{WEB_BASE}/#/chat")
            assert web_res.status_code == 200
            proxy_health = await client.get(f"{WEB_BASE}/api/health")
            assert proxy_health.status_code == 200
            req_ids["proxy_health"] = proxy_health.headers.get("X-Request-Id", "")
            print("FRONTEND_PROXY_HEALTH:", proxy_health.json())

            # 1. 上傳真實 T-LESS 場景照（000002/rgb/000003.png）
            scene_bytes = (REPO_ROOT / "data/tless/test_primesense/000002/rgb/000003.png").read_bytes()
            up_res = await client.post(
                f"{API_BASE}/api/images",
                files={"file": ("scene_0003.png", scene_bytes, "image/png")},
            )
            assert up_res.status_code == 200, up_res.text
            req_ids["upload_image"] = up_res.headers.get("X-Request-Id", "")
            up_data = up_res.json()
            img_id = int(up_data["image_id"])
            img_path = REPO_ROOT / "data" / up_data["image_url"].removeprefix("/api/files/")
            created_img_ids.append((img_id, img_path))

            # 2. 建立對話並連線 SSE，請本機 Ollama 模型檢驗場景與比對 W-0002
            c1 = await client.post(f"{API_BASE}/api/conversations")
            assert c1.status_code == 200
            req_ids["create_conv1"] = c1.headers.get("X-Request-Id", "")
            conv1 = int(c1.json()["conversation_id"])

            sse_task1 = asyncio.create_task(
                _read_sse_until(client, conv1, {"message", "run_failed"}, timeout_sec=180.0)
            )
            await asyncio.sleep(0.2)
            m1 = await client.post(
                f"{API_BASE}/api/conversations/{conv1}/messages",
                json={"content": "請檢查這張照片中的零件，並比對工單 W-0002 是否相符。", "image_id": img_id},
            )
            assert m1.status_code == 200, m1.text
            req_ids["send_msg1"] = m1.headers.get("X-Request-Id", "")
            events1 = await sse_task1
            print("TURN1_SSE_EVENTS:", [(e, d.get("display_name") or d.get("status") or d.get("message_id")) for e, d in events1])
            assert any(e == "step_started" for e, _ in events1)
            assert any(e == "step_finished" for e, _ in events1)
            assert any(e == "message" for e, _ in events1), f"Turn 1 未收到助理回覆: {events1}"

            d1 = await client.get(f"{API_BASE}/api/conversations/{conv1}")
            assert d1.status_code == 200
            req_ids["get_conv1"] = d1.headers.get("X-Request-Id", "")
            conv1_data = d1.json()
            latest_insp = conv1_data["latest_inspection"]
            assert latest_insp is not None and len(latest_insp["detections"]) >= 1
            insp1_id = int(latest_insp["inspection_id"])

            # 3. 驗證 GET /api/inspections/{id} 與 POST /api/inspections/{id}/find-same
            ir = await client.get(f"{API_BASE}/api/inspections/{insp1_id}")
            assert ir.status_code == 200
            req_ids["get_insp1"] = ir.headers.get("X-Request-Id", "")
            first_det_id = int(ir.json()["detections"][0]["detection_id"])
            fs = await client.post(
                f"{API_BASE}/api/inspections/{insp1_id}/find-same",
                json={"detection_id": first_det_id},
            )
            assert fs.status_code == 200, fs.text
            req_ids["find_same"] = fs.headers.get("X-Request-Id", "")
            fs_data = fs.json()
            extra_insp_ids.append(int(fs_data["match_inspection_id"]))
            print("FIND_SAME:", {"matched_count": fs_data["count"], "det_ids": fs_data["matched_detection_ids"]})

            # 4. 建立待審候選，於新對話透過本機模型觸發 propose_class 核准等待，再由 HTTP /reject 拒絕
            with sf() as db:
                cand_id, det2_id, img2_id, img2_path = create_temp_candidate(db, similarity=0.6)
                det2 = db.get(Detection, det2_id)
                temp_cand_insp_id = int(det2.inspection_id) if det2 else None
                created_img_ids.append((img2_id, img2_path))
                pre_cls_count = int(
                    db.execute(select(func.count()).select_from(PartClass).where(PartClass.status == "active")).scalar_one()
                )

            c2 = await client.post(f"{API_BASE}/api/conversations")
            assert c2.status_code == 200
            conv2 = int(c2.json()["conversation_id"])
            approval_decision_req_id = ""

            async def _on_ev2(ev: str, data: dict[str, Any]) -> None:
                nonlocal approval_decision_req_id
                if ev == "approval_required":
                    aid = int(data["approval_id"])
                    with sf() as db:
                        mid_cnt = int(
                            db.execute(select(func.count()).select_from(PartClass).where(PartClass.status == "active")).scalar_one()
                        )
                        assert mid_cnt == pre_cls_count
                    rej = await client.post(f"{API_BASE}/api/approvals/{aid}/reject")
                    assert rej.status_code == 200, rej.text
                    approval_decision_req_id = rej.headers.get("X-Request-Id", "")

            sse_task2 = asyncio.create_task(
                _read_sse_until(client, conv2, {"message", "run_failed"}, on_event=_on_ev2, timeout_sec=180.0)
            )
            await asyncio.sleep(0.2)
            m2 = await client.post(
                f"{API_BASE}/api/conversations/{conv2}/messages",
                json={"content": f"請幫我把待審候選 candidate_id={cand_id} 提出送審，建立成新類別。"},
            )
            assert m2.status_code == 200
            req_ids["send_msg2"] = m2.headers.get("X-Request-Id", "")
            events2 = await sse_task2
            req_ids["reject_approval"] = approval_decision_req_id
            print("TURN2_SSE_EVENTS:", [(e, d.get("approved", d.get("status", d.get("message_id")))) for e, d in events2])
            assert any(e == "approval_required" for e, _ in events2), f"未收到 approval_required: {events2}"
            assert any(e == "approval_resolved" and d.get("approved") is False for e, d in events2)
            assert any(e == "message" for e, _ in events2)

            # 5. 刪除對話，確認檢驗與 tool_call 仍保留（message_id = NULL）
            del1 = await client.delete(f"{API_BASE}/api/conversations/{conv1}")
            assert del1.status_code == 200
            req_ids["delete_conv1"] = del1.headers.get("X-Request-Id", "")
            del2 = await client.delete(f"{API_BASE}/api/conversations/{conv2}")
            assert del2.status_code == 200
            req_ids["delete_conv2"] = del2.headers.get("X-Request-Id", "")
            assert (await client.get(f"{API_BASE}/api/conversations/{conv1}")).status_code == 404

            with sf() as db:
                post_cls_count = int(
                    db.execute(select(func.count()).select_from(PartClass).where(PartClass.status == "active")).scalar_one()
                )
                assert post_cls_count == pre_cls_count
                kept_insp = db.get(Inspection, insp1_id)
                assert kept_insp is not None and kept_insp.message_id is None

        print("REQUEST_IDS:", json.dumps(req_ids, ensure_ascii=False))
    finally:
        with sf() as db:
            for ei in extra_insp_ids:
                cleanup_inspection_and_deps(db, ei)
            if temp_cand_insp_id is not None:
                cleanup_inspection_and_deps(db, temp_cand_insp_id)
            for iid, ipath in created_img_ids:
                cleanup_uploaded_image_and_deps(db, iid, ipath)
        request_id_var.reset(tok)


if __name__ == "__main__":
    asyncio.run(main())
