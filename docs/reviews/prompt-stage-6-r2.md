你是獨立的審查者（Claude Code / Opus）。請複審**第 6 步（複審 r2：本機模型助理、問助理畫面、即時步驟、核准流程）**，重點逐一查核前次審查 `docs/reviews/stage-6.md` 列出的全部 9 項「不通過」與附註是否皆已徹底修正。

規則：
1. 只相信你自己看到或執行出來的結果，不要修改任何檔案。
2. **請把完整逐項檢查報告（包含檔案與行號、你親自執行的指令與輸出）直接印在你的最終回覆文字中（stdout）**。
3. 每一項給出「通過」、「不通過」或「無法驗證」並附依據。
4. 請勿永久更動資料庫 24 類／576 樣本或改寫 `logs/app.log`／`docs/evidence/`。

複審項目（對照 `docs/reviews/stage-6.md` 全部問題與 SPEC 10.4）：
1. **前次 9 項「不通過」逐一覆核**：
   - **1.5（errors.py 集中管理）**：檢查 `backend/app/errors.py`、`agent/client.py`、`services/chat.py`、`services/chat_inspections.py`、`services/chat_models.py`、`services/approval.py` 是否全數改用 `ERR_*` 常數，不再散落硬編碼白話字串。
   - **2.3（`step_finished` 白話說明與前端顯示）**：檢查 `services/tool_audit.py`（`summarize_tool_step`）、`agent/mcp_runner.py`（成功時送出 `summary`）、`frontend/src/hooks/useChatSession.ts` 與 `ChatMessageList.tsx` 是否顯示且保留步驟白話摘要。
   - **2.4（SSE 即時事件日誌）**：檢查 `agent/events.py` `publish()` 與 `docs/evidence/stage-6-r2-app.log` 是否確實包含 `sse.step_started`、`sse.step_finished`、`sse.approval_required`、`sse.approval_resolved`、`sse.message`。
   - **2.5（完整提問、回答、LLM 請求／回應與真實 token 用量）**：檢查 `applog.py` 與 `tool_audit.py` 是否正確放行 `*_tokens` 數值同時仍遮罩字串型 `token`/`api_key`；檢查 `events.py` `AppLlmAuditBridge` 與 `client.py`、`chat.py`、`chat_inspections.py`，並於 `stage-6-r2-app.log` 驗證出現完整 `chat.user_message`、`chat.assistant_message`、`llm.exchange`（含真實數字 `input_tokens`、`output_tokens`、`agent.run.finish` usage）。
   - **4.5 / 4.6 / 4.7（證據總表、涵蓋全部 request_id 與真實瀏覽器截圖）**：
     - 核對 `docs/test-report.md` 頂部清單收錄 `stage-6-app.log` 與 `stage-6-r2-app.log`。
     - 計算 `sha256sum docs/evidence/stage-6-r2-app.log` 與報告比對；執行 `sed -n '6801,7075p' docs/evidence/stage-6-r2-app.log` 與報告第 6.3 節逐字 `diff`；確認報告列出的所有 `request_id` 皆完整包含在 6801–7075 區間內（無遺漏）。
     - 使用 Read 檢視 `docs/evidence/screenshots/stage-6-*.png`（5 張截圖），核對畫面內容、按鈕與日誌／資料庫三方一致性。
   - **4.12（`REC-016` 與 `REC-017`）**：核對 `docs/record.md` 檔名與 `wc -l` 實際行數（並檢查全部第 6 步前後端檔案皆 `< 300` 行）。
2. **附註與實機驗證檢查**：
   - 核對 `find_same_in_inspection_service` 與 `ChatPhotoCard.tsx`（`extra_boxes`）、`chat_models.py`（`_detect_ollama_tools_support`）、`i18n/chat.ts` 提示文字修改。
   - 執行唯讀檢查：`PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=backend backend/.venv/bin/python -m pytest -p no:cacheprovider backend/tests/test_stage6_chat.py -k "line_limits or logging_redaction" -v` 與 `test_architecture_line_limits_and_layer_isolation`，確認 `logs/app.log` 雜湊不變，且確認前端 `tsc --noEmit` 與 `vite build --outDir /tmp/rev6r2_dist` 通過。
   - 查詢 PostgreSQL（`BEGIN READ ONLY ... ROLLBACK`）確認 24 類、576 樣本、0 候選、0 對話、1 檢驗，以及 `tool_call` `361–363`（`message_id` 為 NULL）、`approval` `67–68` 與報告一致。

最後請列出「審查總結」，清楚列出所有「通過」、「不通過」與「無法驗證」的項目。
