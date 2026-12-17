"""階段 8 Playwright 真實瀏覽器端對端驗證腳本（SPEC 6.4、7.6、8.8）。"""

from __future__ import annotations

import sys
from pathlib import Path

from playwright.sync_api import sync_playwright
from sqlalchemy import func, select

BACKEND_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND_DIR.parent
sys.path.insert(0, str(BACKEND_DIR))

from app.applog import request_id_var  # noqa: E402
from app.db.models import Candidate, Conversation, Inspection, PartClass, SampleImage, ToolSetting  # noqa: E402
from app.db.session import get_session_factory  # noqa: E402
from app.services.inspection_classify import commit_and_log  # noqa: E402

SCREENSHOT_DIR = REPO_ROOT / "docs/evidence/screenshots"
FRONTEND_URL = "http://127.0.0.1:28402/#/tools"
FORBIDDEN_ENGLISH_TOOL_NAMES = (
    "locate_parts",
    "classify_parts",
    "find_similar",
    "get_expected_list",
    "generate_report",
    "query_tool_calls",
    "propose_class",
    "add_sample",
)


def main() -> None:
    SCREENSHOT_DIR.mkdir(parents=True, exist_ok=True)
    tok = request_id_var.set("stage8-browser-r1")
    sf = get_session_factory()

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page(viewport={"width": 1440, "height": 960})
            console_errors: list[str] = []
            page_errors: list[str] = []
            page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)
            page.on("pageerror", lambda err: page_errors.append(str(err)))

            page.goto(FRONTEND_URL, wait_until="networkidle")
            page.locator(".tool-row").nth(7).wait_for(timeout=15000)
            page.locator(".skill-workflow-card").nth(1).wait_for(timeout=15000)
            page.locator(".tool-fail-card").first.wait_for(timeout=15000)
            page.wait_for_timeout(300)

            assert page.locator(".tool-row").count() == 8
            assert page.locator(".tool-row-write").count() == 2
            assert page.locator(".skill-workflow-card").count() == 2
            assert page.locator(".skill-step-item").count() == 10

            body_text = page.locator("main").inner_text()
            for eng in FORBIDDEN_ENGLISH_TOOL_NAMES:
                assert eng not in body_text, f"畫面上不可顯示英文工具名稱: {eng}"
            assert "場景檢驗" in body_text and "新增類別" in body_text

            page.screenshot(path=str(SCREENSHOT_DIR / "stage-8-tools-overview.png"), full_page=True)

            # Toggle 「找相似的零件」 off with confirmation dialog
            target_row = page.locator(".tool-row").filter(has_text="找相似的零件")
            target_row.get_by_role("button", name="已允許").click()
            page.get_by_role("alertdialog").wait_for(timeout=5000)
            page.screenshot(path=str(SCREENSHOT_DIR / "stage-8-toggle-confirm.png"), full_page=True)

            page.get_by_role("button", name="確定停用").click()
            target_row.get_by_role("button", name="已停用").wait_for(timeout=10000)
            page.screenshot(path=str(SCREENSHOT_DIR / "stage-8-tool-disabled.png"), full_page=True)

            with sf() as db:
                row = db.get(ToolSetting, "find_similar")
                assert row is not None and row.enabled is False

            # Restore 「找相似的零件」 back to enabled
            target_row.get_by_role("button", name="已停用").click()
            page.get_by_role("button", name="確定允許").click()
            target_row.get_by_role("button", name="已允許").wait_for(timeout=10000)

            assert not console_errors, f"Console errors: {console_errors}"
            assert not page_errors, f"Page errors: {page_errors}"
            browser.close()
    finally:
        with sf() as db:
            # Ensure find_similar is always restored enabled
            row = db.get(ToolSetting, "find_similar")
            if row is not None and not row.enabled:
                row.enabled = True
                commit_and_log(db, [("tool_setting", "find_similar", "update")])
            disabled_cnt = int(
                db.execute(select(func.count()).select_from(ToolSetting).where(ToolSetting.enabled.is_(False))).scalar_one()
            )
            active_cls = int(
                db.execute(select(func.count()).select_from(PartClass).where(PartClass.status == "active")).scalar_one()
            )
            samples = int(db.execute(select(func.count()).select_from(SampleImage)).scalar_one())
            cands = int(db.execute(select(func.count()).select_from(Candidate)).scalar_one())
            convs = int(db.execute(select(func.count()).select_from(Conversation)).scalar_one())
            insps = int(db.execute(select(func.count()).select_from(Inspection)).scalar_one())
            print(
                f"Restored baseline: disabled_tools={disabled_cnt}, active_cls={active_cls}, "
                f"samples={samples}, cands={cands}, convs={convs}, insps={insps}"
            )
            assert disabled_cnt == 0 and active_cls == 24 and samples == 576 and cands == 0 and convs == 0 and insps == 1
        request_id_var.reset(tok)


if __name__ == "__main__":
    main()
