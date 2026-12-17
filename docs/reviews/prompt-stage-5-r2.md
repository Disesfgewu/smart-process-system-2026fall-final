你是獨立的審查者（Claude Code / Opus）。請依專案根目錄的規格文件《實驗用 Prompt SPEC：零件檢驗助理第一版.md》以及先前審查報告 `docs/reviews/stage-5.md`，對**第 5 步（複審 r2）**針對先前所有「不通過」（D1–D5）、附帶小問題與「無法驗證」項目進行複審。

規則：
1. 只相信你自己看到或執行出來的結果，不要修改任何專案檔案、資料庫業務資料或 `logs/`／`docs/evidence/`。若執行子程序或測試腳本，請務必設定 `LOG_DIR=/tmp/s5r2_logs`，資料庫檢查請使用 `SET TRANSACTION READ ONLY` 或 `BEGIN; ... ROLLBACK;` 或唯讀測試。
2. **請把完整逐項檢查報告（包含檔案與行號、你親自執行的指令與輸出）直接印在你的最終回覆文字中（stdout）**。
3. 每一項給出「通過」、「不通過」或「無法驗證」並附依據。

本次複審檢查項目：
1. **D1（失敗次數依「同一步驟」而非工具名稱累計）**：
   - 讀 `backend/app/services/tool_audit.py` 的 `build_step_key()` 與 `backend/app/agent/mcp_runner.py` 的使用處；核對 `docs/evidence/stage-5-r2-app.log` 第 4588–4592 行與資料庫 `call_id=174`（空白圖）及 `call_id=175`（範例框）是否各自獨立為 `attempt_no=1`，而 `call_id=172->173`（同圖縮小重試）為 `attempt_no=1->2`，`call_id=183..186` 同一步驟達 3 次後第 4 次擋下。
2. **D2（所有工具失敗日誌皆含白話原因與修正提示 `hint`）**：
   - 讀 `mcp_runner.py`（`_handle_failure`、`_precheck_tool`、`execute_write_tool`），檢查第 4578、4590–4604、4617–4625、4637、4644 行是否同時輸出 `reason=` 與 `hint=`。
3. **D3（stdio 子程序寫入日誌並接收 `request_id`）**：
   - 讀 `mcp_server.py`（`_call` 與 `__main__`）；親自用 `LOG_DIR=/tmp/s5r2_logs APP_REQUEST_ID=opus-s5r2-stdio backend/.venv/bin/python -m app.agent.mcp_server` 執行 stdio `initialize` + `tools/list`，確認 `/tmp/s5r2_logs/app.log` 出現帶 `opus-s5r2-stdio` 的 `[mcp.stdio.start]`、`[mcp.initialize]`、`[mcp.tools_list]`、`[mcp.stdio.stop]` 且 `stdout` 只有合法 JSON-RPC；並核對 `stage-5-r2-app.log` 第 4533–4536 行。
4. **D4（測試清理絕不刪除 `tool_call` / `approval` 稽核列，且所有 `db delete`/`db update` 寫入日誌）**：
   - 讀 `backend/tests/stage5_helpers.py` 確認無 `db.delete` 針對 `ToolCall` / `Approval`，且清理函式全透過 `commit_and_log` 記錄；核對 `stage-5-r2-app.log` 第 4605–4614、4669–4681 行與資料庫 `call_id=166..190`、`approval_id=30..33`。
5. **D5（無等待者時核准真正執行寫入，及核准後執行失敗的狀態語意）**：
   - 讀 `backend/app/services/approval.py`（`decide_approval_service` 與 `finalize_approval_service`）與 `mcp_runner.py`，並在交易內以 `BEGIN; ... ROLLBACK;`（或唯讀腳本搭配 `LOG_DIR=/tmp/s5r2_logs`）或程式碼驗證確認無等待者核准會真實執行 `approve_candidate_service`／`add_detection_sample_service`，且核准後失敗保留 `approval.status='approved'` 與 `tool_call.status='error'`。
6. **附帶問題與不可忽略之既有規範**：
   - 核對 `docs/test-report.md` 5.3 節與 `docs/record.md`（`REC-014` 行數、全檔 `< 300` 行、`REC-015`）及說明 `approval 30..32` `candidate_id=NULL` 原因。
   - 計算 `sha256sum docs/evidence/stage-5-r2-app.log`，並以 `sed -n '4533,4682p' docs/evidence/stage-5-r2-app.log` 與報告 5.3 節逐字比對；驗證資料庫 `part_class (active)=24`、`sample_image=576`、`candidate=0`、`inspection=1` 與 `tool_call`/`approval` 統計一致。
   - 可於 `LOG_DIR=/tmp/s5r2_logs` 下以唯讀／不觸動基準資料的方式執行至少 3 項驗證（例如 `pytest backend/tests/test_stage5_mcp.py -k architecture -v`、`test_stage2_unit.py`、上述 stdio 實測及 `psql` 查詢，或對 `test_stage5_mcp.py` 以檢視＋子集驗證）。

最後請給出「複審總結」，清楚列出所有「通過」、「不通過」與「無法驗證」的項目。
