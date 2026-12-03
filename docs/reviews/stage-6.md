# 第 6 步獨立審查報告：本機模型助理、問助理畫面、即時步驟、核准流程

**審查者**：Claude Code（Opus 5.5）。我只採信自己讀到或跑出來的結果；資料庫只用 `BEGIN READ ONLY … ROLLBACK` 查詢。

**結論先講**：程式結構、API 端點、刪除規則、提示詞、前端靜態規範、SHA-256 與片段比對都通過。但日誌面有實質缺口：使用者提問、助理回答、語言模型請求與即時事件都沒有寫進日誌，日誌片段也漏掉了報告自己列出的 3 個 request_id。另外報告沒有截圖，`REC-016` 也有寫錯的地方。

**有一件事要先說明**：我執行 `npx tsc -b --noEmit` 時，`tsc -b` 更新了 `frontend/tsconfig.tsbuildinfo` 的時間戳（09:21:04）。這是編譯快取，不在版本控制中，但它確實是一次我沒打算做的檔案異動。除此之外我沒改任何專案檔案：Vite 輸出放在 `/tmp/rev6_dist`，比對用的暫存檔放在 `/tmp/rev6_*.txt`，`logs/app.log` 前後雜湊相同（下方有證據）。

---

## 我親自執行的指令與輸出

**(A) SHA-256 與逐字比對**
```
$ sha256sum docs/evidence/stage-6-app.log
08a079ec5a25cc614febb6df2569049b8e530d960132bcb2170456b17a3ade1d  docs/evidence/stage-6-app.log
$ wc -l docs/evidence/stage-6-app.log      → 6355
$ sed -n '6240,6355p' docs/evidence/stage-6-app.log > /tmp/rev6_log.txt
$ awk（取出 test-report.md 第 6 步的 ```text 區塊）> /tmp/rev6_report.txt
$ diff /tmp/rev6_log.txt /tmp/rev6_report.txt && echo "DIFF: IDENTICAL"
  116 /tmp/rev6_log.txt / 116 /tmp/rev6_report.txt
DIFF: IDENTICAL
a0c684b6…a00a7 兩檔雜湊相同
```
報告 `docs/test-report.md:937` 寫的 SHA-256 是 `08a079ec…a3ade1d`，**完全一致**。

**(B) pytest 唯讀檢查，前後各量一次 app.log 雜湊**
```
$ PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=backend backend/.venv/bin/python -m pytest -p no:cacheprovider \
    backend/tests/test_stage6_chat.py backend/tests/test_stage5_mcp.py -k "architecture or line_limits" -v
collected 8 items / 6 deselected / 2 selected
test_stage6_chat.py::test_stage6_line_limits_and_frontend_rules PASSED
test_stage5_mcp.py::test_architecture_line_limits_and_layer_isolation PASSED
2 passed, 6 deselected, 1 warning in 31.42s
BEFORE/AFTER logs/app.log: 08a079ec…a3ade1d, 6355 行（不變）；git 未追蹤檔數 167 → 167
```

**(C) 前端建置**
```
$ npx tsc -b --noEmit         → 無輸出（exit 0）
$ npx vite build --outDir /tmp/rev6_dist --emptyOutDir
✓ 57 modules transformed … ✓ built in 745ms
```

**(D) 前端靜態規範**
- `grep -rn "style=" frontend/src`：0 筆。
- `#hex`（tsx/ts 排除 i18n、css 排除 tokens.css）：0 筆。
- i18n 以外的中文：只有 `api/{tools,candidates,models}.ts` 第 1 行的程式註解，不會顯示在畫面上。

**(E) 行數與寫庫檢查**
- `wc -l`：所有指定檔案最大的是 `agent/mcp_server.py` 294 行，其餘都低於 300（`useChatSession.ts` 275、`services/chat.py` 290）。
- `grep -nE "db\.(add|delete|commit)\(|\.commit\(\)" backend/app/agent`：沒有符合（exit=1）。

**(F) PostgreSQL 唯讀查詢（`BEGIN READ ONLY; … ROLLBACK;`）**
```
part_class: active=24 | sample_image: 576 筆，涵蓋 24 類 | candidate=0 | conversation=0 | message=0
tool_call 323 | NULL | locate_parts   | 1 | ok     |                              | 10227
tool_call 324 | NULL | classify_parts | 1 | ok     |                              | 37
tool_call 325 | NULL | propose_class  | 1 | denied | 使用者拒絕了這項修改資料的動作 | 31
approval 59 | call_id=325 | candidate_id=NULL | create_class | rejected | 2026-12-03 01:16:54+00
model: 1 dinov2_vits14(t) 2 dinov2_vitb14(f) 3 qwen2.5:7b 4 deepseek-r1:1.5b 5 qwen3:4b 6 qwen2.5:3b(t) 7 qwen2.5:1.5b
inspection 101/102/103：0 列；uploaded_image 69/70：0 列；inspection 總數=1
```

**(G) 日誌內容抽查**
- `grep -c` step_started / step_finished / approval_required / approval_resolved / run_failed：**全部 0 筆**。
- `content=`：0 筆。`llm`：0 筆。
- 第 6229–6239 行是 `01887a37`、`a886cec4`、`feb355fd` 與 `a7a62d3d` 的進入紀錄，**落在擷取範圍 6240 之前**。

---

## 逐項檢查

### 1. 程式結構與共用服務層（SPEC 3.2、3.3）
| # | 項目 | 判定 | 依據 |
|---|---|---|---|
| 1.1 | 指定檔案全數少於 300 行 | **通過** | 見 (E)；pytest 兩項也通過 |
| 1.2 | `agent/` 不直接 `db.add` / `db.delete` / `commit` | **通過** | 見 (E)。`agent/mcp_runner.py:72,248,253` 只有 `rollback()`；`prompt.py`、`client.py:132` 只讀取 |
| 1.3 | 寫庫都透過 `commit_and_log` | **通過（附註）** | 第 6 步相關的 `services/chat.py:67,89,133,171`、`chat_inspections.py:38`、`chat_models.py:32,63`、`approval.py:59,226`、`candidate.py:143`、`tool_audit.py:170,191` 都經過 `inspection_classify.py:29`。附註：第 1 步的 `db/session.py:127` 是自己 `commit` 後逐筆記日誌，效果相同但沒有走共用函式 |
| 1.4 | `backend/skills/skills.json` 為 `{}` | **通過** | 讀檔內容為 `{}`（3 bytes） |
| 1.5 | SPEC 3.2-2：後端白話文字只能來自 `errors.py` | **不通過（輕微）** | `agent/client.py:180,233` 的 `run_failed` 原因、`services/chat.py` 的 `AppError("empty_message","請先輸入想詢問的問題",…)` 都是直接寫在程式裡，沒有集中到 `errors.py` |

### 2. 後端 API、SSE 事件與核准流程（SPEC 6.2、6.5、7.2、4.8、3.3）
| # | 項目 | 判定 | 依據 |
|---|---|---|---|
| 2.1 | SPEC 7.2 的 10 個端點 | **通過** | `api/chat.py:37` images、`:46` 建立對話、`:51` 取得、`:56` 刪除、`:61` 送訊息、`:89` 事件、`:122` approve、`:130` reject；`api/inspections.py:75` 檢驗詳情、`:83` find-same。我沒有重新實機呼叫，日誌第 6240–6355 行有每個端點的進入與離開 |
| 2.2 | 6 種 SSE 事件都有送出與接收 | **通過** | 送出：`client.py:126,137,142,143,190,215,232`、`mcp_runner.py:98,171,187,219,237,261,262,270,271`；接收：`frontend/src/api/chat.ts:168-173`、`hooks/useChatSession.ts:90-143` |
| 2.3 | `step_finished` 要含「白話說明」 | **不通過（輕微）** | 成功時的內容只有 `{call_id, tool_name, display_name, status, duration_ms}`（`mcp_runner.py:187,262`），沒有白話說明；前端只能顯示固定的「已完成」 |
| 2.4 | SPEC 3.3：每個即時事件的種類都要記日誌 | **不通過** | `events.py:48-63` 的 `publish` 沒有寫日誌；證據日誌中 6 種事件名稱都是 0 筆（見 G） |
| 2.5 | SPEC 3.3：完整記錄使用者提問與助理回答、每次語言模型請求與回應、用量 | **不通過** | `agent.run.start/finish` 只記編號（日誌第 6250、6273 行），`content=` 0 筆，`llm` 0 筆。用量欄位被遮成 `'[REDACTED]'`，原因是 `applog.py:24` 把 `"token"` 當成敏感字，連 `input_tokens` 也遮掉了 |
| 2.6 | 刪除對話保留 `inspection` 與 `tool_call`（`message_id` 設為空），並透過 `commit_and_log` 記日誌 | **通過** | `services/chat.py:95-139`；外鍵 `ondelete="SET NULL"` 在 `models/agent.py:68`、`models/inspection.py:42`；日誌第 6327–6345 行有 `update inspection 101`、`update tool_call 323/324/325`；資料庫查得 323–325 的 `message_id` 都是 NULL |
| 2.6b | inspection 101 目前仍保留在資料庫 | **無法驗證** | 實機腳本的清理步驟在日誌第 6353 行把 101 刪掉了，現在查是 0 列。腳本 `verify_stage6_live.py:183-184` 在清理前有斷言 `kept_insp.message_id is None`，日誌也有佐證，但報告 6.1 寫「完整保留於資料庫」容易讓人誤會 |
| 2.7 | `prompt.py` 包含 SPEC 6.5 全部 6 條回答規則 | **通過** | `agent/prompt.py:16-20`：繁體中文白話先講結論、只用「類別 N」、以工具結果為準、不確定就照實說、缺照片先追問、不出現英文工具名稱，6 條都有 |
| 2.8 | 核准路徑（approve）的實機證據 | **無法驗證** | 實機只跑了拒絕路徑（approval 59）。核准路徑只有 `test_stage6_sse_bus_and_http_approval_unblocks_write_tool`，這項會寫資料庫，所以我沒有重跑 |

### 3. 前端「問助理」畫面（SPEC 8.2、8.4）
| # | 項目 | 判定 | 依據 |
|---|---|---|---|
| 3.1 | 標題列：結果標籤、待核准標籤、顯示／收合步驟切換、刪除這段對話 | **通過** | `ChatPage.tsx:53-83`（切換鍵有 `aria-pressed`） |
| 3.2 | 刪除前用 `alertdialog` 再確認，並說明紀錄會保留 | **通過** | `ChatPage.tsx:87-105`；文字在 `i18n/chat.ts:30`：「…檢驗紀錄和執行紀錄會保留。」 |
| 3.3 | 照片區：SVG `viewBox` 疊框、已知／沒看過的配色與「?」、可點選與鍵盤操作、找出一樣的、取消 | **通過（附註）** | `ChatPhotoCard.tsx:51-133`。附註：`chat_inspections.py:97-113` 只算和既有框重疊（IoU ≥ 0.35）的偵測，新找到的框會被丟掉（日誌顯示找到 2 個，回傳 `matched_count=1`）；而且每按一次都會留下一筆沒有對應訊息的 inspection |
| 3.4 | 核准卡：等待中與處理後兩種狀態、候選編號、裁切照片、最相近類別、核准建立／不建立 | **通過** | `ChatApprovalCard.tsx:155-229` |
| 3.5 | 沒有 `style=`、`#hex`、元件內中文或假資料 | **通過（附註）** | 見 (D)。附註：輸入框提示文字（`i18n/chat.ts:17`）寫了工單範例 `W-0002` |
| 3.6 | `tsc` 與 Vite 建置 | **通過** | 見 (C) |
| 3.7 | 和示意稿逐區比對、實際畫面操作 | **無法驗證** | 我沒有開啟瀏覽器，報告也沒有附截圖 |

### 4. 測試、日誌、資料庫與 SHA-256（SPEC 10.4）
| # | 項目 | 判定 | 依據 |
|---|---|---|---|
| 4.1 | 架構與靜態規範 pytest | **通過** | 見 (B)，2 passed，app.log 沒被動到 |
| 4.2 | 全套 28 passed | **無法驗證** | 全套會寫資料庫和 app.log，依規則沒有重跑 |
| 4.3 | SHA-256 和報告一致 | **通過** | 見 (A) |
| 4.4 | `sed -n '6240,6355p'` 和報告逐字相同 | **通過** | 見 (A)，`diff` 無差異 |
| 4.5 | 片段要涵蓋列出的每個 request_id 從進入到離開（10.4 規則 2） | **不通過** | 報告列出的 `01887a37`、`a886cec4`、`feb355fd`，加上 `a7a62d3d` 的進入行，都在第 6229–6239 行，沒包含在擷取範圍內 |
| 4.6 | 日誌證據檔清單 | **不通過（輕微）** | `test-report.md:9-21` 的總表停在階段 5 r3，沒有加入 stage-6 |
| 4.7 | 畫面證據（截圖） | **不通過** | 第 6 步報告沒有任何截圖，三方一致只對到日誌和資料庫兩方 |
| 4.8 | 資料庫：24 類、576 樣本完整 | **通過** | 見 (F) |
| 4.9 | 日誌和資料庫一致：tool_call 323–325、approval 59、model 7 筆 | **通過（附註）** | 數字都對得上。附註：approval 59 的 `candidate_id` 被清理步驟改成 NULL（日誌第 6350 行），報告 6.3 沒寫；candidate 31 是腳本自己建出來的（`create_temp_candidate`，日誌第 6301 行），報告寫「觸發」，沒說明它是人為製造的 |
| 4.10 | 沒有殘留暫存垃圾 | **通過** | uploaded_image 只剩 1 筆、`data/uploads` 1 個檔；找不到 `*.tmp`、`*.bak`、`tmp_*`；`backend/.pytest_cache` 的時間是 12/02 22:33，在本次之前就存在 |
| 4.11 | `OQ-018`、`OQ-019` 如實記錄 | **通過** | `open-questions.md:95-104`，內容和程式（`client.py:148,158`、model 6 啟用中）一致 |
| 4.12 | `REC-016` 如實記錄 | **不通過** | `record.md:111` 說拆出了 `agent/model_cfg.py`（137 行），但這個檔案**不存在**（實際是 `services/chat_models.py` 137 行）；它寫 `chat_inspections.py` 94 行，實際是 **128 行** |

另一個觀察（沒有給判定）：`deepseek-r1:1.5b` 在資料庫裡是 `supports_tools=t`，這個值是怎麼判斷出來的，我沒有追查。

---

## 審查總結

**通過（21）**：1.1、1.2、1.3（附註）、1.4、2.1、2.2、2.6、2.7、3.1、3.2、3.3（附註）、3.4、3.5（附註）、3.6、4.1、4.3、4.4、4.8、4.9（附註）、4.10、4.11

**不通過（9）**：
- 1.5 白話訊息沒有集中到 `errors.py`（輕微）
- 2.3 `step_finished` 成功時沒有白話說明（輕微）
- **2.4 即時事件完全沒記日誌**
- **2.5 使用者提問、助理回答與語言模型請求沒記日誌，用量被誤遮**
- **4.5 日誌片段漏掉列出的 3 個 request_id**
- 4.6 證據總表沒有加入 stage-6（輕微）
- **4.7 沒有畫面截圖**
- **4.12 `REC-016` 寫了不存在的檔案和錯的行數**

**無法驗證（5）**：
- 2.6b inspection 101 現在還在不在（已被清理步驟刪除）
- 2.8 核准路徑的實機證據
- 3.7 和示意稿比對、實際畫面操作
- 4.2 全套 28 項測試（會寫資料庫與日誌，沒有重跑）

**建議優先修**：2.5 和 2.4 是 SPEC 3.3 明定要記的事件，缺了就沒辦法只憑日誌還原一次對話。接著是 4.5 和 4.7 的證據完整性，以及 4.12 的紀錄更正。
