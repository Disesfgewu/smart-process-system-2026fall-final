# 第 6 步獨立複審報告（r2）：本機模型助理、問助理畫面、即時步驟、核准流程

**審查者**：Claude Code（Opus 5.5）。只採信我自己讀到或跑出來的結果。

**結論**：前次 9 項不通過，**8 項已修好，1 項（1.5）還有殘留**。另外新找到 1 個輕微問題，以及幾項報告沒有說清楚的地方。

**我做過的異動**：沒有改任何專案檔案。
- 暫存檔只放在 `/tmp`：`/tmp/rev6r2_*.txt`、`/tmp/rev6r2_dist`、`/tmp/rev6r2_logs`。
- `logs/app.log` 前後雜湊相同。
- `frontend/tsconfig.tsbuildinfo` 的時間仍是 09:27:18，因為這次我改用 `tsc --noEmit -p`，沒有加 `-b`。
- `git status` 的筆數前後都是 176。
- 你指定的 `logging_redaction` 測試會呼叫 `log_event`，照預設會在 `logs/app.log` 後面加一行（r2 證據檔第 6796 行就是這樣來的）。為了遵守規則 4，我用 `LOG_DIR=/tmp/rev6r2_logs` 把日誌導到別處再跑。
- 我用 grep 讀 `.env` 時，遮罩沒有生效，資料庫密碼出現在我自己的工具輸出裡。它沒有送到任何外部服務，這裡也不再重複。

---

## 我親自執行的指令與輸出

**(A) SHA-256、逐字比對、request_id 涵蓋**
```
$ wc -l docs/evidence/stage-6-r2-app.log   → 7075
$ sha256sum docs/evidence/stage-6-r2-app.log
874f34ab70a8b48d382705e9fe93d7a5d0ae7c8f4fc88929d2a969481fa01ec8
$ sed -n '6801,7075p' … > /tmp/rev6r2_log.txt ；awk 取 test-report.md 第 6.3 節 ```text 區塊 > /tmp/rev6r2_report.txt
275 / 275 行 → DIFF: IDENTICAL，兩檔雜湊都是 9379f482…0ebc396
request_id 涵蓋：報告列出 51 個；每個 id 在全檔出現的次數 = 在 6801–7075 區間內的次數（沒有任何 MISSING）；
區間內出現的 id 也全都在清單上（沒有 UNLISTED）
```
報告 `test-report.md:947` 的雜湊一致。`logs/app.log` 的雜湊也剛好等於這個值，代表證據檔就是現行日誌的原樣複本。

**(B) pytest（日誌導到 /tmp）**
```
BEFORE logs/app.log 874f34ab…01ec8 7075 行
$ LOG_DIR=/tmp/rev6r2_logs PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=backend backend/.venv/bin/python -m pytest -p no:cacheprovider \
   backend/tests/test_stage6_chat.py backend/tests/test_stage5_mcp.py -k "line_limits or logging_redaction or test_architecture_line_limits_and_layer_isolation" -v
test_stage6_line_limits_and_frontend_rules PASSED
test_stage6_logging_redaction_and_step_summaries PASSED
test_architecture_line_limits_and_layer_isolation PASSED
3 passed, 6 deselected, 1 warning in 31.53s
AFTER  logs/app.log 874f34ab…01ec8 7075 行（不變）
```

**(C) 前端**
```
$ npx tsc --noEmit -p tsconfig.json → exit=0
$ npx vite build --outDir /tmp/rev6r2_dist --emptyOutDir → ✓ 57 modules transformed … ✓ built in 728ms（exit=0）
grep "style=" frontend/src → 0；#hex（ts/tsx，排除 i18n）→ 0
```

**(D) PostgreSQL（`BEGIN READ ONLY; … ROLLBACK;`）**
```
part_class active=24（沒有其他狀態；max class_id=48，class 72 = 0 列）
sample_image 576 筆 / 24 類；sample 1186 = 0 列
candidate 0 | conversation 0 | message 0 | inspection 1（id=1）| uploaded_image 1
tool_call 361 | NULL | locate_parts  | 1 | ok     |                              | 15704
tool_call 362 | NULL | propose_class | 1 | denied | 使用者拒絕了這項修改資料的動作 | 621
tool_call 363 | NULL | propose_class | 1 | ok     |                              | 371
approval 67 | call 362 | candidate NULL | create_class | rejected | 01:31:43.838+00
approval 68 | call 363 | candidate NULL | create_class | approved | 01:31:54.038+00
max(call_id)=363，max(approval_id)=68
model: 4 deepseek-r1:1.5b supports_tools=t；6 qwen2.5:3b (t, active)
```

---

## 一、前次 9 項不通過逐一覆核

| # | 項目 | 判定 | 依據 |
|---|---|---|---|
| 1.5 | 白話訊息集中在 `errors.py` | **不通過（輕微，剩 2 處）** | `errors.py:157-210` 新增了 8 個 `ERR_*`。`chat.py:22,48-52,101-105`、`chat_inspections.py:17,29-46`、`chat_models.py:15-17,62-107`、`approval.py:15-18,79-83` 和 `client.py:20,184-197,238-239` 都改成用常數了。但 **`agent/client.py:70` 的 `"工具執行發生錯誤"` 和 `:76` 的 `"工具執行失敗"` 還是寫死的**。這兩句是工具失敗時的白話原因，正好是 SPEC 3.2-2 規定只能寫在 `errors.py` 的那一類。用 `[\p{Han}]` grep 這 6 個檔案的非註解行，只找到這兩處 |
| 2.3 | `step_finished` 帶白話說明，前端要顯示 | **通過（附註）** | 摘要由 `tool_audit.py:256-279` 的 `summarize_tool_step` 產生；`mcp_runner.py:195,280` 在成功時送出 `summary`；`useChatSession.ts:122` 接收；`ChatMessageList.tsx:48` 會用 `step.summary` 取代預設的「已完成」。日誌第 6861 行是 `summary='在照片中找到 1 個零件'`，截圖也看得到。**附註**：`summary` 沒有存進資料庫，`chat_helpers.py:258-271` 的 `serialize_tool_call_step` 也沒有這個欄位。`api/chat.ts:163-176` 的 `mergeStepsWithSummaries` 只能保留同一個分頁裡的資料，**重新整理或重新開啟後，步驟會退回顯示「已完成」** |
| 2.4 | 每個 SSE 事件都要記日誌 | **通過** | `events.py:75-86` 的 `publish()` 每次都會 `log_event("sse.{type}")`，沒有訂閱者也照記。r2 日誌裡：`sse.step_started` 4、`sse.step_finished` 4、`sse.approval_required` 3、`sse.approval_resolved` 3、`sse.message` 3（例如第 6845、6861、6912、6919、6866 行）。這次沒有發生失敗，所以 `run_failed` 是 0，但走的是同一個發布函式 |
| 2.5 | 完整提問、回答、LLM 請求／回應與真實 token 用量 | **通過（主體）**；另見新發現 N1 | `applog.py:77-82` 的 `_is_non_secret_field` 和 `tool_audit.py:54-55` 只放行數字型的 `*_tokens`，測試證明字串型的 `token`、`api_key` 仍會被遮罩。`AppLlmAuditBridge`（`events.py:99-144`）掛在 `client.py:159`；`chat.py:126-132` 記錄 `chat.user_message`，`chat_inspections.py:106-115` 記錄 `chat.assistant_message`，兩者都是 `keep_full`。日誌第 6831、6864 行有完整的提問和回答；第 6844 行 `llm.exchange` 有 `input_tokens=1954, output_tokens=29`；第 6865 行 `agent.run.finish` 有 `usage={input_tokens=4050, output_tokens=109…}`，舊版的 `'[REDACTED]'` 已經消失 |
| 4.5 | 日誌片段涵蓋列出的全部 request_id | **通過** | 見 (A)：51 個 id 都完整落在 6801–7075 區間，逐字 diff 相同 |
| 4.6 | 證據總表收錄第 6 步 | **通過** | `test-report.md:22-23` 同時收錄 `stage-6-app.log`（08a079ec…）和 `stage-6-r2-app.log`（874f34ab…），雜湊和實際檔案相符 |
| 4.7 | 真實瀏覽器截圖 | **通過（附註）** | 5 張 1440×960 的 PNG 我都看過了，三方對得上：<br>• **chat-scene**：步驟寫「在照片中找到 1 個零件 15.7 秒」，對應日誌 6861 的 15704ms 和 DB call 361。<br>• **find-same**：1 個綠色虛線框，文字是「找到 1 個和它一樣的零件」，對應日誌 6889 的 `matched_count=1`。<br>• **approval-pending**：`N-0036`，寫著「核准後成為『類別 72』」，對應日誌 6912 的 approval 67 / candidate 36。<br>• **approval-resolved**：「已選擇不建立」、步驟耗時 0.6 秒，對應 DB call 362 的 621ms（denied）。<br>• **approval-approved**：`N-0037`，「已核准，已建立類別 72」，對應日誌 6976 `insert part_class 72` 和 DB approval 68 approved。<br>附註見第三節 |
| 4.12 | `REC-016` 檔名與行數 | **通過** | `record.md:111` 列的行數我用 `wc -l` 逐一核對都正確：client 250、chat 251、chat_inspections 207、chat_models 165、chat_helpers 271、ChatPage 250、useChatSession 290、ChatPhotoCard 152、ChatApprovalCard 95。`agent/model_cfg.py` 已經不再被提到。REC-017 寫的 errors 210、applog 269、tool_audit 279、mcp_runner 294、events 153 也都相符。所有第 6 步相關的前後端檔案都低於 300 行，最大的是 `mcp_runner.py` 和 `mcp_server.py` 的 294 行 |

## 二、附註項與實機檢查

| # | 項目 | 判定 | 依據 |
|---|---|---|---|
| 5.1 | 「找出一樣的」補上額外綠框 | **通過** | `chat_inspections.py:176-197` 會把和既有框不重疊的偵測放進 `extra_boxes`，`count` 也把它們算進去。`api/chat.ts:96` → `useChatSession.ts:233` → `ChatPage.tsx:217` → `ChatPhotoCard.tsx:109` 會把它們畫出來 |
| 5.2 | `_detect_ollama_tools_support` | **通過（附註）** | `chat_models.py:23-38` 先讀 `capabilities`，再查 `/api/show`，判斷不出來就回 `None`。**附註**：它只在第一次註冊時呼叫（`:78`），已經存在的模型不會重新偵測，所以 DB 裡 `deepseek-r1:1.5b` 還是 `supports_tools=t`。我想打 Ollama 的 `/api/show` 核對，但服務沒有回應，這部分**無法驗證** |
| 5.3 | `i18n/chat.ts` 提示文字 | **通過** | `:17` 現在是「上傳照片後提問，例如：這是哪一類？這個場景和工單相符嗎？」，已經沒有 `W-0002` |
| 5.4 | pytest 三項唯讀測試、`app.log` 不變 | **通過** | 見 (B) |
| 5.5 | `tsc --noEmit`、`vite build` | **通過** | 見 (C) |
| 5.6 | DB：24 類、576 樣本、0 候選、0 對話、1 檢驗；tool_call 361–363 的 `message_id` 為 NULL；approval 67–68 | **通過** | 見 (D)，和報告 6.4 完全一致 |

## 三、新發現與報告揭露問題

| # | 項目 | 判定 | 依據 |
|---|---|---|---|
| **N1** | `llm.exchange` 沒記下模型要求呼叫哪個工具 | **不通過（輕微）** | SPEC 3.3 要求記錄模型「要求呼叫哪些工具」。但日誌第 6844、6907、6966 行都只有 `tool_calls=[<dict len=2>]`。原因是 `applog.py:113-118` 的 `depth >= 2` 會把巢狀 dict 縮成摘要，`keep_full` 也不會跳過這個限制。REC-017 第 3 點說「完整記錄…tool_calls」，這和實際不符。測試只驗了 `tool_calls=[]` 的情況，所以沒抓到 |
| N2 | 助理的回答和事實不符，報告沒有揭露 | **附註** | ① 日誌第 6864 行和 chat-scene 截圖：照片框上標的是「?」（沒看過）、結果標籤是「不確定」，但助理寫「零件編號 144 屬於類別 25…符合」。這違反提示詞「以工具結果為準」的規則，報告 6.1 只寫了「畫面忠實標示不確定」。② 日誌第 7001 行：核准建立之後，助理卻說「遇到了一些問題…新類別尚未完成審核」，報告也沒提。這兩件屬於模型能力問題，建議寫進 open-questions |
| N3 | approval-approved 截圖沒有捲到底 | **附註** | 截圖裡看不到第 3 則提問（candidate 37）、核准步驟的摘要「已核准建立『類別 72』」和第 3 則回答。核准結果只能從右側卡片證明 |
| N4 | 報告有漏字 | **附註** | `test-report.md:928`「全數 `.tsx`/`.ts`/`.css` 均  行」，中間少了數字 |
| N5 | 全套 29 passed、實機瀏覽器腳本 | **無法驗證** | 這兩項會寫資料庫和 `app.log`，依規則沒有重跑 |

---

## 審查總結

**通過**：
- 前次不通過、這次已修好：2.3（附註）、2.4、2.5（主體）、4.5、4.6、4.7（附註）、4.12
- 附註與實機檢查：5.1、5.2（附註）、5.3、5.4、5.5、5.6

**不通過**：
- **1.5**（輕微）：`agent/client.py:70,76` 還有 2 處工具失敗的備用白話字串沒有移到 `errors.py`。
- **N1**（輕微，新發現）：`llm.exchange` 的 `tool_calls` 被深度限制縮成 `<dict len=2>`，沒有記下工具名稱；REC-017 對這點的描述不實。

**無法驗證**：
- Ollama 對 `deepseek-r1:1.5b` 實際宣告的能力（服務沒有回應）。
- 全套 29 項測試和瀏覽器腳本重跑（會寫資料庫與日誌）。

**附註（不影響判定，建議處理）**：
- 2.3：步驟摘要沒有存進資料庫，重新整理後會消失。
- N2：助理有兩則回答和事實不符，報告沒有揭露。
- N3：核准截圖沒有捲到底。
- N4：報告第 928 行漏了數字。
- 5.2：舊的模型列不會重新偵測工具能力。

**建議優先修**：先修 N1，在 `AppLlmAuditBridge` 裡先把 `tool_calls` 攤平成工具名稱清單再記日誌；再修 1.5，把兩處備用字串改成 `ERR_*` 常數；最後補上 N2 的揭露並記入 open-questions。
