你是獨立的審查者（Claude Code / Opus）。請複審**第 6 步（複審 r3：本機模型助理、問助理畫面、即時步驟、核准流程）**，逐一查核前次複審 `docs/reviews/stage-6-r2.md` 指出的全部剩餘「不通過」項目（`1.5`、`N1`）與附註（`N2`–`N4`），並抽驗實機證據與三方對帳。

規則：
1. 只相信你自己看到或執行出來的結果，不要修改任何專案檔案或資料庫資料。
2. **請把完整逐項檢查報告（包含檔案與行號、你親自執行的指令與輸出）直接印在你的最終回覆文字中（stdout）**。
3. 每一項給出「通過」、「不通過」或「無法驗證」並附具體依據。
4. 執行測試或編譯指令時請使用暫存目錄（例如 `LOG_DIR=/tmp/rev6r3_logs`、`--outDir /tmp/rev6r3_dist`），勿更動 `logs/app.log` 或 `docs/evidence/`。

複審項目（對照 `docs/reviews/stage-6-r2.md` 與 SPEC 10.4）：
1. **`1.5`（`errors.py` 集中管理）**：
   - 檢查 `backend/app/errors.py` 是否新增 `ERR_TOOL_RPC_ERROR` 與 `ERR_TOOL_CALL_FAILED`，以及 `backend/app/agent/client.py`、`services/chat.py`、`services/chat_inspections.py`、`services/chat_models.py`、`services/approval.py` 是否已全數改用 `ERR_*` 常數、無剩餘硬編碼使用者可見錯誤字串。
2. **`N1`（`llm.exchange` 中的 `tool_calls` 摘要可讀性）**：
   - 檢查 `backend/app/agent/events.py` `AppLlmAuditBridge` 如何格式化 `tool_calls`；
   - 核對 `docs/evidence/stage-6-r3-app.log` 中 `7519..7793` 行是否確實記錄具名工具與參數（例如 `"locate_parts({find_mode='all', image_id=90})"` 與 `'propose_class({candidate_id=42})'`、`'propose_class({candidate_id=43})'`），且 `input_tokens` / `output_tokens` 維持真實數字、`agent.run.finish` 具備用量統計、沒有明文金鑰外洩。
3. **`N2` / `OQ-020`（如實揭露未掛載流程 Skill 時 3B 模型行為）**：
   - 檢查 `docs/open-questions.md`（`OQ-020`）與 `docs/test-report.md` 第 6.1 節是否誠實揭露 Turn 1 未續呼 `classify_parts` 臆測類別、Turn 2 拒絕後模型文字仍誤寫已建立、Turn 3 核准後誤提 `0.75` 門檻等實測誤差，且系統前端仍以資料庫結構化結果為準。
4. **`N3`（`stage-6-approval-approved.png` 截圖捲動完整性）**：
   - 檢查 `backend/scripts/verify_stage6_browser.py` 是否確實捲動 `.chat-stream` 至底部並等待回覆渲染完成；
   - 使用 Read 檢視 `docs/evidence/screenshots/stage-6-approval-approved.png`（及需要時對照其他 `stage-6-*.png`），確認第 2、3 輪對話、「已核准建立「類別 76」」步驟狀態與助理回覆皆清晰可見，無截斷或白畫面。
5. **`N4`、證據雜湊、逐字日誌對帳與 `REC-017`**：
   - 檢查 `docs/test-report.md` 頂部清單收錄 `stage-6-r3-app.log`、第 6.1 節文字已修正為 `< 300 行`；
   - 計算 `sha256sum docs/evidence/stage-6-r3-app.log` 核對報告記載值；
   - 執行 `sed -n '7519,7793p' docs/evidence/stage-6-r3-app.log` 與報告第 6.3 節逐字 `diff`，並驗證該區間全部 50 個 `request_id` 皆列入清單（0 遺漏、0 多餘）；
   - 核對 `docs/record.md` `REC-017` 描述與實測行數（`wc -l` 確認第 6 步全部 `.py`/`.tsx`/`.ts`/`.css` 檔案 `< 300` 行）。
6. **自動化測試、前端建置與資料庫三方唯讀對帳**：
   - 執行 `mkdir -p /tmp/rev6r3_logs && LOG_DIR=/tmp/rev6r3_logs PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=backend backend/.venv/bin/python -m pytest -p no:cacheprovider backend/tests/test_stage6_chat.py -k "line_limits or logging_redaction" -v` 與 `LOG_DIR=/tmp/rev6r3_logs PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=backend backend/.venv/bin/python -m pytest -p no:cacheprovider backend/tests/test_stage4_readonly_ui.py -k "line_limits_and_layer_isolation" -v`；
   - 執行 `npm --prefix frontend exec tsc -- --noEmit` 與 `npm --prefix frontend exec vite build -- --outDir /tmp/rev6r3_dist`；
   - 以 PostgreSQL 唯讀交易檢查基準資料（`active_cls=24`、`sample_image=576`、`candidate=0`、`conversation=0`、`message=0`、`inspection=1`）與 `tool_call` `399, 400, 401`（`message_id IS NULL`）、`approval` `76, 77` 與報告第 6.4 節一致，且確認 `logs/app.log` 末行未遭本次審查變動。

最後請附上「審查總結」，逐一列出所有「通過」、「不通過」與「無法驗證」的項目。
