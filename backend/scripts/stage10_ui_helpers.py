"""階段 10 Playwright 瀏覽器共用輔助函式。"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from sqlalchemy import text

from app.db.session import get_engine

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SHOT_DIR = PROJECT_ROOT / "docs" / "evidence" / "screenshots"
STATE_FILE = Path("/tmp/stage10_e2e_state.json")


def wait_text(page: Any, text: str, timeout_ms: int = 45000) -> None:
    page.get_by_text(text, exact=False).first.wait_for(state="visible", timeout=timeout_ms)


def open_clean_page(
    browser: Any,
    base_url: str,
    route: str,
    req_logs: list[dict[str, Any]],
    conv_ids: list[int],
    uploaded_ids: list[int],
    page_errors: list[str],
    console_errors: list[str],
) -> tuple[Any, Any]:
    context = browser.new_context(viewport={"width": 1440, "height": 960})
    page = context.new_page()

    def on_response(resp: Any) -> None:
        if "/api/" not in resp.url or "poll=1" in resp.url:
            return
        req_logs.append(
            {
                "method": resp.request.method,
                "path": resp.url.split("/api", 1)[1],
                "status": resp.status,
                "request_id": resp.headers.get("x-request-id"),
            }
        )
        if resp.request.method == "POST" and resp.status == 200:
            try:
                data = resp.json()
                if resp.url.endswith("/api/conversations") and isinstance(data.get("conversation_id"), int):
                    cid = int(data["conversation_id"])
                    if cid not in conv_ids:
                        conv_ids.append(cid)
                elif resp.url.endswith("/api/images/upload") and isinstance(data.get("image_id"), int):
                    iid = int(data["image_id"])
                    if iid not in uploaded_ids:
                        uploaded_ids.append(iid)
            except Exception:
                pass

    page.on("response", on_response)
    page.on("pageerror", lambda err: page_errors.append(str(err)))
    page.on(
        "console",
        lambda msg: console_errors.append(msg.text) if msg.type == "error" else None,
    )
    page.goto(f"{base_url}/{route}", wait_until="networkidle")
    return context, page


def attach_and_send(
    page: Any,
    prompt: str,
    image_path: Path | None = None,
    expect_approval: bool = False,
    timeout_sec: int = 120,
) -> str:
    if image_path is not None:
        page.locator('input[type="file"]').set_input_files(str(image_path))
        wait_text(page, "已附上待送出照片", timeout_ms=25000)

    prev_asst = page.locator(".msg-asst-text").count()
    prev_cards = page.get_by_role("button", name="核准建立").count()
    page.get_by_role("textbox").fill(prompt)
    page.get_by_role("button", name="送出").click()

    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        if expect_approval:
            if page.get_by_role("button", name="核准建立").count() > prev_cards:
                return "approval"
            if (
                page.locator(".msg-asst-text").count() > prev_asst
                and page.get_by_role("button", name="送出").count() > 0
            ):
                return "reply"
        else:
            if (
                page.locator(".msg-asst-text").count() > prev_asst
                and page.get_by_role("button", name="送出").count() > 0
            ):
                return "reply"
        time.sleep(0.5)
    raise TimeoutError(f"等待對話回應逾時 ({timeout_sec}s): {prompt}")


def approve_or_reject_card(page: Any, approve: bool, timeout_sec: int = 90) -> str:
    prev_asst = page.locator(".msg-asst-text").count()
    btn_name = "核准建立" if approve else "不建立"
    page.get_by_role("button", name=btn_name).last.click()
    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        if (
            page.locator(".msg-asst-text").count() > prev_asst
            and page.get_by_role("button", name="送出").count() > 0
        ):
            return page.locator(".msg-asst-text").last.inner_text()
        time.sleep(0.5)
    raise TimeoutError(f"等待核准卡結束逾時 ({timeout_sec}s)")


def assert_no_secrets_in_dom(page: Any, secrets: list[str]) -> None:
    html = page.content()
    for sec in secrets:
        if sec and sec in html:
            raise AssertionError("畫面 DOM 出現未遮罩金鑰")


def write_json(path: Path, data: Any) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, default=str), encoding="utf-8")


def write_state(data: dict[str, Any]) -> None:
    STATE_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def read_state() -> dict[str, Any]:
    return json.loads(STATE_FILE.read_text(encoding="utf-8"))


def run_ro_sql(sql: str) -> list[dict[str, Any]]:
    with get_engine().connect() as conn:
        conn.execute(text("SET TRANSACTION READ ONLY"))
        rows = conn.execute(text(sql)).mappings().all()
        return [
            {k: (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in dict(r).items()}
            for r in rows
        ]


def collect_rids(req_logs: list[dict[str, Any]], start_idx: int) -> list[str]:
    seen: list[str] = []
    for item in req_logs[start_idx:]:
        rid = item.get("request_id")
        if isinstance(rid, str) and rid and rid not in seen:
            seen.append(rid)
    return seen


def resolve_sql_placeholders(sql: str) -> str:
    """將 SQL 內的 {last_*} 佔位詞替換為當下資料庫實際主鍵，確保每條查證鎖定該筆操作。"""
    queries = {
        "{last_insp_id}": "SELECT COALESCE(max(inspection_id), 0) AS v FROM inspection",
        "{last_det_id}": "SELECT COALESCE(max(detection_id), 0) AS v FROM detection",
        "{last_cand_id}": "SELECT COALESCE(max(candidate_id), 0) AS v FROM candidate",
        "{last_rej_cand_id}": "SELECT COALESCE(max(candidate_id), 0) AS v FROM candidate WHERE status = 'rejected'",
        "{last_call_id}": "SELECT COALESCE(max(call_id), 0) AS v FROM tool_call",
        "{last_eval_run_id}": "SELECT COALESCE(max(run_id), 0) AS v FROM eval_run",
    }
    resolved = sql
    for token, q in queries.items():
        if token in resolved:
            val = run_ro_sql(q)[0]["v"]
            resolved = resolved.replace(token, str(int(val)))
    return resolved


def record_ev(
    ev_map: dict[str, dict[str, Any]],
    key: str,
    req_logs: list[dict[str, Any]],
    start_idx: int,
    sqls: list[str],
    extra: dict[str, Any] | None = None,
) -> None:
    resolved_sqls = [resolve_sql_placeholders(s.strip()) for s in sqls]
    db_checks = [{"sql": s, "rows": run_ro_sql(s)} for s in resolved_sqls]
    entry: dict[str, Any] = {"request_ids": collect_rids(req_logs, start_idx), "db_checks": db_checks}
    if extra:
        entry.update(extra)
    ev_map[key] = entry


def run_chat_case(
    browser: Any,
    base_url: str,
    shot_name: str,
    prompt: str,
    image_path: Path | None,
    req_logs: list[dict[str, Any]],
    conv_ids: list[int],
    uploaded_ids: list[int],
    page_errors: list[str],
    console_errors: list[str],
    ev_map: dict[str, dict[str, Any]],
    ev_key: str,
    sqls: list[str],
    expect_kws: tuple[str, ...] = (),
) -> str:
    idx = len(req_logs)
    ctx, page = open_clean_page(browser, base_url, "#/chat", req_logs, conv_ids, uploaded_ids, page_errors, console_errors)
    attach_and_send(page, prompt, image_path)
    reply = page.locator(".msg-asst-text").last.inner_text()
    if expect_kws:
        assert any(k in reply for k in expect_kws), f"{ev_key}: {reply}"
    page.screenshot(path=str(SHOT_DIR / shot_name), full_page=True)
    record_ev(ev_map, ev_key, req_logs, idx, sqls)
    ctx.close()
    return reply


def run_models_t12_t11_t13(
    browser: Any,
    base_url: str,
    settings: Any,
    secrets: list[str],
    req_logs: list[dict[str, Any]],
    conv_ids: list[int],
    uploaded_ids: list[int],
    page_errors: list[str],
    console_errors: list[str],
    ev_map: dict[str, dict[str, Any]],
) -> None:
    idx_t12 = len(req_logs)
    ctx, page = open_clean_page(browser, base_url, "#/models", req_logs, conv_ids, uploaded_ids, page_errors, console_errors)
    page.get_by_role("tab", name="雲端服務").click()
    page.get_by_role("group", name="雲端服務").get_by_role("button", name="Google").click()
    if page.get_by_role("button", name="移除金鑰").count() > 0:
        page.get_by_role("button", name="移除金鑰").click()
        page.get_by_role("button", name="確定移除").click()
        wait_text(page, "輸入金鑰並按「讀取可用模型」後")
    page.locator("#provider-api-key-input").fill("AIzaInvalidBrowserTestKey000")
    page.get_by_role("button", name="讀取可用模型").click()
    wait_text(page, "金鑰驗證失敗，無法讀取服務的模型清單", timeout_ms=25000)
    wait_text(page, "輸入金鑰並按「讀取可用模型」後")
    page.screenshot(path=str(SHOT_DIR / "t12.png"), full_page=True)
    record_ev(ev_map, "T12", req_logs, idx_t12, ["SELECT provider FROM provider_credential WHERE provider='google'"])

    idx_t11 = len(req_logs)
    page.locator("#provider-api-key-input").fill(settings.google_api_key)
    page.get_by_role("button", name="讀取可用模型").click()
    wait_text(page, "金鑰已儲存", timeout_ms=25000)
    page.locator("#provider-api-key-input").wait_for(state="hidden", timeout=10000)
    wait_text(page, "gemini-3.5-flash-lite", timeout_ms=25000)
    assert_no_secrets_in_dom(page, secrets)
    page.screenshot(path=str(SHOT_DIR / "t11.png"), full_page=True)
    record_ev(ev_map, "T11", req_logs, idx_t11, ["SELECT provider, length(encode(key_encrypted, 'hex')) AS enc_len FROM provider_credential WHERE provider='google'", "SELECT count(*) AS google_models FROM model WHERE provider='google'"])

    idx_t13 = len(req_logs)
    page.get_by_role("group", name="可用模型").get_by_role("button", name="gemini-3.5-flash-lite", exact=False).first.click()
    page.get_by_role("button", name="讓助理使用這個模型").click()
    wait_text(page, "助理目前使用：gemini-3.5-flash-lite")
    if page.locator(".models-metric-value:not(.models-metric-value-empty)").count() == 0:
        page.get_by_role("button", name="評測這個模型").click()
        page.get_by_role("button", name="評測中...").wait_for(state="visible", timeout=15000)
        page.get_by_role("button", name="評測中...").wait_for(state="hidden", timeout=180000)
    page.locator(".models-metric-value:not(.models-metric-value-empty)").first.wait_for(state="visible", timeout=15000)
    page.screenshot(path=str(SHOT_DIR / "t13_models.png"), full_page=True)
    ctx.close()
    run_chat_case(browser, base_url, "t13.png", "請幫我查詢工單 W-0001 需要哪些零件類別與數量？", None, req_logs, conv_ids, uploaded_ids, page_errors, console_errors, ev_map, "T13_tmp", [], ("45",))
    ev_map.pop("T13_tmp", None)
    record_ev(ev_map, "T13", req_logs, idx_t13, ["SELECT name, is_active FROM model WHERE kind='chat' AND is_active=true", "SELECT run_id, model_id, finished_at FROM eval_run WHERE run_id = {last_eval_run_id}"])

