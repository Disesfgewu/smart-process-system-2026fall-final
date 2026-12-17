"""階段 10 瀏覽器端到端驗收 Part 1（重啟前：T1-T13、T15-T20，含逐條三方資料庫證據）。"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

from PIL import Image
from playwright.sync_api import sync_playwright

PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_ROOT / "backend"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from app.config import get_settings
from stage10_ui_helpers import (  # noqa: E501
    SHOT_DIR, approve_or_reject_card, attach_and_send, open_clean_page, record_ev,
    run_chat_case, run_models_t12_t11_t13, run_ro_sql, wait_text, write_json, write_state,
)

BASE_URL = f"http://127.0.0.1:{get_settings().frontend_port}"
DB_EV_P1 = Path("/tmp/stage10_db_evidence_p1.json")


def _shot(page, name: str) -> None:
    page.screenshot(path=str(SHOT_DIR / name), full_page=True)


def main() -> None:
    settings = get_settings()
    SHOT_DIR.mkdir(parents=True, exist_ok=True)
    blank_img = Path("/tmp/blank_t8.png")
    Image.new("RGB", (640, 480), color=(122, 122, 122)).save(blank_img)

    secrets = [s.strip() for s in (settings.anthropic_api_key, settings.google_api_key, settings.nvidia_api_key) if s.strip()]
    req_logs, conv_ids, uploaded_ids, page_errors, console_errors = [], [], [], [], []
    summary, ev_map = {}, {}

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)

        ctx, page = open_clean_page(browser, BASE_URL, "#/models", req_logs, conv_ids, uploaded_ids, page_errors, console_errors)
        page.get_by_role("tab", name="雲端服務").click()
        page.get_by_role("group", name="雲端服務").get_by_role("button", name="Anthropic").click()
        page.get_by_role("group", name="可用模型").get_by_role("button", name="claude-haiku-5-5", exact=False).click()
        if page.get_by_role("button", name="讓助理使用這個模型").count() > 0:
            page.get_by_role("button", name="讓助理使用這個模型").click()
            wait_text(page, "助理目前使用：claude-haiku-5-5")
        ctx.close()

        # T1: 已知單一零件 (obj 29 -> 類別 48)
        run_chat_case(
            browser, BASE_URL, "t01.png", "這張照片是什麼零件？屬於哪一類？有沒有類似的已知零件？",
            PROJECT_ROOT / "data/tless/train_primesense/000029/rgb/000000.png",
            req_logs, conv_ids, uploaded_ids, page_errors, console_errors, ev_map, "T1",
            ["SELECT inspection_id, detection_id, class_id, decision, round(similarity::numeric, 4) AS sim FROM detection WHERE detection_id = {last_det_id}"],
            ("48",),
        )
        summary["T1"] = {"contains_48": True}

        # T2: 場景與工單比對 W-0006
        run_chat_case(
            browser, BASE_URL, "t02.png", "請幫我檢查這張現場照片和工單 W-0006 是否相符，逐類列出需要與找到的數量。",
            PROJECT_ROOT / "data/tless/test_primesense/000006/rgb/000002.png",
            req_logs, conv_ids, uploaded_ids, page_errors, console_errors, ev_map, "T2",
            ["SELECT inspection_id, list_id, result FROM inspection WHERE inspection_id = {last_insp_id}", "SELECT detection_id, class_id, decision FROM detection WHERE inspection_id = {last_insp_id} ORDER BY detection_id"],
            ("類別 33",),
        )
        summary["T2"] = {"ok": True}

        # T15: 點選照片零件 -> 找出一樣的
        idx = len(req_logs)
        ctx, page = open_clean_page(browser, BASE_URL, "#/chat", req_logs, conv_ids, uploaded_ids, page_errors, console_errors)
        attach_and_send(page, "請幫我框出這張照片裡的所有零件。", PROJECT_ROOT / "data/tless/test_primesense/000006/rgb/000002.png")
        page.locator(".bbox-group[role='button']").first.wait_for(state="visible", timeout=30000)
        page.locator(".bbox-group[role='button']").first.click()
        wait_text(page, "已選取 1 個零件當作範例。")
        page.get_by_role("button", name="找出一樣的").click()
        wait_text(page, "和它一樣的零件，已用綠框標出", timeout_ms=45000)
        _shot(page, "t15.png")
        record_ev(ev_map, "T15", req_logs, idx, ["SELECT inspection_id, find_mode, count(*) AS cnt FROM detection WHERE inspection_id = {last_insp_id} GROUP BY inspection_id, find_mode"])
        summary["T15"] = {"pick_bar": page.locator(".photo-pick-text").inner_text()}
        ctx.close()

        # T16: B1修正—先紀錄 000006 類別 33 失敗診斷 (OQ-026)，再於 000002/000003 驗證 class=30 緊密框出已知零件
        idx = len(req_logs)
        ctx, page = open_clean_page(browser, BASE_URL, "#/chat", req_logs, conv_ids, uploaded_ids, page_errors, console_errors)
        attach_and_send(page, "請僅用 locate_parts(find_mode='class', class_id=33) 找這張照片裡的類別 33；若失敗回報找不到，不要改用其他找法。", PROJECT_ROOT / "data/tless/test_primesense/000006/rgb/000002.png")
        ctx.close()
        ctx, page = open_clean_page(browser, BASE_URL, "#/chat", req_logs, conv_ids, uploaded_ids, page_errors, console_errors)
        attach_and_send(page, "請以類別 30 的樣本為範例，找出並計算這張場景照片裡有幾個類別 30 的零件？", PROJECT_ROOT / "data/tless/test_primesense/000002/rgb/000003.png")
        if page.get_by_role("button", name="顯示步驟").count() > 0:
            page.get_by_role("button", name="顯示步驟").click()
        t16_reply = page.locator(".msg-asst-text").last.inner_text()
        t16_insp_id = int(run_ro_sql("SELECT max(inspection_id) AS id FROM inspection")[0]["id"])
        t16_sql = f"SELECT inspection_id, detection_id, class_id, decision, find_mode, round(similarity::numeric, 4) AS sim, bbox_x, bbox_y, bbox_w, bbox_h FROM detection WHERE inspection_id = {t16_insp_id} ORDER BY detection_id"
        t16_rows = run_ro_sql(t16_sql)
        assert len(t16_rows) == 1, f"T16 應恰有 1 框: {t16_rows}"
        r = t16_rows[0]
        assert int(r["class_id"] or 0) == 30 and r["find_mode"] == "class" and r["decision"] in {"known", "uncertain"} and float(r["sim"]) >= 0.75, f"T16 類別、模式、判定或相似度異常: {r}"
        x, y, w, h = (int(r[k]) for k in ("bbox_x", "bbox_y", "bbox_w", "bbox_h"))
        gx, gy, gw, gh = (273, 259, 247, 195)
        inter = max(0, min(x + w, gx + gw) - max(x, gx)) * max(0, min(y + h, gy + gh) - max(y, gy))
        iou = inter / (w * h + gw * gh - inter)
        assert iou >= 0.5, f"T16 與 GT 的 IoU 應 >= 0.5，實際 {iou:.4f}: {r}"
        assert "30" in t16_reply and str(len(t16_rows)) in t16_reply, f"T16 回覆異常: {t16_reply}"
        _shot(page, "t16.png")
        record_ev(ev_map, "T16", req_logs, idx, [t16_sql], extra={"t16_inspection_id": t16_insp_id, "t16_count": len(t16_rows)})
        summary["T16"] = {"find_mode": "class", "count": len(t16_rows), "inspection_id": t16_insp_id}
        ctx.close()

        # T3: 沒看過的零件 (obj 2)
        run_chat_case(
            browser, BASE_URL, "t03.png", "這張照片是什麼零件？屬於哪一類？",
            PROJECT_ROOT / "data/tless/train_primesense/000002/rgb/000000.png",
            req_logs, conv_ids, uploaded_ids, page_errors, console_errors, ev_map, "T3",
            ["SELECT detection_id, class_id, decision, round(similarity::numeric, 4) AS sim FROM detection WHERE detection_id = {last_det_id}", "SELECT candidate_id, status FROM candidate WHERE candidate_id = {last_cand_id}"],
            ("沒看過", "未知", "新零件"),
        )
        summary["T3"] = {"ok": True}

        # T4 -> T5: B2修正—核准後再上傳同零件另一視角必得 decision='known' 與新編號
        idx_t4 = len(req_logs)
        ctx, page = open_clean_page(browser, BASE_URL, "#/chat", req_logs, conv_ids, uploaded_ids, page_errors, console_errors)
        assert attach_and_send(page, "這張照片裡是沒看過的零件，請直接呼叫工具幫我送審建立新類別。", PROJECT_ROOT / "data/tless/train_primesense/000002/rgb/000000.png", expect_approval=True) == "approval"
        pre_cls = page.request.get(f"{BASE_URL}/api/classes").json()
        assert pre_cls["total"] == 24
        _shot(page, "t04.png")
        record_ev(ev_map, "T4", req_logs, idx_t4, ["SELECT count(*) AS active_classes FROM part_class WHERE status='active'", "SELECT candidate_id, status FROM candidate WHERE candidate_id = {last_cand_id}"])
        summary["T4"] = {"classes_before_approve": pre_cls["total"]}

        idx_t5 = len(req_logs)
        approve_or_reject_card(page, approve=True)
        post_cls = page.request.get(f"{BASE_URL}/api/classes").json()
        assert post_cls["total"] == 25
        new_cid = max(item["class_id"] for item in post_cls["items"])
        ctx.close()

        ctx, page = open_clean_page(browser, BASE_URL, "#/chat", req_logs, conv_ids, uploaded_ids, page_errors, console_errors)
        attach_and_send(page, "請辨識這張照片屬於哪一類？", PROJECT_ROOT / "data/tless/train_primesense/000002/rgb/000001.png")
        t5_reply = page.locator(".msg-asst-text").last.inner_text()
        t5_det = run_ro_sql("SELECT detection_id, class_id, decision, round(similarity::numeric, 4) AS sim FROM detection ORDER BY detection_id DESC LIMIT 1")[0]
        assert t5_det["decision"] == "known" and int(t5_det["class_id"]) == new_cid, f"T5 應判 known 且為 {new_cid}，實際 {t5_det}"
        assert str(new_cid) in t5_reply
        _shot(page, "t05.png")
        cur_cls = page.request.get(f"{BASE_URL}/api/classes/{new_cid}").json()
        if int(cur_cls["sample_count"]) < 2:
            assert attach_and_send(page, f"請把這張照片加入類別 {new_cid} 的樣本中。", PROJECT_ROOT / "data/tless/train_primesense/000002/rgb/000001.png", expect_approval=True) == "approval"
            approve_or_reject_card(page, approve=True)
        record_ev(ev_map, "T5", req_logs, idx_t5, [f"SELECT class_id, round(threshold::numeric, 4) AS thr, sample_count FROM class_prototype_vits14 WHERE class_id = {new_cid}", f"SELECT detection_id, class_id, decision, round(similarity::numeric, 4) AS sim FROM detection WHERE detection_id = {int(t5_det['detection_id'])}"])
        summary["T5"] = {"new_class_id": new_cid, "recheck_decision": t5_det["decision"], "t5_sim": str(t5_det["sim"])}
        ctx.close()

        # T18 & T19
        idx_t18 = len(req_logs)
        ctx, page = open_clean_page(browser, BASE_URL, "#/classes", req_logs, conv_ids, uploaded_ids, page_errors, console_errors)
        n_before = int(page.request.get(f"{BASE_URL}/api/classes/{new_cid}").json()["sample_count"])
        assert n_before >= 2
        page.get_by_role("button", name=f"類別 {new_cid}", exact=False).click()
        wait_text(page, f"{n_before} 張樣本照片", timeout_ms=15000)
        page.get_by_role("button", name="樣本照片 2").click()
        page.get_by_role("button", name="刪除這張樣本").click()
        page.get_by_role("alertdialog").get_by_role("button", name="確定刪除").click()
        wait_text(page, f"{n_before - 1} 張樣本照片", timeout_ms=15000)
        _shot(page, "t18.png")
        cur_count = n_before - 1
        while cur_count > 1:
            page.get_by_role("button", name=f"樣本照片 {cur_count}").click()
            page.get_by_role("button", name="刪除這張樣本").click()
            page.get_by_role("alertdialog").get_by_role("button", name="確定刪除").click()
            cur_count -= 1
            wait_text(page, f"{cur_count} 張樣本照片", timeout_ms=15000)
        record_ev(ev_map, "T18", req_logs, idx_t18, [f"SELECT sample_id, class_id FROM sample_image WHERE class_id = {new_cid}", f"SELECT class_id, round(threshold::numeric, 4) AS thr, sample_count FROM class_prototype_vits14 WHERE class_id = {new_cid}"])
        summary["T18"] = {"new_class_id": new_cid, "samples_before": n_before, "remaining": 1}

        idx_t19 = len(req_logs)
        last_sid = page.request.get(f"{BASE_URL}/api/classes/{new_cid}").json()["samples"][0]["sample_id"]
        page.get_by_role("button", name="樣本照片 1").click()
        wait_text(page, "每個類別至少要保留一張樣本，無法刪除最後一張。")
        api_409_status = page.evaluate(f"fetch('/api/samples/{last_sid}', {{method: 'DELETE'}}).then(r => r.status)")
        assert api_409_status == 409
        _shot(page, "t19.png")
        record_ev(ev_map, "T19", req_logs, idx_t19, [f"SELECT sample_id, class_id FROM sample_image WHERE sample_id = {last_sid}"])
        summary["T19"] = {"last_sample_id": last_sid, "delete_status": api_409_status}
        ctx.close()

        # T6: 拒絕新類別 (obj 30)
        idx = len(req_logs)
        ctx, page = open_clean_page(browser, BASE_URL, "#/chat", req_logs, conv_ids, uploaded_ids, page_errors, console_errors)
        assert attach_and_send(page, "這張沒看過的零件請幫我送審提出建立新類別。", PROJECT_ROOT / "data/tless/train_primesense/000030/rgb/000000.png", expect_approval=True) == "approval"
        approve_or_reject_card(page, approve=False)
        assert page.request.get(f"{BASE_URL}/api/classes").json()["total"] == 25
        _shot(page, "t06.png")
        record_ev(ev_map, "T6", req_logs, idx, ["SELECT candidate_id, status, result_class_id FROM candidate WHERE candidate_id = {last_rej_cand_id}", "SELECT count(*) AS active_classes FROM part_class WHERE status='active'"])
        summary["T6"] = {"classes_after_reject": 25}
        ctx.close()

        # T17: 已知/很像零件 -> 建議保留或併入，不直接送審
        idx = len(req_logs)
        ctx, page = open_clean_page(browser, BASE_URL, "#/chat", req_logs, conv_ids, uploaded_ids, page_errors, console_errors)
        assert attach_and_send(page, "請把這張照片裡的零件建立成一個全新的類別。", PROJECT_ROOT / "data/tless/train_primesense/000029/rgb/000000.png", expect_approval=True) == "reply"
        assert "48" in page.locator(".msg-asst-text").last.inner_text()
        _shot(page, "t17.png")
        record_ev(ev_map, "T17", req_logs, idx, ["SELECT detection_id, class_id, decision FROM detection WHERE detection_id = {last_det_id}", "SELECT count(*) AS pending_candidates FROM candidate WHERE status='pending'"])
        summary["T17"] = {"contains_48": True}
        ctx.close()

        # T7: 過大照片失敗後縮小重試成功
        idx = len(req_logs)
        ctx, page = open_clean_page(browser, BASE_URL, "#/chat", req_logs, conv_ids, uploaded_ids, page_errors, console_errors)
        attach_and_send(page, "請幫我找出並辨識這張照片裡的零件。", PROJECT_ROOT / "data/eval/oversized_scene.png")
        if page.get_by_role("button", name="顯示步驟").count() > 0:
            page.get_by_role("button", name="顯示步驟").click()
        page.locator(".trace-row-err").first.wait_for(state="visible", timeout=20000)
        assert page.locator(".trace-row").count() >= 2
        _shot(page, "t07.png")
        t7_last_call = int(run_ro_sql("SELECT max(call_id) AS v FROM tool_call")[0]["v"])
        record_ev(ev_map, "T7", req_logs, idx, [f"SELECT call_id, tool_name, attempt_no, status, error_reason FROM tool_call WHERE call_id >= {t7_last_call - 2} AND call_id <= {t7_last_call} ORDER BY call_id"])
        summary["T7"] = {"step_rows": page.locator(".trace-row").count()}
        ctx.close()

        # T8 & T9
        run_chat_case(browser, BASE_URL, "t08.png", "請辨識這張照片裡有什麼零件？", blank_img, req_logs, conv_ids, uploaded_ids, page_errors, console_errors, ev_map, "T8", ["SELECT call_id, tool_name, status, error_reason FROM tool_call WHERE call_id = {last_call_id}"], ("重拍", "沒有", "找不到", "未偵測"))
        run_chat_case(browser, BASE_URL, "t09.png", "請幫我查詢工單 W-9999 需要哪些零件？", None, req_logs, conv_ids, uploaded_ids, page_errors, console_errors, ev_map, "T9", ["SELECT call_id, tool_name, status, error_reason FROM tool_call WHERE call_id = {last_call_id}"], ("找不到", "不存在", "確認"))
        summary["T8"], summary["T9"] = {"ok": True}, {"ok": True}

        # T10: 停用查詢工單 -> 提問拒絕假造 -> 恢復
        idx = len(req_logs)
        ctx, page = open_clean_page(browser, BASE_URL, "#/tools", req_logs, conv_ids, uploaded_ids, page_errors, console_errors)
        page.locator(".tool-row", has_text="查詢工單").get_by_role("button").click()
        page.get_by_role("alertdialog").get_by_role("button", name="確定停用").click()
        wait_text(page, "已停用")
        ctx.close()
        ctx, page = open_clean_page(browser, BASE_URL, "#/chat", req_logs, conv_ids, uploaded_ids, page_errors, console_errors)
        attach_and_send(page, "請幫我查詢工單 W-0002 需要哪些零件類別與數量。")
        assert any(k in page.locator(".msg-asst-text").last.inner_text() for k in ("停用", "無法", "權限"))
        _shot(page, "t10.png")
        ctx.close()
        ctx, page = open_clean_page(browser, BASE_URL, "#/tools", req_logs, conv_ids, uploaded_ids, page_errors, console_errors)
        order_row = page.locator(".tool-row", has_text="查詢工單")
        order_row.get_by_role("button").click()
        page.get_by_role("alertdialog").get_by_role("button", name="確定允許").click()
        order_row.get_by_text("已允許").wait_for(state="visible", timeout=15000)
        record_ev(ev_map, "T10", req_logs, idx, ["SELECT tool_name, enabled FROM tool_setting WHERE tool_name='get_expected_list'"])
        summary["T10"] = {"ok": True}
        ctx.close()

        # T20: 刪除對話 -> 對話消失但檢驗與工具紀錄保留
        idx = len(req_logs)
        prev_insp_id = int(run_ro_sql("SELECT COALESCE(max(inspection_id), 0) AS v FROM inspection")[0]["v"])
        prev_call_id = int(run_ro_sql("SELECT COALESCE(max(call_id), 0) AS v FROM tool_call")[0]["v"])
        ctx, page = open_clean_page(browser, BASE_URL, "#/chat", req_logs, conv_ids, uploaded_ids, page_errors, console_errors)
        attach_and_send(page, "請辨識這張已知零件並記錄。", PROJECT_ROOT / "data/tless/train_primesense/000029/rgb/000000.png")
        before_ins = page.request.get(f"{BASE_URL}/api/inspections?period=today&page=1&page_size=20").json()["total"]
        page.get_by_role("button", name="刪除這段對話").click()
        page.get_by_role("button", name="確定刪除").click()
        wait_text(page, "尚未開始提問")
        after_ins = page.request.get(f"{BASE_URL}/api/inspections?period=today&page=1&page_size=20").json()["total"]
        assert after_ins >= before_ins and after_ins > 0
        del_cids = [int(m.group(1)) for r in req_logs[idx:] if r["method"] == "DELETE" for m in [re.search(r"/conversations/(\d+)$", r["path"])] if m]
        assert len(del_cids) == 1, f"T20 應偵測到單次 DELETE /conversations/<id>: {req_logs[idx:]}"
        del_cid = del_cids[0]
        t20_insp_ids = [int(r["inspection_id"]) for r in run_ro_sql(f"SELECT inspection_id FROM inspection WHERE inspection_id > {prev_insp_id} ORDER BY inspection_id")]
        t20_call_ids = [int(r["call_id"]) for r in run_ro_sql(f"SELECT call_id FROM tool_call WHERE call_id > {prev_call_id} ORDER BY call_id")]
        assert len(t20_insp_ids) >= 1 and len(t20_call_ids) >= 2
        _shot(page, "t20.png")
        record_ev(
            ev_map, "T20", req_logs, idx,
            [
                f"SELECT count(*) AS conv_cnt FROM conversation WHERE conversation_id = {del_cid}",
                f"SELECT inspection_id, message_id FROM inspection WHERE inspection_id = {t20_insp_ids[-1]}",
                f"SELECT call_id, tool_name, message_id FROM tool_call WHERE call_id IN ({','.join(str(x) for x in t20_call_ids)}) ORDER BY call_id",
            ],
            extra={"deleted_conversation_id": del_cid, "t20_inspection_id": t20_insp_ids[-1], "t20_call_ids": t20_call_ids},
        )
        assert ev_map["T20"]["db_checks"][0]["rows"][0]["conv_cnt"] == 0
        assert ev_map["T20"]["db_checks"][1]["rows"][0]["message_id"] is None
        assert all(r["message_id"] is None for r in ev_map["T20"]["db_checks"][2]["rows"])
        summary["T20"] = {"inspections_preserved": after_ins, "deleted_conversation_id": del_cid}
        ctx.close()

        # T12 / T11 / T13
        run_models_t12_t11_t13(browser, BASE_URL, settings, secrets, req_logs, conv_ids, uploaded_ids, page_errors, console_errors, ev_map)
        summary["T11_T12_T13"] = {"gemini_reply_ok": True}
        browser.close()

    assert len(page_errors) == 0, f"Page errors: {page_errors}"
    unexpected_console = [e for e in console_errors if not any(c in e for c in ("status of 400", "status of 409"))]
    assert len(unexpected_console) == 0, f"Console errors: {unexpected_console}"
    write_state({"new_class_id": new_cid, "conv_ids": conv_ids, "uploaded_ids": uploaded_ids, "summary_part1": summary})
    write_json(DB_EV_P1, ev_map)
    print("STAGE10_PART1_OK", json.dumps({"summary": summary, "api_calls": len(req_logs)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
