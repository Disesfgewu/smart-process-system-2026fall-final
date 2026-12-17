# 第 6 步獨立複審報告（r3）

**審查者**：Claude Code（Opus 5.5）。只採信我自己讀到或跑出來的結果。

**結論**：前次 2 項不通過（`1.5`、`N1`）都已修好，附註 N2–N4 也都已處理。剩下 1 個輕微附註：`OQ-020` 本身沒有跟著 r3 更新。pytest、`tsc` 和 `vite build` 這次**沒有執行**：本次會話處在計畫模式，只允許唯讀操作，而這些指令會寫入 `/tmp`（`tsc` 也可能寫入 tsbuildinfo）。這幾項列為「無法驗證」。

**我做過的異動**：沒有改任何專案檔案或資料庫。暫存檔只有 `/tmp/rev6r3_log.txt`、`/tmp/rev6r3_report.txt`、`/tmp/rev6r3_listed.txt`、`/tmp/rev6r3_inrange.txt`（這幾個是在計畫模式下寫入 `/tmp` 的唯讀比對用中間檔）。另外寫了一份計畫檔，列出尚未執行的測試指令。資料庫只用 `BEGIN READ ONLY … ROLLBACK` 查詢。檢查 `.env` 金鑰有沒有外洩時，我只輸出出現次數，沒有印出金鑰本身。

---

## 1. `1.5`：白話錯誤訊息集中在 `errors.py` — **通過**

```
$ grep -n "ERR_TOOL_RPC_ERROR\|ERR_TOOL_CALL_FAILED" -r backend/app
backend/app/errors.py:205:ERR_TOOL_RPC_ERROR = ErrorSpec(        message="工具執行發生錯誤"
backend/app/errors.py:211:ERR_TOOL_CALL_FAILED = ErrorSpec(      message="工具執行失敗"
backend/app/agent/client.py:23-24:   import 兩個常數
backend/app/agent/client.py:75: msg = (resp["error"] or {}).get("message") or ERR_TOOL_RPC_ERROR.message
backend/app/agent/client.py:81: raise ToolError(text or ERR_TOOL_CALL_FAILED.message)
```
- 我用 `grep -nP '[\p{Han}]'` 掃了 5 個檔案（`client.py`、`chat.py`、`chat_inspections.py`、`chat_models.py`、`approval.py`），並排除註解行。剩下的中文**全部是 docstring**，例如 `client.py:1,35,42,102`、`approval.py:1,33,54,76,178,217`。沒有任何寫死、使用者看得到的錯誤字串。
- `errors.py` 是 222 行，和報告一致。

## 2. `N1`：`llm.exchange` 的 `tool_calls` 摘要 — **通過**

- `events.py:130-135` 把每個工具呼叫寫成 `f"{tc.get('name')}({summarize_value(tc.get('input') or {})})"`，已經不會再被深度限制縮成 `<dict len=2>`。參數仍經過 `summarize_value`，所以照樣會遮罩密鑰。
- 我在 `docs/evidence/stage-6-r3-app.log` 第 7519–7793 行找到的 `llm.exchange`：
  - **7562**：`tool_calls=["locate_parts({find_mode='all', image_id=90})"]`，`input_tokens=1954, output_tokens=29`
  - **7580**：`tool_calls=[]`，`2097 / 106`
  - **7625**：`tool_calls=['propose_class({candidate_id=42})']`，`2121 / 23`
  - **7652**：`2217 / 55`
  - **7684**：`tool_calls=['propose_class({candidate_id=43})']`，`2202 / 23`
  - **7717**：`2300 / 84`
- `agent.run.finish` 的用量總計：
  - 7583 是 `4051/135`（1954+2097 / 29+106 ✓）
  - 7655 是 `4338/78`（✓）
  - 7720 是 `4502/107`（✓）
- 金鑰外洩檢查：
  - 這個區間裡 `REDACTED` 出現 0 次，`sk-…`、`password=`、`Bearer` 的組合也是 0 次。
  - `.env` 的 `ANTHROPIC_API_KEY`、`NVIDIA_API_KEY`、`GOOGLE_API_KEY`、`APP_ENCRYPTION_KEY`、`POSTGRES_PASSWORD` 的實際值，在整個證據檔裡出現 **0 次**。

## 3. `N2` / `OQ-020`：如實揭露模型行為 — **通過（附註）**

- `test-report.md` 第 6.1 節（約第 936–939 行）三項都有如實揭露：
  - Turn 1 只呼叫了 `locate_parts`，沒有接著呼叫 `classify_parts`，就自行臆測「類別 25…相符」。這和日誌第 7580 行一致。
  - Turn 2 工具已回報「使用者拒絕」，但模型文字仍寫「已經將…42 建立成新類別」。這和日誌第 7652 行一致。
  - Turn 3 模型誤稱「門檻 0.75」。這和日誌第 7717 行一致。
  - 報告也明確寫出：畫面一律以資料庫的結構化結果為準。
- **附註**：`docs/open-questions.md:107-111` 的 `OQ-020` 內容**還停在 r2**。它寫的是 `call_id=361`、「類別 72」、Turn 3「遇到了一些問題」，沒有補上 r3 的 Turn 2 矛盾和 Turn 3 的 0.75 誤述。REC-017 第 5 點說「`OQ-020` 模型誤差揭露」，但實際只有報告更新了。不影響判定，建議同步更新。

## 4. `N3`：核准截圖要完整 — **通過**

- `verify_stage6_browser.py:121-135` 先等到 `.msg-asst-wrap` 至少 3 個（第 3 則回答已經渲染出來），再到資料庫確認 candidate 是 approved、active 類別數加 1。之後執行 `.chat-stream.scrollTop = scrollHeight`，等待 400ms，再以 `full_page` 截圖。拒絕路徑（`:107-109`）也有一樣的捲動。
- 我用 Read 看了 `stage-6-approval-approved.png`（1440×960），下列內容都清楚可見，沒有截斷或白畫面：
  - Turn 2 的提問（candidate_id=42）、回答，以及步驟「提出新類別／使用者拒絕了這項修改資料的動作 0.7 秒」，對應 DB 的 685ms。
  - Turn 3 的提問（candidate_id=43）和含「0.75」的回答。
  - 步驟「提出新類別／**已核准建立「類別 76」** 0.2 秒」，對應 DB 的 180ms。
  - 右側卡片 `N-0043`「已核准，已建立類別 76。」
  - 頂端的「1 個新零件待核准」應該是指被拒絕、仍未處理的 candidate 42，符合當時的狀態。

## 5. `N4`、證據雜湊、逐字對帳、`REC-017` — **通過**

- `test-report.md:24` 已收錄 `stage-6-r3-app.log`，雜湊是 `910d7484…e554`。第 6.1 節（第 929 行）已改成「均 `< 300 行`」。
- 雜湊核對：
```
$ sha256sum docs/evidence/stage-6-r3-app.log logs/app.log
910d74849c44e81246fe77cc48300b91eb0eefc468a7338a506e362e0592e554  docs/evidence/stage-6-r3-app.log
910d74849c44e81246fe77cc48300b91eb0eefc468a7338a506e362e0592e554  logs/app.log
$ wc -l → 7793 / 7793
```
- 逐字比對：
```
$ sed -n '7519,7793p' … > /tmp/rev6r3_log.txt；取報告 6.3 節 ```text 區塊 > /tmp/rev6r3_report.txt
275 / 275 行，diff → DIFF: IDENTICAL；兩檔 sha256 = 5df48c40…a454
報告列出 50 個 id，區間內不重複的 id 也是 50 個；comm -3 → 0 行（0 遺漏、0 多餘）
```
  - **附註**：`stage6-browser-e2e` 這個 id 在整個檔案出現 84 次，區間內 44 次。其餘 40 次在第 6894–7071 行，是 r2 那次執行用了同一個固定 id。這不影響 r3 區間的完整性。其他 49 個 id 全部只出現在這個區間裡。
- REC-017（`record.md:115-125`）列的行數我用 `wc -l` 逐一核對過，全部相符：
  - errors 222、client 255、approval 232、applog 269、tool_audit 279、mcp_runner 294
  - events 153、test_stage6_chat 247
- 第 6 步相關的檔案最大是 294 行（`mcp_runner.py`、`mcp_server.py`），`useChatSession.ts` 是 290 行。全專案唯一 ≥300 行的是 `backend/tests/test_stage5_mcp.py`（377 行），那是第 5 步的檔案，不在這次範圍內。

## 6. 自動化測試、前端建置、資料庫對帳

| 子項 | 判定 | 依據 |
|---|---|---|
| pytest `test_stage6_chat`（line_limits / logging_redaction） | **無法驗證** | 計畫模式只允許唯讀，沒有執行 |
| pytest `test_stage4_readonly_ui`（line_limits_and_layer_isolation） | **無法驗證** | 同上 |
| `tsc --noEmit`、`vite build --outDir /tmp/rev6r3_dist` | **無法驗證** | 同上，而且 `tsc` 可能寫入 tsbuildinfo |
| 報告說的「29 passed in 83.08s」 | **無法驗證** | 要跑全套測試才能確認，而全套測試會寫資料庫和日誌 |
| 資料庫唯讀對帳 | **通過** | 見下方 |
| `logs/app.log` 沒有被變動 | **通過** | 雜湊 `910d7484…e554`、7793 行；最後一行是 `09:44:19.694 … [service.chat.delete_conversation] … conversation_id=14`，和證據檔最後一行相同 |

資料庫唯讀查詢的結果：
```
BEGIN READ ONLY;
active_cls=24 | all_cls=24 max=48 | cls76=0 | sample_image=576 | sample1191=0
candidate=0 | conversation=0 | message=0 | inspection=1 ids=1 | uploaded_image=1
399|NULL|locate_parts|1|ok||20442
400|NULL|propose_class|1|denied|使用者拒絕了這項修改資料的動作|685
401|NULL|propose_class|1|ok||180
76|400|NULL|create_class|rejected|2026-12-03 01:44:01.335709+00
77|401|NULL|create_class|approved|2026-12-03 01:44:11.616748+00
tool_call count=379 max=401 | approval count=66 max=77
ROLLBACK
```
這和報告第 6.4 節完全一致，包含 `tool_call=379`、`approval=66` 的總數。三方對帳結果：日誌第 7562 和 7684 行、截圖上的 0.7 秒和 0.2 秒、DB 的 685ms 和 180ms，三者都對得上。

---

## 審查總結

**通過**：
- `1.5`：`errors.py` 已集中管理，5 個模組都不再有寫死的錯誤字串。
- `N1`：`tool_calls` 已記下工具名稱和參數，token 用量是真實數字、加總正確，沒有金鑰外洩。
- `N2`：報告 6.1 如實揭露三輪的實測誤差（附註見下）。
- `N3`：腳本會捲到底並等回覆出現，截圖完整。
- `N4`：證據總表收錄了 r3 日誌，`< 300 行` 也已補上。
- 證據 SHA-256、第 6.3 節 275 行逐字 diff 相同、50 個 request_id 0 遺漏 0 多餘。
- `REC-017` 的行數相符，第 6 步所有檔案都低於 300 行。
- 資料庫三方唯讀對帳；`logs/app.log` 沒有被這次審查變動。

**不通過**：無。

**無法驗證**（本次在計畫模式下，沒有執行會寫檔的指令）：
- 兩組 pytest（第 6 步的 line_limits / logging_redaction，第 4 步的 layer isolation）
- `tsc --noEmit`、`vite build`
- 全套 29 passed 的說法

**附註（不影響判定）**：
- `docs/open-questions.md` 裡的 `OQ-020` 還是 r2 的內容（call 361、類別 72），沒有補上 r3 的 Turn 2 拒絕後誤寫已建立、Turn 3 誤提 0.75 門檻。建議和報告 6.1 同步。
- `stage6-browser-e2e` 是固定的 request_id，r2 和 r3 都用同一個。

如果要補完「無法驗證」的部分，請離開計畫模式讓我執行。指令已寫在計畫檔裡，日誌一律導到 `/tmp/rev6r3_logs`，建置輸出到 `/tmp/rev6r3_dist`，執行前後會比對 `logs/app.log` 的雜湊。
