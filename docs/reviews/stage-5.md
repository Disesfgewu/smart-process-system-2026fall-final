# 第 5 步（MCP 伺服器與八個工具）獨立審查報告

**總結：** 第 5 步的主要功能都實際做到了，日誌、報告、資料庫三方也對得上。但我找到 5 個不符合 SPEC 的地方，另外有 1 項我沒辦法驗證。

我沒有修改任何專案檔案，也沒有重跑會寫入資料庫的測試。我把日誌目錄（`LOG_DIR`）導到 `/tmp/s5review_logs`，所以 `logs/app.log` 沒被動到：審查前後 SHA-256 都是 `b6de9e26…90e1`，`sha256sum -c` 顯示 `OK`。`tool_call` 在審查前後都是 `max=107, count=93`，沒有新增任何列。

---

## 一、我親自執行的指令與輸出

| # | 指令 | 結果 |
|---|---|---|
| 1 | `wc -l errors.py services/{6 個檔} agent/{4 個檔}` | 162 / 89 / 201 / 162 / 145 / 169 / 234 / 5 / 107 / 255 / 277，全部小於 300 |
| 2 | `sha256sum docs/evidence/stage-5-app.log` | `b6de9e26bb039a15cd37d1d770a2255152ba90a38cae21eeb8c98810d37090e1`，與 `test-report.md:19`、`:417` 相同 |
| 3 | `sed -n '3796,3905p' …stage-5-app.log`，和報告第 457–566 行用 `diff` 比對 | 兩邊都是 110 行，`DIFF: IDENTICAL`，兩邊 SHA 都是 `5f63a04b…770f` |
| 4 | 用 `.env` 裡真正的金鑰值去全文搜尋證據日誌與報告 | 6 把金鑰出現次數都是 0；`sk-ant-`、`nvapi-`、`AIza` 等格式也都是 0 |
| 5 | `cmp logs/app.log docs/evidence/stage-5-app.log` | 兩個檔案完全相同 |
| 6 | 啟動 `LOG_DIR=/tmp/... .venv/bin/python -m app.agent.mcp_server`，從 stdin 送 `initialize`、`notifications/initialized`、`tools/list` | `initialize` 回傳 `{"name":"part-inspector","version":"0.1.0"}`，協定 2025-06-18；`tools/list` 回傳 8 個工具：`locate_parts, classify_parts, find_similar, get_expected_list, generate_report, query_tool_calls, propose_class, add_sample` |
| 7 | 在 `SET TRANSACTION READ ONLY` 交易中直接呼叫 services，最後 rollback | `W-9999` 回傳 `expected_list_not_found`，提示是「最接近的三個工單編號：W-0009, W-0019, W-0001，請使用者確認」；`W-0002` 正常回傳 `list_id=3`、3 項；`add_sample` 帶 class 999999 回傳 `class_not_found`；`propose_class` 帶 999999 回傳 `record_not_found`；遮罩測試輸出 `{'api_key':'[REDACTED]','code':'[REDACTED]','nested':{'password':'[REDACTED]'}}` |
| 8 | `pytest backend/tests/test_stage5_mcp.py -k architecture -v` | `1 passed, 4 deselected in 28.49s` |
| 9 | 用 `find backend/app -name "*.py"` 找出 300 行以上的檔案 | 沒有 |
| 10 | `docker exec part-inspector-db psql …`（只用 SELECT） | 結果見第四節 |

---

## 二、逐項檢查

### 1. 程式結構與共用服務層（SPEC 3.2、3.3）

| 項目 | 判定 | 依據 |
|---|---|---|
| 11 個檔案都少於 300 行 | **通過** | 見指令 1、8、9 |
| `agent/` 不直接寫資料庫 | **通過** | `agent/` 裡沒有 `db.add`、`db.commit`、`db.delete`，也沒有 `select(`。唯一和資料庫有關的引用是 `mcp_server.py:15` 的 `get_session_factory`。所有寫入都透過 `services`（`mcp_server.py:16-21`、`mcp_runner.py:24-38`） |
| `vision/` 不引用 `db`、`api`、`services` | **通過** | grep 結果為空。`vision/` 只引用 `app.errors`、`app.applog`、`app.config` |
| 寫入日誌都在 commit 之後 | **通過** | services 裡唯一一處 `db.commit()` 在 `inspection_classify.py:31`，也就是 `commit_and_log`：先 commit，再逐筆寫日誌。`tool_audit.py:118,139`、`approval.py:260,302,370`、`candidate.py:220`、`sample_ops.py:382`、`inspection.py:75,196` 都走這條路徑。初始化資料的 `db/session.py:127-129` 也是先 commit 再寫日誌 |

### 2. 八個工具與共通行為（SPEC 6.1、6.2）

| 項目 | 判定 | 依據 |
|---|---|---|
| 精確註冊八個工具，讀寫屬性正確 | **通過** | `mcp_server.py:62-264`。6 個讀取工具標 `REVERSIBLE`；`propose_class`（`:230`）和 `add_sample`（`:248`）標 `IRREVERSIBLE`。stdio 實測拿到 8 個（指令 6） |
| 每次呼叫自動寫入 `tool_call`（`attempt_no`、`duration_ms`、`error_reason`、`fix_hint`） | **通過** | 成功：`mcp_runner.py:161`；失敗：`:75-85`；停用或達上限：`:125,133`；寫入工具：`:212` 和 `approval.py:363-368`。資料庫中 call 83–107 這些欄位都有值 |
| 參數遮罩敏感欄位與金鑰 | **通過** | `tool_audit.py:50-65` 在寫入時呼叫（`:109`）。指令 7 實測遮罩有效 |
| 失敗時回傳繁體中文的原因與修正提示 | **通過** | `_format_err`（`mcp_runner.py:41-45`）帶 `error_reason` 與 `fix_hint`；文字定義在 `errors.py:39-150` |
| 停用的工具會從 `tools/list` 過濾掉，直接呼叫會回 `tool_disabled` | **通過** | `mcp_server.py:41-57`、`mcp_runner.py:124-130`。資料庫 call 99 的原因是「這項功能目前已被停用，無法執行」 |
| 連續失敗 3 次後回傳上限錯誤 | **通過** | `mcp_runner.py:132-138`。資料庫 call 100–102 的 attempt 是 1、2、3，call 103 的 attempt 4 回傳 `max_retries_exceeded` |
| `attempt_no` 代表「同一步驟」的第幾次 | **不通過** | 見缺陷 D1 |
| 寫入工具先建立 `approval(pending)` 和 `tool_call(held)`，核准前不寫入，拒絕或逾時不寫入，逾時為 600 秒 | **通過** | `mcp_runner.py:203-223`：先驗證，再寫 held，再寫 pending，然後等待。`approval.py:218`、`tool_audit.py:29` 都是 600.0；伺服器 `toolTimeout=660`（`mcp_server.py:30`）大於 600。拒絕或逾時走 `:248-255`，不會呼叫 `execute_fn`。資料庫 call 104 和 105 為 `denied`，approval 14 和 15 為 `rejected`，沒有留下新類別 |
| 核准決定的例外路徑 | **不通過** | 見缺陷 D5 |

### 3. 九種失敗情況（SPEC 6.3）

我讀過 `test_stage5_mcp.py:112-200` 和 `verify_stage5_mcp.py:72-122`，並逐一對照資料庫裡的實際紀錄：

| # | 情況 | 判定 | 證據（資料庫 `tool_call`，或我自己的實測） |
|---|---|---|---|
| 1 | 照片長邊超過 2000 像素，改用 `allow_downscale=True` 重試 | **通過** | call 89 回「照片太大，無法處理」與「把照片縮小到長邊 2000 像素以內再試一次」；call 90 第 2 次 `allow_downscale=true` 成功，日誌顯示縮成 `size=(2000, 1500)` |
| 2 | 找不到零件 | **通過** | call 91 |
| 3 | 範例框太小 | **通過** | call 92 |
| 4 | 還沒有任何類別 | **通過** | 日誌第 3856–3857 行有 call 98；它在回滾交易內執行，所以資料庫沒有這筆，和報告說明一致。檢查邏輯在 `vision/classify.py:11` |
| 5 | 工單不存在，回傳最接近的三個編號 | **通過** | call 93 列出 W-0009、W-0019、W-0001；我用指令 7 重做，結果相同 |
| 6 | 期間內沒有紀錄 | **通過** | call 94 |
| 7 | `propose_class` 與既有類別太像 | **通過** | call 95 回「這個零件和類別 30 很像」與「建議改為併入類別 30」，而且沒有建立 approval |
| 8 | `add_sample` 的類別不存在 | **通過** | call 96；我用指令 7 重做，結果相同 |
| 9 | 編號不存在 | **通過** | call 97；我用指令 7 重做 `propose_class` 帶 999999，結果相同 |

### 4. 日誌、資料庫、報告三方一致與 SHA-256（SPEC 10.4）

| 項目 | 判定 | 依據 |
|---|---|---|
| 證據日誌的 SHA-256 | **通過** | 見指令 2 |
| 日誌片段逐字一致、沒有外洩金鑰 | **通過** | 見指令 3、4。`stage5-mcp-verify` 在整份檔案中正好 110 行，全部在第 3796–3905 行，沒有遺漏 |
| 24 類與 576 樣本完整 | **通過** | `part_class`：active 24；`sample_image`：576（全部 `source='dataset'`）；class 53 與 sample 1158、1159 都已不存在；`candidate`：0；`inspection`：1 |
| call_id 83–107 一致 | **通過** | 資料庫有 83–97 和 99–107，共 24 列。每列的工具、attempt、狀態、原因都和日誌與報告 5.1 對得上。98 只出現在日誌裡，報告有說明原因 |
| approval_id 14–17 一致 | **通過，但有一處未說明** | 14、15 為 rejected，16、17 為 approved，和報告一致。不過資料庫中 approval 14–16 的 `candidate_id` 是 NULL，日誌記的是 8。這是清理腳本（`verify_stage5_mcp.py:177-179`）造成的，但報告沒有寫出這個差異 |
| 報告的統計數字 | **通過** | 資料庫查到 `tool_call` 為 ok 39、error 51、denied 3；`approval` 為 approved 3、rejected 3，和報告完全相同 |
| OQ-017 與 REC-014 有如實記錄 | **通過，但行數有小誤差** | OQ-017 寫的三項差異都能在程式中找到對應：`mcp_server.py:41-57`、`tool_schemas.py`、`:272-277`。REC-014 說的 flush 與 `asyncio.Event` 改法也有實作：`sample_ops.py:81`、`approval.py:313-342`。但 REC-014 寫的行數比實際少，例如寫 `mcp_server.py` 273 行，實際是 277 行 |

---

## 三、缺陷（不通過）

**D1：失敗次數是依工具名稱累計，不是依步驟累計。** SPEC 4.4 和 6.2 第 5 點都要求「同一步驟」最多 3 次。

- 程式：`mcp_runner.py:73`、`:118-119`，計數器以 `tool_name` 為鍵，而且只有成功時才歸零。
- 證據：資料庫 call 92（範例框，換了一張圖）的 `attempt_no=2`，但它和 call 91（空白圖）是不同的步驟。
- 後果：同一個工具連續 3 個不同步驟都失敗後，第 4 個不同的呼叫會被誤判為達到上限而擋下。

**D2：工具失敗的日誌沒有寫修正提示。** SPEC 3.3 要求記錄「白話的失敗原因與修正提示」。

- 程式：`mcp_runner.py:89-95` 只記錄 `code` 和 `reason`；停用和達上限的日誌（`:129`、`:137`）連原因都沒記。
- 證據：在 110 行片段中搜尋 `hint`，次數是 0。

**D3：stdio 子程序完全不寫日誌，也沒有收到 request_id。** SPEC 3.3 規則 5 要求跨行程時把 request_id 傳過去。

- 我自己做的 stdio 握手，在 `/tmp/s5review_logs/app.log` 裡一行都沒有留下。
- 證據日誌在第 3795 行（01:09:01）和第 3796 行（01:10:13）之間，有大約 35 秒的子程序握手時間完全沒有紀錄。

**D4：測試清理會刪除稽核紀錄，而且刪除沒有寫進日誌。** 這違反 SPEC 3.3 的「刪除要記錄」，也和 6.2 第 1 點「每次執行都寫入 `tool_call`」的稽核目的相衝突。

- 程式：`tests/stage5_helpers.py:98-106` 會直接 `db.delete` 掉 `approval` 和 `tool_call`。
- 證據：資料庫缺少 call_id `16-19, 40, 47-50, 71, 78-80`（98 除外），approval 1–11 也不見了；整份證據日誌裡「db delete」出現 0 次。
- 也就是說，重跑 `pytest test_stage5_mcp.py` 會再刪掉稽核列。這也是我沒有重跑它的原因之一。

**D5：沒有等待者時核准，紀錄會顯示成功但其實沒寫入。**

- 程式：`approval.py:294-302`。當沒有等待者時（例如伺服器重啟後才按核准），這段會直接把 approval 改成 `approved`、`tool_call` 改成 `ok`，但實際的寫入動作完全沒有執行。結果是稽核紀錄寫「成功」，資料卻沒有寫入。
- 次要問題：`mcp_runner.py:231-236` 在使用者已經核准、但執行失敗時，會把 approval 記成 `rejected`，語意不正確。

---

## 四、無法驗證

- **「全套 pytest 25 passed」**：完整的 `test_stage5_mcp.py` 會寫入資料庫並刪除稽核列（見 D4），違反這次審查「不得永久更動資料庫」的規則，所以我只重跑了不碰資料庫的架構測試（1 passed）。

---

## 審查總結

**通過（26 項）**
- 結構：檔案行數、`agent` 不直接寫資料庫、`vision` 隔離、commit 之後才寫日誌
- 工具：八個工具精確註冊、stdio `initialize` 與 `tools/list`、自動寫入 `tool_call`、參數遮罩、繁體中文原因與提示、停用工具過濾與 `tool_disabled`、3 次上限錯誤、寫入工具的 pending/held 等待與拒絕／逾時（600 秒）不寫入
- 9 種失敗情況全部通過，含最接近的三個工單編號、超過 2000 像素縮小重試、過於相似警告
- 證據：SHA-256 相符、110 行日誌逐字一致、沒有金鑰外洩、24 類與 576 樣本完整、call_id 83–107 相符（98 有說明）、approval 14–17 相符、報告統計數字相符、OQ-017 與 REC-014 屬實

**不通過（5 項）**
- D1 失敗次數依工具名稱而非步驟累計
- D2 失敗日誌缺修正提示
- D3 stdio 子程序沒有日誌、沒有傳 request_id
- D4 測試清理刪除稽核列且未寫日誌
- D5 沒有等待者時核准，紀錄寫 ok 卻沒寫入

**附帶的小問題（不影響判定）**
- 報告沒有說明 approval 14–16 的 `candidate_id` 被清成 NULL
- REC-014 記錄的行數和實際有幾行差距

**無法驗證（1 項）**
- 全套 pytest 25 passed
