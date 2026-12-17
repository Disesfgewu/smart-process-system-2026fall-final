你是獨立的審查者（Claude Code / Opus）。請依專案根目錄的規格文件《實驗用 Prompt SPEC：零件檢驗助理第一版.md》審查**第 5 步（MCP 伺服器與八個工具）**的成果。

規則：
1. 只相信你自己看到或執行出來的結果，不要修改任何檔案。
2. **請把完整逐項檢查報告（包含檔案與行號、你親自執行的指令與輸出）直接印在你的最終回覆文字中（stdout）**，不要只寫在外部計畫檔。
3. 每一項給出「通過」、「不通過」或「無法驗證」並附依據。
4. 至少親自執行 3 條本步驟相關的檢查或唯讀測試（注意：請勿永久更動資料庫 24 類／576 樣本或改寫 `logs/app.log`／`docs/evidence/`）；計算 `docs/evidence/stage-5-app.log` 的 SHA-256，並用 `docs/test-report.md` 寫的 `sed` 指令取出第 3796–3905 行逐字比對。

本步驟檢查項目（對照 SPEC 3.2、3.3、5.6、6.1、6.2、6.3、10.4、12.5）：
1. **程式結構與共用服務層規範（SPEC 3.2、3.3）**：
   - 檢查 `backend/app/errors.py`、`backend/app/services/{expected_list,tool_audit,sample_ops,candidate,approval,inspection}.py` 與 `backend/app/agent/{__init__,tool_schemas,mcp_runner,mcp_server}.py` 行數是否全數 `< 300` 行。
   - 確認 `agent/` 不直接執行資料庫業務邏輯或寫庫（全數透過 `services/`）；確認 `vision/` 仍不引用 `db`/`api`/`services`。
   - 確認所有寫入表動作的 `log_db_write` 均於 `db.commit()` 之後（透過 `commit_and_log`）。
2. **八個工具規格與共通行為（SPEC 6.1、6.2）**：
   - 檢查 `mcp_server.py` 是否精確註冊 SPEC 6.1 八個工具：`locate_parts`, `classify_parts`, `find_similar`, `get_expected_list`, `generate_report`, `query_tool_calls`（唯讀）以及 `propose_class`, `add_sample`（寫入），並親自啟動測試 `python -m app.agent.mcp_server` 的 stdio `initialize` + `tools/list`（或執行唯讀測試）。
   - 檢查 `mcp_runner.py` 與 `tool_audit.py`：確認每次工具呼叫自動寫入 `tool_call`（`attempt_no`、`duration_ms`、`error_reason`、`fix_hint`）、參數經敏感欄位／密鑰遮罩、失敗回傳繁體中文白話原因與修正提示。
   - 確認停用工具於 `tools/list` 被過濾且直接呼叫回傳 `tool_disabled`；同一步驟連續失敗達 3 次後回傳上限錯誤。
   - 確認寫入工具（`propose_class`、`add_sample`）於等待前先建立 `approval(pending)` + `tool_call(held)`，核准前不改動 `part_class` / `sample_image`，拒絕或超過 10 分鐘（600 秒）逾時視為拒絕且不寫入資料。
3. **九種失敗情況與邊界處理（SPEC 6.3）**：
   - 讀 `test_stage5_mcp.py` 與 `verify_stage5_mcp.py` 並親自執行至少部分唯讀／回滾測試或 `pytest backend/tests/test_stage5_mcp.py -k "not ..." -v`（避免或確保測試後資料復原），逐一核對 SPEC 6.3 全部 9 種失敗原因與修正提示（包含 `get_expected_list` 回傳最接近的三個工單編號、`locate_parts` >2000px 以 `allow_downscale=True` 重試、`propose_class` 過於相似警告）。
4. **實機日誌、資料庫與報告三方一致及 SHA-256（SPEC 10.4）**：
   - 計算 `sha256sum docs/evidence/stage-5-app.log` 與 `docs/test-report.md` 比對。
   - 執行 `sed -n '3796,3905p' docs/evidence/stage-5-app.log` 與 `docs/test-report.md` 5.2 節日誌片段逐字比對（確認未改字、無秘密外洩）。
   - 以 `docker exec part-inspector-db psql -U part_inspector -d part_inspector` 查詢 `part_class`、`sample_image`、`candidate`、`tool_call`、`approval`，確認 24 類與 576 樣本完整未損，且 `call_id` 83–107 與 `approval_id` 14–17 與日誌／報告一致；檢查 `docs/open-questions.md`（`OQ-017`）與 `docs/record.md`（`REC-014`）如實記錄。

最後請列出「審查總結」，清楚列出所有「通過」、「不通過」與「無法驗證」的項目。
