# 第 5 步複審（r2）報告

**結論：** D1、D2、D3、D5 都通過。D4 只修好一半，判為不通過：`tool_call`／`approval` 稽核列已確實不再刪除，但測試流程中切換 `tool_setting.enabled` 的資料庫修改仍沒有寫進日誌。附帶小問題都已處理；「全套 pytest 25 passed」這一項我仍無法驗證。

## 審查方式與「沒有改動任何東西」的證明

- 我只讀檔案；資料庫查詢全部在 `BEGIN; SET TRANSACTION READ ONLY; … ROLLBACK;` 裡執行。
- 子程序與 pytest 都設了 `LOG_DIR=/tmp/s5r2_logs`。另外有 4 個暫存檔寫在 `/tmp`，不在專案內：`/tmp/s5r2_a.txt`、`/tmp/s5r2_b.txt`、`/tmp/s5r2_stdout.txt`、`/tmp/s5r2_stderr.txt`。
- `sha256sum logs/app.log` 在審查前、stdio 實測後、pytest 後都是 `7e348795…7c60b14`，沒有變動。
- `tool_call` 在審查前後都是 `max=190, count=174`，沒有新增任何列。

## 我親自執行的指令與輸出

| # | 指令 | 輸出 |
|---|---|---|
| 1 | `sha256sum docs/evidence/stage-5-r2-app.log` | `7e348795c113add0eefbff292f0fc911de0b5b451ba1a86e355dcaaac7c60b14`，與 `test-report.md:20`、`:572` 相同 |
| 2 | `sed -n '4533,4682p'` 證據日誌，對比報告第 587–736 行，用 `diff` 比較 | 兩邊都是 150 行，`DIFF_IDENTICAL`，兩邊 SHA 都是 `f3572a62…f740d` |
| 3 | `head -3905 stage-5-r2-app.log \| cmp - stage-5-app.log` | `PREFIX_IDENTICAL`：前 3,905 行和第一輪日誌完全相同 |
| 4 | `LOG_DIR=/tmp/s5r2_logs APP_REQUEST_ID=opus-s5r2-stdio backend/.venv/bin/python -m app.agent.mcp_server`，從 stdin 送 `initialize`、`notifications/initialized`、`tools/list` | `exit=0`；stdout 只有 2 行，兩行都能解析成合法 JSON-RPC。`id=1` 回 `serverInfo={'name':'part-inspector','version':'0.1.0'}`、協定 `2025-06-18`；`id=2` 回 8 個工具。`/tmp/s5r2_logs/app.log` 第 1–4 行是 `opus-s5r2-stdio` 的 `[mcp.stdio.start]`、`[mcp.initialize]`、`[mcp.tools_list] count=8`、`[mcp.stdio.stop]` |
| 5 | `LOG_DIR=/tmp/s5r2_logs pytest backend/tests/test_stage5_mcp.py -k architecture -v` | `1 passed, 4 deselected in 28.87s` |
| 6 | `LOG_DIR=/tmp/s5r2_logs pytest backend/tests/test_stage2_unit.py -v`（這個檔案沒有引用資料庫） | `5 passed in 16.16s` |
| 7 | `docker exec part-inspector-db psql …`，全部在唯讀交易內 | 結果見下面各項 |
| 8 | `grep -c "db delete tool_call\|db delete approval"` 證據日誌 | `0` |
| 9 | `grep -n "tool_setting"` 證據日誌 | 只有第 1–8 行的初始 `db insert`，沒有任何 `db update tool_setting` |

---

## 逐項檢查

### D1：失敗次數依同一步驟累計 — **通過**

**程式**
- `tool_audit.py:68-89` 的 `build_step_key()` 用「工具名稱＋主要目標參數」組出步驟鍵。例如 `locate_parts` 用 `image_id`、`find_mode`、`class_id`；`get_expected_list` 用小寫的 `code`。
- `mcp_runner.py` 的使用處：
  - `:168`、`:214` 產生步驟鍵。
  - `:121-122` 用 `consecutive_failures[step_key]` 算出 `attempt_no`。
  - `:141` 在同一步驟已失敗 3 次時擋下。
  - `:75` 失敗時記下次數；`:176`、`:260` 成功時歸零。

**日誌第 4588–4592 行**
- call 174 的 `step='locate_parts|36|all|None'`，`attempt=1`。
- call 175 的 `step='locate_parts|1|example|None'`，`attempt=1`。

**資料庫**

| call_id | 內容 | attempt_no | status |
|---|---|---|---|
| 172 | 同一張大圖 `image_id=35`，第一次 | 1 | error |
| 173 | 同一張圖，`allow_downscale=true` 重試 | 2 | ok |
| 174 | 空白圖 | 1 | error |
| 175 | 範例框太小 | 1 | error |
| 183、184、185 | `W-NONE` 連續失敗 | 1、2、3 | error |
| 186 | 第 4 次，回「同一步驟已連續重試達上限（3 次）」 | 4 | error |

- 補充：call 187、188、189 雖然是同一步驟 `propose_class|16`，但 `attempt_no` 都是 1。這是因為 `verify_stage5_mcp.py:155,160` 每次都建立新的 `ToolExecutionContext`，不是缺陷。

### D2：所有失敗日誌都同時有原因與修正提示 — **通過**

**程式**
- `_handle_failure` 的一般失敗寫在 `mcp_runner.py:94`，例外分支寫在 `:89`，都帶 `reason` 和 `hint`。
- `_precheck_tool` 的工具停用寫在 `:135`，達到上限寫在 `:149`。
- `execute_write_tool` 的各條路徑：
  - 核准後業務錯誤：`:250`
  - 核准後內部錯誤：`:255`，用 `log_error` 帶 `hint`
  - 拒絕或逾時：`:272`

**日誌**
- 第 4578、4590–4604（偶數行）、4617、4619–4625（奇數行）、4637、4644 行都同時有 `reason=` 和 `hint=`。
- 我用 `awk` 找第 4533–4682 行中「是 WARNING 或 ERROR、但沒有 `hint=`」的行，結果是 0 筆。

### D3：stdio 子程序會寫日誌，並接收 `request_id` — **通過**

**程式**
- `mcp_server.py:43-63`：`_call` 會記錄 `mcp.initialize` 和 `mcp.tools_list`。
- `:278-291`：`__main__` 先把 `sys.stdout` 改成 `sys.stderr`，再讀 `APP_REQUEST_ID` 並設定 `request_id_var`，接著執行 `setup_logging()`，前後記錄 `mcp.stdio.start` 和 `mcp.stdio.stop`（stop 寫在 `finally` 裡）。

**實測（指令 4）**：四種日誌都帶 `opus-s5r2-stdio` 出現；stdout 只有合法的 JSON-RPC。

**證據日誌**
- 第 4533–4536 行：`stage5-mcp-verify` 的 start、initialize、tools_list（count=8）、stop。
- 第 4114–4117、4438–4441 行：pytest 的 `pytest-s5-stdio` 也有同樣四行。

**小問題（不影響判定）**：stderr 會出現 `RuntimeWarning: 'app.agent.mcp_server' found in sys.modules…`。原因是 `app/agent/__init__.py` 先引用了這個模組，所以 `-m` 執行時模組會被載入兩次。目前沒有造成錯誤。

### D4：測試清理不刪稽核列，且所有刪除與修改都寫進日誌 — **不通過**（只修好一半）

**已修好：不再刪除稽核列**
- `stage5_helpers.py` 裡的 `db.delete` 只針對 `UploadedImage:87`、`Inspection:108`、`Candidate:121`、`SampleImage:196,221`、`ClassPrototypeVits14:202`、`PartClass:208`。沒有任何一處刪除 `ToolCall` 或 `Approval`。
- 對 `Approval` 只把 `candidate_id` 設成 `None`（`:115-117`），並且記錄進日誌。
- 每個清理函式都經過 `commit_and_log`（`:88`、`:124`、`:176`、`:211`、`:225`）。
- 在 `tests/` 和 `scripts/` 裡 grep，沒有刪除稽核列的程式碼。
- 證據日誌中 `db delete tool_call|approval` 出現 0 次。

**資料庫中稽核列都還在**
- call_id 166–190 中，除了 181 以外共 24 列全部存在。
- 1–190 中缺的編號是 `16-19, 40, 47-50, 71, 78-80, 98, 152, 181`：
  - `16-19, 40, 47-50, 71, 78-80` 是第一輪就已經被刪掉的。
  - `98`、`152`、`181` 是在回滾交易內執行的呼叫：152 在第 4414 行，181 在第 4603 行。
- approval 12–33 全部存在，缺的 1–11 都是第一輪留下的。

**日誌第 4605–4614、4669–4681 行**：裡面的 `db delete` 與 `db update approval 30/31/32` 都對得上。

**仍然不符合的地方**（SPEC 第 239 行要求「每一次新增、修改、刪除」都要記錄）
- `test_stage5_mcp.py:216-217`、`:260-261` 和 `verify_stage5_mcp.py:129-131`、`:139-141` 直接改 `ToolSetting.enabled` 後呼叫 `db.commit()`，沒有經過 `commit_and_log`。
- 證據：第 4614 行到第 4615 行之間，`tools_list` 的工具數從 8 變成 7，表示這次修改確實發生了，但整份日誌裡沒有任何 `db update tool_setting`。
- 報告 5.3（`test-report.md:573`）和 REC-015 都寫「記錄所有 `db update`/`db delete`」，和事實不符。
- 次要：連鎖刪除（`candidate_image`、`detection_embedding_vits14`、`sample_embedding_vits14`）沒有逐筆記錄。例如第 4631 行有 `insert candidate_image 16:72`，但沒有對應的刪除紀錄。

### D5：沒有等待者時核准會真正寫入，以及核准後失敗的狀態 — **通過**

**程式**
- `approval.py:107-157`：沒有等待者時核准，會依 `action` 實際呼叫：
  - `approve_candidate_service`（`:117`），`candidate_id` 為 NULL 時改用 `tool_call.arguments` 裡的值。
  - `add_detection_sample_service`（`:122`）。
  - 這兩個服務內部都會經過 `commit_and_log`（`candidate.py:131`、`sample_ops.py`）。
- 執行成功後才標記為 `approved/ok`（`:123-130`）。
- 執行失敗時先 rollback，再標記為 `approved/error`（`:131-157`）。
- `finalize_approval_service` 已把 `approval_status` 和 `call_status` 拆成兩個參數（`:200-226`）。
- `mcp_runner.py:249`、`:254`：有等待者、核准後執行失敗時，也保留 `approval='approved'`、`tool_call='error'`。

**日誌與資料庫證據**
- 證據日誌第 4186 行（approval 23）和第 4510 行（approval 29）都有 `has_waiter=False`。
- 第 4497–4509 行可以看到 `insert part_class 57`、`sample_image 1165`、`service.candidate.approve`，然後才是 `update approval/tool_call`。
- 資料庫中 approval 23 和 29 都是 `approved`，對應的 call 131 和 165 都是 `ok`。

**為什麼沒有在交易內實際重做**：這兩個服務會在 `data/` 寫入裁切圖片檔，資料庫回滾也無法撤銷檔案，會違反「不改專案檔案」的規則。所以我只用程式碼加日誌來驗證。

**測試覆蓋不足（不影響判定）**
- 資料庫中 `approved` 且 `tool_call≠ok` 的列數是 0，表示「核准後執行失敗」這條路徑沒有任何測試或實測跑過。
- 沒有等待者時的 `add_sample` 也沒有被測到。
- 核准後失敗時沒有更新 `consecutive_failures`，也沒有發出 `on_step_finished`，屬於小問題。

### 附帶問題與既有規範

| 項目 | 判定 | 依據 |
|---|---|---|
| REC-014 的行數 | **通過** | 寫的 162／145／225／226／273／291 和 `wc -l` 的結果完全一致 |
| `record.md` 全檔少於 300 行、有 REC-015 | **通過** | 102 行；REC-015 在第 94–102 行 |
| 說明 approval 30–32 的 `candidate_id=NULL` | **通過** | 報告第 577 行有寫原因，日誌第 4677–4679 行和資料庫查詢結果都對得上 |
| SHA 值與 150 行逐字一致 | **通過** | 見指令 1、2、3 |
| 資料庫基準 | **通過** | active 類別 24、`sample_image` 576、`candidate` 0、`inspection` 1 |
| `tool_call`／`approval` 統計 | **通過** | `tool_call` 為 ok 76、error 87、denied 11；`approval` 為 approved 11、rejected 11，和報告第 576 行相同。8 個工具目前都是啟用狀態 |
| 所有程式檔少於 300 行 | **通過** | 最大是 `mcp_server.py`，291 行；架構測試也通過 |
| 回滾交易的日誌是否誤導 | 小問題 | `make_rollback_session_factory` 把 commit 改成只 flush，所以日誌第 4603 行寫 `db insert tool_call pk=181 status='ok'`，但這筆其實沒有存進資料庫。報告有說明 181；152 不在本次範圍內，但同樣是這個原因 |

---

## 複審總結

**通過（9 項）**
- D1：失敗次數依同一步驟累計
- D2：所有失敗日誌都有 `reason=` 和 `hint=`
- D3：stdio 子程序會寫日誌、會接收 `request_id`，而且 stdout 只有 JSON-RPC（我親自實測）
- D5：沒有等待者時核准會真正寫入；核准後失敗時為 `approved` 加 `error`
- REC-014 行數正確；`record.md` 102 行且有 REC-015
- 報告說明了 approval 30–32 的 `candidate_id` 為什麼是 NULL
- SHA-256 相符，150 行逐字一致，前 3,905 行也相同
- 資料庫基準（24／576／0／1）與 `tool_call`／`approval` 統計和報告一致
- 我執行的 3 項驗證：stdio 實測、架構測試 1 passed、`test_stage2_unit` 5 passed

**不通過（1 項）**
- **D4（剩下的問題）**：稽核列已確實不再刪除，但測試與實測腳本切換 `tool_setting.enabled` 時直接 `db.commit()`，沒有寫日誌，證據日誌裡完全找不到這兩次修改。報告和 REC-015 寫「記錄所有 `db update`」也和事實不符。建議改用 service 或 `commit_and_log` 記錄 `("tool_setting", "find_similar", "update")`，並補充說明連鎖刪除是否要逐筆記錄。

**無法驗證（1 項）**
- **全套 pytest 25 passed**：完整的 `test_stage5_mcp.py` 會寫入資料庫，還會在 `data/` 產生並刪除檔案，違反這次審查的唯讀規則，所以我只跑了不碰資料庫的子集。

**小問題（不影響判定）**
- `-m app.agent.mcp_server` 執行時模組會被載入兩次（RuntimeWarning）。
- 「核准後執行失敗」和「沒有等待者時的 `add_sample`」都沒有測試覆蓋。
- 回滾交易內的呼叫，日誌仍顯示 `db insert … status='ok'`。
