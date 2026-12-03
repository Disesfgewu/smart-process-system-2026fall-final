你是獨立的審查者（Claude Code / Opus）。請依專案根目錄 SPEC 以及前次複審報告 `docs/reviews/stage-5-r2.md`，對**第 5 步（複審 r3）**針對唯一剩餘不通過項目 **D4** 與相關規範進行最終查驗。

規則：
1. 只相信你自己看到或執行出來的結果，不要修改任何專案檔案、資料庫業務資料或 `logs/`／`docs/evidence/`。執行子程序或測試時請務必設定 `LOG_DIR=/tmp/s5r3_logs`，資料庫查詢請在唯讀交易內執行。
2. **請把完整檢查結果直接印在你的最終回覆文字中（stdout）**。
3. 每一項給出「通過」、「不通過」或「無法驗證」並附依據。

檢查項目：
1. **D4 完全修正驗證（`tool_setting` 異動與連鎖刪除子表皆有日誌，零未記日誌 `db.commit()`）**：
   - 讀 `backend/app/services/tool_audit.py`（`set_tool_enabled_service`）並檢查行數 `< 300`。
   - 搜尋 `backend/tests/test_stage5_mcp.py`、`backend/tests/stage5_helpers.py`、`backend/scripts/verify_stage5_mcp.py` 是否已零殘留直接 `db.commit()`，且全部改用 `set_tool_enabled_service` 或 `commit_and_log`。
   - 檢查 `docs/evidence/stage-5-r3-app.log` 第 5111–5117 行是否同時記錄 `db update tool_setting`（停用與重新啟用 `find_similar`）與 `service.tool_audit.set_enabled`，以及第 5097–5110、5169–5185 行是否逐筆記錄 `detection_embedding_vits14`、`candidate_image`、`sample_embedding_vits14` 等連鎖刪除子表之 `db delete`。
2. **消除 `-m app.agent.mcp_server` 重複載入警告**：
   - 檢查 `backend/app/agent/__init__.py` 與實測 `LOG_DIR=/tmp/s5r3_logs APP_REQUEST_ID=opus-s5r3-stdio backend/.venv/bin/python -m app.agent.mcp_server` 的 stderr 與 stdout，確認已無 `RuntimeWarning` 且 stdout 只有合法 JSON-RPC、`/tmp/s5r3_logs/app.log` 正常紀錄。
3. **SHA-256、162 行逐字比對與資料庫三方一致**：
   - 計算 `sha256sum docs/evidence/stage-5-r3-app.log` 並比對 `docs/test-report.md` 第 21 與 578 行。
   - 執行 `sed -n '5025,5186p' docs/evidence/stage-5-r3-app.log` 與 `docs/test-report.md` 5.4 節（共 162 行）逐字比對。
   - 確認 `head -4682 docs/evidence/stage-5-r3-app.log` 與 `docs/evidence/stage-5-r2-app.log` 完全相同。
   - 以唯讀 `psql` 查詢確認基準完整（`part_class=24`, `sample_image=576`, `candidate=0`, `inspection=1`, `tool_setting` 8 個全 `t`），以及 `tool_call`（ok=99, error=116, denied=16；`call_id=225..249`）、`approval`（approved=16, rejected=16；`approval_id=40..43`）。
   - 執行至少 3 項唯讀檢查（含上述 stdio 實測、`test_stage5_mcp.py -k architecture`、`test_stage2_unit.py`）。

最後請列出「複審總結（r3）」，明確列出「通過」、「不通過」與「無法驗證」項目。
