"""以真實後端與對話模型操作前端，擷取期末報告用的展示截圖（docs/final/screenshots）。

需求：前後端已啟動（28401／28402）、已有可用的對話模型、data/samples/demo_samples 已由
make_demo_samples.py 產生。另需 Playwright（不在後端 requirements 內）：
    pip install playwright && python -m playwright install --with-deps chromium
用法：
    python backend/scripts/capture_demo_screenshots.py [--base http://127.0.0.1:28402] [--channel msedge]
"""

from __future__ import annotations

import argparse
import json
import os
import time
from pathlib import Path

from playwright.sync_api import Page, sync_playwright

ROOT = Path(__file__).resolve().parents[2]
DEMO = ROOT / "data" / "samples" / "demo_samples"
OUT = ROOT / "docs" / "final" / "screenshots"
REPLY_TIMEOUT_MS = 240_000
SKIP = set(filter(None, os.environ.get("DEMO_SKIP", "").split(",")))  # e.g. DEMO_SKIP=01


def demo_file(pattern: str) -> Path:
    hits = sorted(DEMO.glob(pattern))
    if not hits:
        raise FileNotFoundError(f"demo sample not found: {pattern} (run make_demo_samples.py first)")
    return hits[0]


def shot(page: Page, name: str, full: bool = True) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    page.wait_for_timeout(600)
    page.screenshot(path=str(OUT / f"{name}.png"), full_page=full)
    print("saved", name)


def goto(page: Page, base: str, key: str) -> None:
    page.goto(f"{base}/#/{key}", wait_until="networkidle")
    page.wait_for_timeout(800)


def new_chat(page: Page, base: str) -> None:
    """Start from an empty conversation so each screenshot shows one scenario."""
    goto(page, base, "chat")
    page.evaluate("sessionStorage.clear()")
    page.reload(wait_until="networkidle")
    page.wait_for_timeout(800)


def ask(page: Page, text: str, photo: Path | None = None, expect_approval: bool = False) -> None:
    before = page.locator(".msg-asst-wrap").count()
    if photo is not None:
        page.locator('input[type="file"]').set_input_files(str(photo))
        page.locator(".chat-attached-row").wait_for(state="visible", timeout=30_000)
    page.locator("#chat-q-input").fill(text)
    page.locator(".chat-send-btn").click()
    if expect_approval:
        page.locator(".chat-stream .approval-card-pending").wait_for(state="visible", timeout=REPLY_TIMEOUT_MS)
        return
    deadline = time.time() + REPLY_TIMEOUT_MS / 1000
    while time.time() < deadline:
        if page.locator(".msg-asst-wrap").count() > before and page.locator(".chat-send-btn").inner_text() != "送出中...":
            return
        if page.locator(".error-banner").count() > 0:
            raise RuntimeError("assistant turn failed: " + page.locator(".error-banner").inner_text())
        page.wait_for_timeout(1000)
    raise TimeoutError(f"no reply within {REPLY_TIMEOUT_MS} ms for: {text}")


def wait_reply_after_approval(page: Page, before: int) -> None:
    page.locator(".msg-asst-wrap").nth(before).wait_for(state="visible", timeout=REPLY_TIMEOUT_MS)
    page.wait_for_timeout(1500)


def attempt(name: str, fn, results: dict[str, str], tries: int = 3) -> None:
    """Run one scenario; cloud models occasionally return HTTP 503/429, so retry from a fresh chat."""
    for n in range(1, tries + 1):
        try:
            fn()
            results[name] = "ok" if n == 1 else f"ok (attempt {n})"
            return
        except Exception as exc:  # noqa: BLE001 - report and retry any scenario failure
            results[name] = f"failed: {str(exc).splitlines()[0][:200]}"
            print(name, "attempt", n, results[name])
            time.sleep(20)


def run(base: str, channel: str, pages_only: bool = False, video: bool = False) -> dict[str, str]:
    results: dict[str, str] = {}
    with sync_playwright() as pw:
        # Headless Chromium under WSL can stop producing frames; on Windows use --channel msedge.
        browser = pw.chromium.launch(channel=channel)
        size = {"width": 1440, "height": 1000}
        # --video records the whole session as a demo video (docs/final/video/*.webm).
        context = browser.new_context(viewport=size, locale="zh-TW",
                                      **({"record_video_dir": str(OUT.parent / "video"), "record_video_size": size} if video else {}))
        page = context.new_page()
        errors: list[str] = []
        page.on("pageerror", lambda e: errors.append(str(e)))

        def scene() -> None:
            new_chat(page, base)
            ask(page, "請檢查這張照片，和工單 W-0002 比對看看數量對不對。", demo_file("*_scene_W0002.png"))
            shot(page, "01_chat_scene_workorder")

        def catalog() -> None:
            new_chat(page, base)
            ask(page, "目前有哪些類別？哪些類別最容易搞混？類別 1 有什麼外觀特徵？")
            shot(page, "02_chat_class_catalog")

        def order_confirm() -> None:
            # The practical loop: one kitting tray photo checked against its work order, then confirmed.
            new_chat(page, base)
            ask(page, "請和工單 DEMO-01 比對", demo_file("01_known_cls1.png"))
            page.locator(".photo-confirm-bar .btn-primary").last.click()
            page.locator(".photo-confirm-note").last.wait_for(state="visible", timeout=30_000)
            shot(page, "14_chat_order_confirmed", full=False)
            ask(page, "類別 9 出現在哪些工單裡？")
            shot(page, "15_chat_orders_table", full=False)
            # A second confirmed photo, then turn this conversation's confirmed counts into a new work order.
            ask(page, "這是哪一類？", demo_file("02_known_cls2.png"))
            page.locator(".photo-confirm-bar .btn-primary").last.click()
            page.locator(".photo-confirm-note").last.wait_for(state="visible", timeout=30_000)
            panel = page.locator("section.conv-order")
            panel.get_by_role("button", name="彙整這次對話").click()
            panel.locator(".conv-order-items li").first.wait_for(state="visible", timeout=15_000)
            panel.locator("input.mono").fill(time.strftime("WO-%m%d-%H%M"))
            panel.get_by_role("button", name="開立工單").click()
            panel.locator(".photo-confirm-note").wait_for(state="visible", timeout=15_000)
            panel.scroll_into_view_if_needed()
            shot(page, "20_chat_order_from_conversation", full=False)

        def unseen() -> None:
            new_chat(page, base)
            ask(page, "這是哪一類零件？如果是沒看過的零件，請直接送審建立新類別。",
                demo_file("*_unseen_A_view1.png"), expect_approval=True)
            shot(page, "03_chat_unseen_pending_approval")
            before = page.locator(".msg-asst-wrap").count()
            page.locator(".chat-stream .approval-card-pending .btn-primary").click()
            wait_reply_after_approval(page, before)
            shot(page, "04_chat_new_class_approved")

        def recognize() -> None:
            # Continues the conversation of unseen(); the new class must already exist.
            ask(page, "再看這張，是哪一類？", demo_file("*_unseen_A_view2.png"))
            shot(page, "05_chat_new_class_recognized")

        def oversized() -> None:
            new_chat(page, base)
            ask(page, "請幫我找出這張照片裡的全部零件。", demo_file("*_edge_oversized.png"))
            shot(page, "06_chat_oversized_retry")

        if not pages_only:
            if "01" not in SKIP:
                attempt("scene", scene, results)
            attempt("catalog", catalog, results)
            attempt("unseen", unseen, results, tries=1)
            if results.get("unseen", "").startswith("ok"):
                attempt("recognize", recognize, results, tries=2)
            attempt("oversized", oversized, results)
            attempt("order_confirm", order_confirm, results)

        goto(page, base, "classes")
        shot(page, "07_classes_overview")
        # Class 16 is ~99% similar to class 17 on a fresh build: a good confusable-class example.
        cards = page.locator(".class-card-btn")
        if cards.count() > 15:
            cards.nth(15).click()
            page.wait_for_timeout(1500)
            shot(page, "08_classes_detail_confusable")
            page.locator(".detail-hero .zoom-trigger").click()
            page.locator(".zoom-dialog").wait_for(state="visible", timeout=10_000)
            shot(page, "16_classes_zoom", full=False)
            page.keyboard.press("Escape")
        goto(page, base, "orders")
        shot(page, "17_orders_list")
        page.get_by_role("button", name="DEMO-05", exact=True).click()
        page.wait_for_timeout(1000)
        shot(page, "18_order_editor", full=False)
        goto(page, base, "datasets")
        shot(page, "19_datasets")
        goto(page, base, "candidates")
        shot(page, "09_candidates")
        goto(page, base, "inspections")
        shot(page, "10_inspections")
        rows = page.locator(".inspections-table-card tbody > tr")
        if rows.count() > 0:
            rows.first.get_by_role("button", name="確認／更正", exact=True).click()
            page.wait_for_timeout(1000)
            shot(page, "11_inspection_confirm_panel")
        goto(page, base, "tools")
        shot(page, "12_tools_and_failures")
        goto(page, base, "models")
        shot(page, "13_models_settings")

        results["page_errors"] = json.dumps(errors, ensure_ascii=False)
        context.close()  # finalises the video file when recording
        browser.close()
    return results


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:28402")
    ap.add_argument("--channel", default="chromium", help="Playwright browser channel, e.g. chromium or msedge")
    ap.add_argument("--pages-only", action="store_true", help="only re-capture the non-chat pages (07-13)")
    ap.add_argument("--video", action="store_true", help="also record the session to docs/final/video/")
    args = ap.parse_args()
    print(run(args.base, args.channel, args.pages_only, args.video))
