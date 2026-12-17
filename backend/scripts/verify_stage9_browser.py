"""階段 9 Playwright 真實瀏覽器端到端驗證（T11/T12/T13/T21、三家服務模型、評測與特徵重算）。"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_ROOT / "backend"))

from app.config import get_settings

BASE_URL = f"http://127.0.0.1:{get_settings().frontend_port}"
SHOT_DIR = PROJECT_ROOT / "docs" / "evidence" / "screenshots"


def _wait_for_text(page, text: str, timeout_ms: int = 30000) -> None:
    page.get_by_text(text, exact=False).first.wait_for(state="visible", timeout=timeout_ms)


def main() -> None:
    settings = get_settings()
    SHOT_DIR.mkdir(parents=True, exist_ok=True)
    req_logs: list[dict[str, object]] = []
    created_conv_ids: list[int] = []
    page_errors: list[str] = []
    console_errors: list[str] = []
    secrets = [s.strip() for s in (settings.anthropic_api_key, settings.google_api_key, settings.nvidia_api_key) if s.strip()]

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(viewport={"width": 1440, "height": 960})
        page = context.new_page()

        def on_response(resp) -> None:
            if "/api/" in resp.url and "poll=1" not in resp.url:
                req_logs.append(
                    {
                        "method": resp.request.method,
                        "path": resp.url.split("/api", 1)[1],
                        "status": resp.status,
                        "request_id": resp.headers.get("x-request-id"),
                    }
                )
                if resp.request.method == "POST" and resp.url.endswith("/api/conversations") and resp.status == 200:
                    try:
                        cid = resp.json().get("conversation_id")
                        if isinstance(cid, int):
                            created_conv_ids.append(cid)
                    except Exception:
                        pass

        page.on("response", on_response)
        page.on("pageerror", lambda err: page_errors.append(str(err)))
        page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)

        try:
            # 1. 開啟「模型設定」並驗證本機模型（Ollama 200 OK）與影像基準數據；若目前非 qwen2.5:3b 先切回以確保初始乾淨狀態
            page.goto(f"{BASE_URL}/#/models", wait_until="networkidle")
            _wait_for_text(page, "助理目前使用：")
            page.get_by_role("button", name="重新讀取").click()
            _wait_for_text(page, "qwen2.5:3b")
            page.get_by_role("group", name="可用模型").get_by_role("button", name="qwen2.5:3b", exact=False).click()
            use_btn = page.get_by_role("button", name="讓助理使用這個模型")
            if use_btn.count() > 0:
                use_btn.click()
                _wait_for_text(page, "助理目前使用：qwen2.5:3b")
            _wait_for_text(page, "這個模型還沒有評測數據")
            _wait_for_text(page, "89.4%")
            assert page.get_by_text("無法連線至本機模型服務").count() == 0, "本機模型服務預期應可連線"
            page.screenshot(path=str(SHOT_DIR / "stage-9-local.png"), full_page=True)

            # 2. T12：切換至雲端服務 Anthropic，若已有金鑰先經畫面移除，再驗證無效金鑰遭拒且不顯示清單
            page.get_by_role("tab", name="雲端服務").click()
            if page.get_by_role("button", name="移除金鑰").count() > 0:
                page.get_by_role("button", name="移除金鑰").click()
                page.get_by_role("button", name="確定移除").click()
                _wait_for_text(page, "輸入金鑰並按「讀取可用模型」後")
            page.locator("#provider-api-key-input").fill("sk-ant-invalid-stage9-browser-000")
            page.get_by_role("button", name="讀取可用模型").click()
            _wait_for_text(page, "金鑰驗證失敗，無法讀取服務的模型清單")
            _wait_for_text(page, "輸入金鑰並按「讀取可用模型」後")
            page.screenshot(path=str(SHOT_DIR / "stage-9-invalid-key.png"), full_page=True)

            # 3. T11：儲存或更新三家真實金鑰並讀取可用模型，並驗證以無效金鑰「更換金鑰」不會覆蓋既有可用金鑰
            for prov_label, key_val, must_model in (
                ("Anthropic", settings.anthropic_api_key, "claude-haiku-5-5"),
                ("NVIDIA", settings.nvidia_api_key, "nemotron"),
                ("Google", settings.google_api_key, "gemini-3.5-flash-lite"),
            ):
                page.get_by_role("group", name="雲端服務").get_by_role("button", name=prov_label).click()
                if page.get_by_role("button", name="更換金鑰").count() > 0:
                    page.get_by_role("button", name="更換金鑰").click()
                page.locator("#provider-api-key-input").fill(key_val)
                page.get_by_role("button", name="讀取可用模型").click()
                _wait_for_text(page, "金鑰已儲存", timeout_ms=25000)
                _wait_for_text(page, must_model, timeout_ms=25000)

            page.get_by_role("group", name="雲端服務").get_by_role("button", name="Anthropic").click()
            _wait_for_text(page, "claude-haiku-5-5")
            page.get_by_role("button", name="更換金鑰").click()
            page.locator("#provider-api-key-input").fill("sk-ant-invalid-replace-test-000")
            page.get_by_role("button", name="讀取可用模型").click()
            _wait_for_text(page, "金鑰驗證失敗，無法讀取服務的模型清單", timeout_ms=20000)
            page.get_by_role("button", name="取消更換").click()
            _wait_for_text(page, "金鑰已儲存")
            _wait_for_text(page, "claude-haiku-5-5")
            dom_html = page.content()
            for sec in secrets:
                assert sec not in dom_html, "畫面 DOM 出現明文金鑰"
            page.screenshot(path=str(SHOT_DIR / "stage-9-cloud-models.png"), full_page=True)

            # 4. 切換至 claude-haiku-5-5 並驗證 T21 移除使用中服務金鑰遭拒
            page.get_by_role("group", name="可用模型").get_by_role("button", name="claude-haiku-5-5", exact=False).click()
            page.get_by_role("button", name="讓助理使用這個模型").click()
            _wait_for_text(page, "助理目前使用：claude-haiku-5-5")
            _wait_for_text(page, "助理正在使用")

            page.get_by_role("button", name="移除金鑰").click()
            page.get_by_role("button", name="確定移除").click()
            _wait_for_text(page, "目前使用中的模型屬於這家服務，無法移除金鑰")
            page.get_by_role("alertdialog").get_by_role("button", name="取消").click()

            # 5. T13：切換至問助理實際提問，由 claude-haiku-5-5 回覆並刪除測試對話
            page.locator("nav").get_by_role("button", name="問助理").click()
            page.get_by_role("textbox").fill("請幫我查詢工單 W-0001 需要哪些零件類別和數量。")
            page.get_by_role("button", name="送出").click()
            page.locator(".msg-asst-text").first.wait_for(state="visible", timeout=45000)
            _wait_for_text(page, "類別 45", timeout_ms=45000)
            page.screenshot(path=str(SHOT_DIR / "stage-9-chat-switched.png"), full_page=True)

            page.get_by_role("button", name="刪除這段對話").click()
            page.get_by_role("button", name="確定刪除").click()
            _wait_for_text(page, "尚未開始提問")

            # 6. 回到模型設定對 claude-haiku-5-5 與 gemini-3.5-flash-lite 執行 5 題真實評測
            page.locator("nav").get_by_role("button", name="模型設定").click()
            page.get_by_role("tab", name="雲端服務").click()
            page.get_by_role("group", name="雲端服務").get_by_role("button", name="Anthropic").click()
            page.get_by_role("group", name="可用模型").get_by_role("button", name="claude-haiku-5-5", exact=False).click()
            page.locator(".models-selected-name", has_text="claude-haiku-5-5").wait_for(state="visible", timeout=15000)
            page.get_by_role("button", name="評測這個模型").click()
            page.get_by_role("button", name="評測中...").wait_for(state="visible", timeout=15000)
            page.get_by_role("button", name="評測中...").wait_for(state="hidden", timeout=180000)
            page.locator(".models-metric-value:not(.models-metric-value-empty)").first.wait_for(
                state="visible", timeout=15000
            )
            page.screenshot(path=str(SHOT_DIR / "stage-9-evaluated.png"), full_page=True)

            # 評測 Google gemini-3.5-flash-lite
            page.get_by_role("group", name="雲端服務").get_by_role("button", name="Google").click()
            page.get_by_role("group", name="可用模型").get_by_role("button", name="gemini-3.5-flash-lite", exact=False).first.click()
            page.locator(".models-selected-name", has_text="gemini-3.5-flash-lite").wait_for(state="visible", timeout=15000)
            page.get_by_role("button", name="評測這個模型").click()
            page.get_by_role("button", name="評測中...").wait_for(state="visible", timeout=15000)
            page.get_by_role("button", name="評測中...").wait_for(state="hidden", timeout=180000)
            page.locator(".models-metric-value:not(.models-metric-value-empty)").first.wait_for(
                state="visible", timeout=15000
            )
            page.screenshot(path=str(SHOT_DIR / "stage-9-gemini-eval.png"), full_page=True)

            # 切換到尚未評測的本機 qwen2.5:3b 並確認僅顯示「—」且不混用數據，再設為使用中
            page.get_by_role("tab", name="本機模型").click()
            page.get_by_role("group", name="可用模型").get_by_role("button", name="qwen2.5:3b", exact=False).click()
            _wait_for_text(page, "這個模型還沒有評測數據")
            page.get_by_role("button", name="讓助理使用這個模型").click()
            _wait_for_text(page, "助理目前使用：qwen2.5:3b")

            # 7. 影像特徵模型切換警告與 Google 文字比對不可用說明
            page.get_by_role("group", name="影像特徵模型").get_by_role("button", name="中型", exact=False).click()
            _wait_for_text(page, "更換後，576 張樣本照片都要重新計算特徵，完成前辨識功能會暫停。")
            page.screenshot(path=str(SHOT_DIR / "stage-9-image-confirm.png"), full_page=True)
            page.get_by_role("button", name="確定更換並重新計算").click()
            _wait_for_text(page, "辨識正確率", timeout_ms=120000)
            # 等中型切換完成再切回小型維持預設輕量
            for _ in range(90):
                if page.get_by_role("group", name="影像特徵模型").get_by_role("button", name="中型", exact=False).get_by_text("使用中").count() > 0:
                    break
                time.sleep(1.5)
            page.get_by_role("group", name="影像特徵模型").get_by_role("button", name="小型", exact=False).click()
            page.get_by_role("button", name="確定更換並重新計算").click()
            for _ in range(45):
                if page.get_by_role("group", name="影像特徵模型").get_by_role("button", name="小型", exact=False).get_by_text("使用中").count() > 0:
                    break
                time.sleep(1.0)

            page.get_by_role("group", name="文字比對模型的來源").get_by_role("button", name="Google").click()
            _wait_for_text(page, "暫時無法作為文字比對來源")
        finally:
            for cid in created_conv_ids:
                page.request.delete(f"{BASE_URL}/api/conversations/{cid}")

        assert len(page_errors) == 0, f"Page errors: {page_errors}"
        unexpected_console = [
            e
            for e in console_errors
            if not any(code in e for code in ("status of 400", "status of 409"))
        ]
        assert len(unexpected_console) == 0, f"Unexpected console errors: {unexpected_console}"
        browser.close()

    print(
        "BROWSER_E2E_OK",
        json.dumps(
            {
                "api_calls": len(req_logs),
                "expected_http_errors": len(console_errors),
                "page_errors": page_errors,
                "requests": req_logs,
            },
            ensure_ascii=False,
        ),
    )


if __name__ == "__main__":
    main()
