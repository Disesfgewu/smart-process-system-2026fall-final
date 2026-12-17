你是獨立的審查者（Claude Code / Opus）。請複審**第 7 步（複審 r2：新類別核准）**，重點查核前次審查 `docs/reviews/stage-7.md` 指出的「不通過」項目（`4-5`）、「無法驗證」項目（`4-3`）與測試覆蓋附註是否已徹底修正，並確認資料庫零殘留。

規則：
1. 只相信你自己看到或執行出來的結果，不要修改任何專案檔案或資料庫資料。
2. 測試日誌與建置產物一律導至 `/tmp/rev7r2_*`，絕對不可變動 `logs/app.log`、`docs/evidence/` 或資料庫基準。
3. **請把完整逐項檢查報告（包含檔案與行號、你親自執行的指令與輸出）直接印在你的最終回覆文字中（stdout）**。
4. 每一項給出「通過」、「不通過」或「無法驗證」並附依據。

複審項目：
1. **`4-5`（第 7 步測試清理與覆蓋完整度）**：
   - 檢查 `backend/tests/test_stage7_candidates.py`（確認 `< 300` 行）：是否已於 `finally:` 刪除該測試自建的人工 `Approval` 與 `ToolCall`（且先刪 `Approval` 再刪 `ToolCall` 並呼叫 `commit_and_log`），並補齊動態 `before_active_cls`、指定 `class_id` 合併、「不建立」不變更類別與樣本數、`no_merge_target`（`make_rollback_session_factory`）與 `reject` 同步關閉測試。
   - **重跑測試前後雙重查庫驗證零殘留**：
     1) 先檢查 `logs/app.log` 與 `docs/evidence/stage-7-r2-app.log` 之 `sha256sum` 及 PostgreSQL 讀取計數（記錄重跑前 `active_cls, samples, cands, convs, msgs, insps, tool_calls, approvals`）；
     2) 執行 `mkdir -p /tmp/rev7r2_logs && LOG_DIR=/tmp/rev7r2_logs PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=backend backend/.venv/bin/python -m pytest -p no:cacheprovider backend/tests/test_stage7_candidates.py -v`；
     3) 再次查詢 PostgreSQL 確認 **8 項計數完全不變（特別是 `tool_calls` 與 `approvals` 零新增）**，且 `logs/app.log` 雜湊完全不變。
2. **`4-3`（前端型別與建置）**：
   - 執行 `./frontend/node_modules/.bin/tsc --noEmit -p frontend/tsconfig.json` 與 `npm --prefix frontend exec vite build -- frontend --outDir /tmp/rev7r2_dist --emptyOutDir`，確認皆 `rc=0`。
3. **報告、雜湊、逐字比對與 `REC-018`**：
   - 核對 `docs/test-report.md` 頂部清單收錄 `stage-7-r2-app.log` 與 SHA-256 `16fd44491021b1be972da60f71c71284e97339fef69e9e5d8b3113ad24ff86a1`。
   - 計算 `sha256sum docs/evidence/stage-7-r2-app.log`，以 `sed -n '9134,9221p' docs/evidence/stage-7-r2-app.log` 與第 7.4 節逐字 `diff`（88 行，6 個 `request_id` 0 遺漏、0 多餘），並確認未洩漏 `.env` 金鑰。
   - 核對 `docs/record.md` `REC-018` 記載與實測行數相符。

最後請附上「審查總結」，逐一列出所有「通過」、「不通過」與「無法驗證」的項目。
