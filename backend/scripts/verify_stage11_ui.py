"""驗證已啟動的 Stage 11 UI；從專案根目錄以 backend/.venv/bin/python 執行。"""

from collections import Counter
from copy import deepcopy
import json
from pathlib import Path
import sys

from playwright.sync_api import expect, sync_playwright
from sqlalchemy import null, select

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from app.db.models import EvalTask, Inspection, ModelEntry
from app.db.session import get_session_factory

API = "http://127.0.0.1:28401"
UI = "http://127.0.0.1:28402"
NOTE = "現場複核完成"
FIELDS = ("confirmed_at", "confirmed_counts", "confirmed_note")
SHOT = ROOT / "docs/evidence/screenshots/stage11_confirm.png"


def get_json(request, path):
    response = request.get(f"{API}{path}")
    assert response.ok, f"GET {path}: HTTP {response.status}"
    return response.json()


def main():
    summary = {"ui": "failed", "restored": False}
    inspection_id, original = None, None
    sf = get_session_factory()
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True, timeout=15000)
            try:
                page = browser.new_page(viewport={"width": 1440, "height": 960})
                page.set_default_timeout(15000)
                # 使用實際列表回應辨認第一列，避免 DB 排序或期間不同而還原錯筆。
                with page.expect_response(
                    lambda r: "/api/inspections?" in r.url and r.request.method == "GET"
                ) as listing:
                    page.goto(f"{UI}/#/inspections")
                assert listing.value.ok, f"檢驗列表 HTTP {listing.value.status}"
                items = listing.value.json()["items"]
                assert items, "今天沒有檢驗紀錄，請先準備一筆既有紀錄。"
                inspection_id = items[0]["inspection_id"]
                with sf() as db:
                    row = db.get(Inspection, inspection_id)
                    assert row is not None, "UI 與腳本必須連接同一資料庫。"
                    original = {key: deepcopy(getattr(row, key)) for key in FIELDS}
                    counts_sql_null = db.scalar(select(Inspection.confirmed_counts.is_(None)).where(
                        Inspection.inspection_id == inspection_id
                    ))
                summary["inspection_id"] = inspection_id
                first = page.locator(".inspections-table-card tbody > tr").first
                first.get_by_role("button", name="確認／更正", exact=True).click()
                panel = page.get_by_role("form", name="確認／更正", exact=True)
                note = panel.get_by_role("textbox", name="確認備註", exact=True)
                expect(note).to_be_enabled()
                note.fill(NOTE)
                with page.expect_response(
                    lambda r: r.url.endswith(f"/inspections/{inspection_id}/confirm")
                    and r.request.method == "POST"
                ) as confirmation:
                    panel.get_by_role("button", name="確認點交結果", exact=True).click()
                assert confirmation.value.ok, f"確認 HTTP {confirmation.value.status}"
                saved = confirmation.value.json()
                assert saved["confirmed_at"] and saved["confirmed_note"] == NOTE
                expect(panel).not_to_be_visible()
                expect(first.get_by_text("已確認", exact=False)).to_be_visible()
                # 備註顯示在編輯面板，送出後重新開啟以驗證立即可見。
                first.get_by_role("button", name="確認／更正", exact=True).click()
                expect(note).to_have_value(NOTE)
                summary["immediate"] = True
                SHOT.parent.mkdir(parents=True, exist_ok=True)
                page.screenshot(path=str(SHOT), full_page=True)
                page.reload()
                expect(first.get_by_text("已確認", exact=False)).to_be_visible()
                with page.expect_response(
                    lambda r: r.url.endswith(f"/api/inspections/{inspection_id}")
                    and r.request.method == "GET"
                ) as detail:
                    first.get_by_role("button", name="確認／更正", exact=True).click()
                assert detail.value.ok and detail.value.json()["inspection_id"] == inspection_id
                expect(note).to_have_value(NOTE)
                summary.update(ui="passed", persisted=True, screenshot=str(SHOT.relative_to(ROOT)))
                # 本專案的評測 API 為 /models/{id}/evaluation，total_tasks 即同步題數。
                with sf() as db:
                    model_id = db.execute(select(ModelEntry.model_id).where(
                        ModelEntry.kind == "chat"
                    ).order_by(ModelEntry.is_active.desc(), ModelEntry.model_id)).scalars().first()
                    counts = dict(Counter(db.execute(select(EvalTask.task_type)).scalars()))
                assert model_id is not None, "需要至少一個聊天模型才能查詢評測 API。"
                path = f"/api/models/{model_id}/evaluation"
                evaluation = get_json(page.request, path)
                summary["evaluation"] = {"endpoint": path, "by_type": counts, **evaluation}
                assert evaluation["total_tasks"] == 40, "API 評測題數尚未同步為 40 題。"
                assert counts == dict.fromkeys(("single", "multi", "write", "refuse", "recover"), 8)
            finally:
                browser.close()
    finally:
        try:
            if original is not None:
                with sf() as db:
                    row = db.get(Inspection, inspection_id)
                    assert row is not None, "無法還原：檢驗紀錄已消失。"
                    for key, value in original.items():
                        setattr(row, key, value)
                    if counts_sql_null:
                        row.confirmed_counts = null()  # 保留 SQL NULL，避免改寫成 JSON null。
                    db.commit()
                with sf() as db:
                    restored = db.get(Inspection, inspection_id)
                    assert all(getattr(restored, key) == value for key, value in original.items())
                summary["restored"] = True
        finally:
            print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
