"""階段 10 瀏覽器端到端驗收 Part 2（重啟後：T14 持久性檢查、T21 拒絕移除使用中金鑰與資料庫證據）。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_ROOT / "backend"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from app.config import get_settings
from stage10_ui_helpers import (
    SHOT_DIR,
    assert_no_secrets_in_dom,
    open_clean_page,
    read_state,
    record_ev,
    wait_text,
    write_json,
)

BASE_URL = f"http://127.0.0.1:{get_settings().frontend_port}"
DB_EV_P2 = Path("/tmp/stage10_db_evidence_p2.json")


def main() -> None:
    settings = get_settings()
    prev = read_state()
    new_cid = int(prev["new_class_id"])
    secrets = [s.strip() for s in (settings.anthropic_api_key, settings.google_api_key, settings.nvidia_api_key) if s.strip()]
    req_logs, conv_ids, uploaded_ids, page_errors, console_errors = [], [], [], [], []
    summary, ev_map = {}, {}

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)

        idx_t14 = len(req_logs)
        ctx, page = open_clean_page(browser, BASE_URL, "#/classes", req_logs, conv_ids, uploaded_ids, page_errors, console_errors)
        page.get_by_role("button", name=f"類別 {new_cid}", exact=False).click()
        wait_text(page, "1 張樣本照片", timeout_ms=15000)
        classes_res = page.request.get(f"{BASE_URL}/api/classes").json()
        assert classes_res["total"] == 25
        page.screenshot(path=str(SHOT_DIR / "t14_classes.png"), full_page=True)
        ctx.close()

        ctx, page = open_clean_page(browser, BASE_URL, "#/candidates", req_logs, conv_ids, uploaded_ids, page_errors, console_errors)
        page.get_by_role("tab", name="已建立", exact=False).click()
        wait_text(page, f"已核准，建立為類別 {new_cid}", timeout_ms=15000)
        page.get_by_role("tab", name="未建立", exact=False).click()
        wait_text(page, "未建立", timeout_ms=15000)
        ctx.close()

        ctx, page = open_clean_page(browser, BASE_URL, "#/inspections", req_logs, conv_ids, uploaded_ids, page_errors, console_errors)
        ins_data = page.request.get(f"{BASE_URL}/api/inspections?period=today&page=1&page_size=20").json()
        assert ins_data["total"] >= 5
        page.locator(".data-table tbody tr").first.wait_for(state="visible", timeout=15000)
        page.screenshot(path=str(SHOT_DIR / "t14.png"), full_page=True)
        ctx.close()

        ctx, page = open_clean_page(browser, BASE_URL, "#/models", req_logs, conv_ids, uploaded_ids, page_errors, console_errors)
        wait_text(page, "助理目前使用：gemini-3.5-flash-lite", timeout_ms=15000)
        page.get_by_role("tab", name="雲端服務").click()
        page.get_by_role("group", name="雲端服務").get_by_role("button", name="Google").click()
        wait_text(page, "金鑰已儲存")
        wait_text(page, "gemini-3.5-flash-lite")
        assert_no_secrets_in_dom(page, secrets)
        record_ev(
            ev_map,
            "T14",
            req_logs,
            idx_t14,
            [
                f"SELECT class_id, status FROM part_class WHERE class_id = {new_cid}",
                "SELECT count(*) AS active_classes FROM part_class WHERE status='active'",
                "SELECT status, count(*) AS cnt FROM candidate GROUP BY status ORDER BY status",
                "SELECT count(*) AS ins_cnt FROM inspection",
                "SELECT name, provider FROM model WHERE kind='chat' AND is_active=true",
            ],
        )
        summary["T14"] = {
            "persisted_class_id": new_cid,
            "persisted_classes_total": classes_res["total"],
            "persisted_inspections_total": ins_data["total"],
            "persisted_active_model": "gemini-3.5-flash-lite",
        }

        idx_t21 = len(req_logs)
        page.get_by_role("button", name="移除金鑰").click()
        page.get_by_role("button", name="確定移除").click()
        wait_text(page, "目前使用中的模型屬於這家服務，無法移除金鑰", timeout_ms=15000)
        page.screenshot(path=str(SHOT_DIR / "t21.png"), full_page=True)
        page.get_by_role("alertdialog").get_by_role("button", name="取消").click()

        page.get_by_role("tab", name="本機模型").click()
        page.get_by_role("group", name="可用模型").get_by_role("button", name="qwen2.5:3b", exact=False).click()
        page.get_by_role("button", name="讓助理使用這個模型").click()
        wait_text(page, "助理目前使用：qwen2.5:3b")
        record_ev(
            ev_map,
            "T21",
            req_logs,
            idx_t21,
            [
                "SELECT provider FROM provider_credential WHERE provider='google'",
                "SELECT name, is_active FROM model WHERE kind='chat' AND is_active=true",
            ],
        )
        summary["T21"] = {"rejected_active_provider_delete": True}
        ctx.close()
        browser.close()

    assert len(page_errors) == 0, f"Page errors: {page_errors}"
    unexpected_console = [e for e in console_errors if not any(c in e for c in ("status of 400", "status of 409"))]
    assert len(unexpected_console) == 0, f"Console errors: {unexpected_console}"
    write_json(DB_EV_P2, ev_map)
    print("STAGE10_PART2_OK", json.dumps({"summary": summary, "api_calls": len(req_logs)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
