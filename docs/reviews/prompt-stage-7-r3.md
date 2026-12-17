你是獨立的審查者（Claude Code / Opus）。請複審**第 7 步（複審 r3：新類別核准）**，確認前次 `docs/reviews/stage-7-r2.md` 唯一的「不通過」項目（`4-5a` `data/uploads/` 磁碟暫存清理）及相關紀錄是否已徹底修正，且資料庫與磁碟皆零殘留。

規則：
1. 只相信你自己看到或執行出來的結果，不要修改任何專案檔案、磁碟上傳檔案或資料庫資料。
2. 測試日誌與建置產物一律導至 `/tmp/rev7r3_*`，絕對不可變動 `logs/app.log` 或 `docs/evidence/`。
3. **請把完整逐項檢查報告（包含檔案與行號、你親自執行的指令與輸出）直接印在你的最終回覆文字中（stdout）**。
4. 每一項給出「通過」、「不通過」或「無法驗證」並附依據。

複審項目：
1. **`4-5a`（磁碟暫存檔清理與前後一致性）**：
   - 檢查 `backend/tests/test_stage7_candidates.py`（確認 `< 300` 行）：檢查 `no_merge_target` 回滾測試是否具名接回 `temp_upload_path`、將 `rb_cand.nearest_class_id` 設為 `None`，並在內層 `finally:` 執行 `temp_upload_path.unlink(missing_ok=True)`。
   - **重跑測試前後雙重查驗（資料庫 + 磁碟目錄 + 日誌雜湊）**：
     1) 先檢查 `ls -la data/uploads/`、`sha256sum logs/app.log docs/evidence/stage-7-r3-app.log` 及 PostgreSQL 唯讀 8 項計數（`active_cls, samples, cands, convs, msgs, insps, tool_calls, approvals`）；
     2) 執行 `mkdir -p /tmp/rev7r3_logs && LOG_DIR=/tmp/rev7r3_logs PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=backend backend/.venv/bin/python -m pytest -p no:cacheprovider backend/tests/test_stage7_candidates.py -v`；
     3) 再次檢查 `ls -la data/uploads/`、`sha256sum logs/app.log` 與 PostgreSQL 唯讀 8 項計數，確認 **磁碟 `data/uploads/` 重跑前後皆為 `0` 個檔案（完全不變）、資料庫 8 項計數完全不變、`logs/app.log` 雜湊不變**。
2. **報告、雜湊、逐字比對與 `REC-018`**：
   - 核對 `docs/test-report.md` 頂部清單收錄 `stage-7-r3-app.log` 與 SHA-256 `9cced0023fe3fa85d1690583d46ccdc42fecb02744f4227432de6e057fc539a8`。
   - 計算 `sha256sum docs/evidence/stage-7-r3-app.log`，以 `sed -n '9222,9351p' docs/evidence/stage-7-r3-app.log` 與第 7.5 節逐字 `diff`（130 行，12 個 `request_id` 0 遺漏、0 多餘），並確認未洩漏 `.env` 金鑰。
   - 核對 `docs/record.md` `REC-018` 已補充行數（`test_stage7_candidates.py` 295 行）與磁碟零殘留說明。

最後請附上「審查總結」，逐一列出所有「通過」、「不通過」與「無法驗證」的項目。
