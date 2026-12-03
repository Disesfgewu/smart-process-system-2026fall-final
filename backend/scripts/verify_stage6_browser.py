"""階段 6 真實瀏覽器（Playwright Chromium）端對端驗證與畫面截圖腳本。"""

from __future__ import annotations

import json
import re
from pathlib import Path

from playwright.sync_api import sync_playwright
from sqlalchemy import func, select

from app.applog import request_id_var
from app.db.models import Candidate, Conversation, Detection, Inspection, PartClass, ToolCall, UploadedImage
from app.db.session import get_session_factory
from app.services.chat import delete_conversation_service
from tests.stage5_helpers import (
    cleanup_created_class,
    cleanup_inspection_and_deps,
    cleanup_uploaded_image_and_deps,
    create_temp_candidate,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
WEB_URL = "http://127.0.0.1:28402/#/chat"
SHOT_DIR = REPO_ROOT / "docs/evidence/screenshots"
LOG_PATH = REPO_ROOT / "logs/app.log"


def _run_browser_checks() -> None:
    SHOT_DIR.mkdir(parents=True, exist_ok=True)
    start_line = len(LOG_PATH.read_text(encoding="utf-8").splitlines()) + 1 if LOG_PATH.is_file() else 1

    tok = request_id_var.set("stage6-browser-e2e")
    sf = get_session_factory()
    console_errors: list[str] = []
    page_errors: list[str] = []
    api_reqs: list[tuple[str, int, str]] = []
    created_temp_imgs: list[tuple[int, Path]] = []
    created_temp_insps: list[int] = []
    created_class_id: int | None = None

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            context = browser.new_context(viewport={"width": 1440, "height": 960})
            page = context.new_page()

            page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)
            page.on("pageerror", lambda err: page_errors.append(str(err)))

            def _on_resp(resp) -> None:
                if "/api/" in resp.url and "?poll=1" not in resp.url:
                    rid = resp.headers.get("x-request-id") or ""
                    api_reqs.append((f"{resp.request.method} {resp.url.split('28402', 1)[-1]}", resp.status, rid))

            page.on("response", _on_resp)

            page.goto(WEB_URL, wait_until="networkidle")
            page.wait_for_selector("#chat-q-input", timeout=15000)

            # 1. 上傳 T-LESS 場景圖並送出問題
            scene_file = REPO_ROOT / "data/tless/test_primesense/000002/rgb/000003.png"
            page.set_input_files("input[type='file']", str(scene_file))
            page.wait_for_selector(".chat-attached-row", timeout=10000)
            page.fill("#chat-q-input", "請檢查這張照片中的零件，並比對工單 W-0002 是否相符。")
            page.click("button[type='submit']")

            page.wait_for_selector(".msg-asst-wrap", timeout=180000)
            page.wait_for_selector(".photo-stage svg .bbox-group", timeout=20000)
            page.wait_for_timeout(400)
            page.screenshot(path=str(SHOT_DIR / "stage-6-chat-scene.png"), full_page=True)

            # 2. 點選照片中一個零件框 -> 找出一樣的
            page.locator(".photo-stage svg .bbox-group").first.click()
            page.wait_for_selector(".photo-pick-bar", timeout=10000)
            page.get_by_role("button", name="找出一樣的").click()
            page.wait_for_function(
                "() => document.querySelector('.photo-pick-text')?.textContent?.includes('已用綠框標出')",
                timeout=30000,
            )
            page.screenshot(path=str(SHOT_DIR / "stage-6-find-same.png"), full_page=True)

            # 3. 人工製造候選 -> 瀏覽器等待核准卡 -> 點擊「不建立」
            with sf() as db:
                cand1, det1, img1, p1 = create_temp_candidate(db, similarity=0.6)
                created_temp_imgs.append((img1, p1))
                created_temp_insps.append(int(db.get(Detection, det1).inspection_id))
                pre_cls = int(
                    db.execute(select(func.count()).select_from(PartClass).where(PartClass.status == "active")).scalar_one()
                )

            page.fill("#chat-q-input", f"請幫我把待審候選 candidate_id={cand1} 提出送審，建立成新類別。")
            page.click("button[type='submit']")
            page.wait_for_selector(".approval-card-pending", timeout=90000)
            with sf() as db:
                mid_cls = int(
                    db.execute(select(func.count()).select_from(PartClass).where(PartClass.status == "active")).scalar_one()
                )
                assert mid_cls == pre_cls
            page.screenshot(path=str(SHOT_DIR / "stage-6-approval-pending.png"), full_page=True)

            page.get_by_role("button", name="不建立").click()
            page.wait_for_function(
                "() => document.querySelectorAll('.msg-asst-wrap').length >= 2",
                timeout=90000,
            )
            page.evaluate("() => { const s = document.querySelector('.chat-stream'); if (s) s.scrollTop = s.scrollHeight; }")
            page.wait_for_timeout(400)
            page.screenshot(path=str(SHOT_DIR / "stage-6-approval-resolved.png"), full_page=True)

            # 4. 第二組人工製造候選 -> 點擊「核准建立」驗證實際寫入新類別
            with sf() as db:
                cand2, det2, img2, p2 = create_temp_candidate(db, similarity=0.6)
                created_temp_imgs.append((img2, p2))
                created_temp_insps.append(int(db.get(Detection, det2).inspection_id))

            page.fill("#chat-q-input", f"請幫我把待審候選 candidate_id={cand2} 提出送審，建立成新類別。")
            page.click("button[type='submit']")
            page.wait_for_selector(".approval-card-pending", timeout=90000)
            page.get_by_role("button", name="核准建立").click()
            page.wait_for_function(
                "() => document.querySelectorAll('.msg-asst-wrap').length >= 3",
                timeout=90000,
            )
            with sf() as db:
                c2_row = db.get(Candidate, cand2)
                assert c2_row is not None and c2_row.status == "approved"
                created_class_id = int(c2_row.result_class_id)
                post_cls = int(
                    db.execute(select(func.count()).select_from(PartClass).where(PartClass.status == "active")).scalar_one()
                )
                assert post_cls == pre_cls + 1
            page.evaluate("() => { const s = document.querySelector('.chat-stream'); if (s) s.scrollTop = s.scrollHeight; }")
            page.wait_for_timeout(400)
            page.screenshot(path=str(SHOT_DIR / "stage-6-approval-approved.png"), full_page=True)

            # 5. 刪除對話（alertdialog 再確認）
            page.get_by_role("button", name="刪除這段對話").click()
            page.wait_for_selector("[role='alertdialog']", timeout=5000)
            page.get_by_role("button", name="確定刪除").click()
            page.wait_for_selector(".chat-empty-hint", timeout=15000)

            browser.close()

        assert not console_errors, f"瀏覽器 console 錯誤: {console_errors}"
        assert not page_errors, f"頁面例外錯誤: {page_errors}"

        # 記錄對話建立產生的暫存影像與檢驗（保留 tool_call 與 approval）
        with sf() as db:
            if created_class_id is not None:
                cleanup_created_class(db, created_class_id)
            extra_insps = db.execute(select(Inspection.inspection_id).where(Inspection.inspection_id > 1)).scalars().all()
            for iid in extra_insps:
                cleanup_inspection_and_deps(db, int(iid))
            extra_imgs = db.execute(select(UploadedImage).where(UploadedImage.image_id > 1)).all()
            for (img_row,) in extra_imgs:
                cleanup_uploaded_image_and_deps(db, int(img_row.image_id), REPO_ROOT / "data" / img_row.file_path)
            for rem_cid in list(db.execute(select(Conversation.conversation_id)).scalars().all()):
                delete_conversation_service(db, int(rem_cid))

        end_line = len(LOG_PATH.read_text(encoding="utf-8").splitlines())
        print(json.dumps({
            "log_range": f"{start_line},{end_line}",
            "created_class_id": created_class_id,
            "api_requests": api_reqs,
            "screenshots": sorted(p.name for p in SHOT_DIR.glob("stage-6-*.png")),
        }, ensure_ascii=False, indent=2))
    finally:
        request_id_var.reset(tok)


if __name__ == "__main__":
    _run_browser_checks()
