# 第 9 步「模型設定」複審 r3：獨立審查報告

**結論：r2 的 3 項新不通過（N1、N2、N3）都已修好，也都有實測依據。r2 列的 3 個小問題修好了 2 個；第 3 個（建立暫時資料後、清除前中斷）沒有處理，但 r2 本來就沒把它列為不通過。基本品質與安全複核全部通過。另外發現 3 個新的小問題，都不構成不通過。**

我沒有修改任何專案檔案。`docs/reviews/stage-9-r3.md` 目前是 0 位元組的空檔，我沒有動它。我產生的檔案都在 `/tmp/rev9r3/`、`/tmp/rev9r3_logs/`、`/tmp/rev9r3_dist/`。

---

## 0. 前後對帳

- **快照腳本**：`/tmp/rev9r3/snap.sh`，資料庫連線一律加 `default_transaction_read_only=on`。
- **比對方式**：每張表除了算筆數，還對整列內容 `row(t.*)::text` 算 md5，比只看筆數更嚴格。
- **拍攝時間點**：pytest 前（`before.txt`）、pytest 後（`after.txt`）、tsc／vite／機密掃描都做完後（`final.txt`）。

| 項目 | 前 | 後／結束時 |
|---|---|---|
| `tool_call` 筆數／內容 md5 | 790 / `9c67b91b…` | **相同** |
| `approval` | 135 / `97ed3a3c…` | **相同** |
| `eval_run` | 4 / `f8b17bd0…` | **相同** |
| `eval_result` | 16 / `71c75fe4…` | **相同** |
| `inspection` | 1 / `e35025e5…` | **相同** |
| `candidate` | 0 | **相同** |
| `model` 筆數與 `model_md5` | 77 / `a9392895…` | **相同**（`listed_at` 已還原） |
| `provider_credential` 筆數與 `cred_md5` | 3 / `7336cd4c…` | **相同**（密文與 `saved_at` 都已還原） |
| `part_class`、`sample_image`、`conversation`、`message`、`eval_task` | — | 相同 |
| `logs/app.log`、`stage-9-r3-app.log`、`test-report.md`、`record.md` 的 sha256 | — | 相同 |
| 專案檔案樹（路徑、大小、修改時間）、`git status` | — | 相同 |

- `after.txt` 和 `final.txt` 用 `diff` 比對完全相同。
- 唯一的差異是 **PostgreSQL 序列值往前推進**，例如：
  - `tool_call_call_id_seq` 919 → 956
  - `inspection_inspection_id_seq` 399 → 419
  - `eval_run_run_id_seq` 22 → 24

  序列不受交易回滾影響，這是正常現象，也不在本次指定的快照範圍內。另外這和 SPEC「編號不重複使用」的方向一致，所以不列為問題。

---

## 1. N1：中斷收尾後的部分評測不能當成完整成績 —— **通過**（有 1 個小問題）

- **後端判定**：`backend/app/services/evaluation.py:268-278`
  - 第 270 行：`is_complete = not running and completed_tasks >= total_tasks and total_tasks > 0`。
  - 第 271 行：`incomplete = not running and completed_tasks < total_tasks`。
  - 只有在 `is_complete` 時才計算 `metrics`；否則 `metrics=None`、`evaluated=is_complete`（第 281 行）。
  - 一般化：已結束但只完成 1/5 時，回傳 `evaluated=False, incomplete=True, metrics=None`。
- **列表**：`model_listing.py:196-207` 的 `eval_done_ids` 有三個條件：
  - `finished_at IS NOT NULL`；
  - 以每次評測（run）分組；
  - `.having(count(task_id) >= total_tasks)`。
- **前端**：
  - `api/models.ts:69-78` 加上了 `incomplete`、`completed_tasks`、`total_tasks` 欄位。
  - `i18n/models.ts:60-61` 的文字是「上次評測中途結束（僅完成 X / Y 題），不計入正式指標…」。
  - `ModelEvalPanel.tsx:118-124` 在 `!isRunning && incomplete` 時顯示這段提示。
  - `:50,55,60` 在 `metrics` 為 null 時顯示 `copy.emptyDash`（「—」）。
  - `:144` 在 `incomplete` 時不顯示「尚未評測」。
- **測試**：`test_stage9_models_eval.py:120-140` 在回滾交易裡建立 1/5 的評測，驗證 `evaluated is False`、`incomplete is True`、`metrics is None`，以及列表的 `evaluated is False`。本次執行 **PASSED**。
- **小問題（不列為不通過）**：列表和評測面板對「已評測」的定義不同。
  - 列表只要**任何一次**評測完整就標「已評測」；評測面板只看**最近一次**。
  - 我用唯讀 SQL 重現 run 16 之前的狀態：gemini 符合列表條件的評測是 run 6（5/5），但最近一次是 run 11（1/5）。
  - 所以當時列表會顯示「已評測」，面板卻顯示「中途結束」、指標都是「—」。
  - 這不構成美化數字（run 6 確實是一次完整評測），但兩處標示會不一致。現有測試只涵蓋「從來沒有完整評測過」的模型。

## 2. N2：全套 pytest 前後資料庫零異動，加上測試補強 —— **通過**

- **全套 pytest**：用指定的指令執行（`LOG_DIR=/tmp/rev9r3_logs`），結果 **41 passed, 13 warnings in 92.43s**，結束碼 0（`/tmp/rev9r3/pytest.txt`）。
  - 正式 `logs/app.log` 的雜湊沒有變。
  - 測試日誌寫進 `/tmp/rev9r3_logs/app.log`，共 822 行。
- **資料庫零異動**：見第 0 節，指定的資料表與 `model_md5`、`cred_md5` **100% 相同**。
- **`conftest.py:12-51`**：session 範圍、自動套用。
  - 測試前記下 `tool_call`、`approval`、`eval_run` 的最大編號，以及 `listed_at`、密文與 `saved_at`。
  - 結束時刪除超過這些編號的紀錄，並還原上述欄位。
- **全檔機密掃描**：`test_stage9_models_eval.py:23-32` 現在讀取整份日誌，已不再只看最後 40,000 個字元。
- **範圍清除測試**：`:89-113` 在 `make_rollback_session_factory` 的回滾交易裡，同時建立「並行」和「評測」各一筆假檢驗、假候選。清除後驗證評測那筆已刪除、並行那筆還在。
- **其他測試**：
  - `finalize_stale_eval_runs`：`:133`，在回滾交易內執行，不會誤收正式資料庫裡的評測。
  - N1 部分評測：`:134-140`。
- **小問題 1（不列為不通過）**：`conftest.py:33-42` 用「編號大於測試開始時的最大值」來刪資料。
  - 如果 pytest 執行時，正式服務剛好有使用者操作，這段期間使用者產生的 `tool_call`、`approval`、`eval_run` 也會一起被刪掉。
  - 這正是 r1 曾在評測清除邏輯裡指出的同一種模式。這次測試時沒有並行操作，所以沒有實際影響。
- **小問題 2（不列為不通過）**：`_assert_no_secrets_leaked` 的比對清單只有三把 API 金鑰和一把無效的測試金鑰。
  - 沒有包含 shell 的 `NVIDIA_API_KEY` 和加密主密鑰。
  - 我另外做的全面掃描對這兩項都是 0 命中。

## 3. N3：`.env` 金鑰優先序、REC-021／022 的正確性、`saved_at` 更新 —— **通過**

- **程式**：
  - `config.py:22-37` 的 `_read_dotenv_map()` 會讀取 `.env` 並去除引號。
  - `:70-76` 的 `model_post_init` 讓 `.env` 裡的三把 API 金鑰、`EMBEDDING_API` 和 `APP_ENCRYPTION_KEY` 覆蓋 shell 環境變數。
  - `:88-107` 的 `secret_values()` 把 `os.environ["NVIDIA_API_KEY"]` 也納入遮蔽。
  - `credentials.py:135-137` 在更換金鑰時設定 `existing.saved_at = now(utc)`。
- **實測**（`/tmp/rev9r3/cmp.py`，只印比對結果，不印金鑰）：
  - shell 確實匯出了 `NVIDIA_API_KEY`（在 `~/.bashrc`），而且和 `.env` 的 `NVIDIA_API_KEY`、`EMBEDDING_API` 都**不同**。
  - 資料庫 `provider_credential` 解密後：**nvidia 等於 `.env` 的 `NVIDIA_API_KEY`（True）**，不等於 shell 的金鑰。anthropic、google 也都等於 `.env`。
  - `get_settings().nvidia_api_key` 等於 `.env`（True），不等於 shell（False）。`secret_values()` 有包含 shell 金鑰（True）。
  - nvidia 的 `saved_at` 是 `06:59:07.817 UTC`，與證據日誌第 19200 行 `14:59:07.823 [db update provider_credential] pk='nvidia'` 吻合，代表 `saved_at` 有隨更換更新。
- **REC-021 第 7 點**（`record.md:167`）：寫的是 183 行，實際 `wc -l` 也是 183（`test_stage5_mcp.py` 199 行）。**相符**。
- **REC-021 第 9 點**（`record.md:169`）：
  - 「shell 的金鑰和 `.env` 兩把都不同」：實測為真。
  - 「`.env` 的 `NVIDIA_API_KEY` 和 `EMBEDDING_API` 是同一把」：實測 `NVIDIA==EMBEDDING_API: True`。
  - Ollama 重新讀取回 200：日誌第 17196、18481、18549 行都是 `status_code=200`。
  - **相符**。
- **REC-022 與 test-report 9.7**：所寫的程式改動都和實際程式碼一致；筆數（790／135／4／16／77）也和我的快照相同。
  - 報告列的 `model_md5`（`a559be3d…`）、`cred_md5`（`5130ef02…`）用的是開發者自己的雜湊算法，我無法用相同算法重現，所以這兩個雜湊值本身**無法驗證**。
  - 不過「前後 100% 相同」這個結論，已由我自己更嚴格的快照證實。
- **補充觀察**：shell 的金鑰仍然留在 `~/.bashrc`。程式已不再使用它，但它仍然存在於 `.env` 之外。這屬於專案外的設定，建議專案負責人決定要不要移除。

## 4. 基本品質與安全複核

| 項目 | 結果 | 依據 |
|---|---|---|
| tsc | **通過** | `tsc --noEmit` 結束碼 0，沒有任何輸出 |
| vite build | **通過** | 77 個模組，1.02 秒完成，輸出到 `/tmp/rev9r3_dist`；`frontend/dist` 內容沒有變（目錄 mtime 因 vite 暫存檔而變動，檔案樹雜湊相同） |
| 檔案行數 < 300 | **通過** | 125 個檔案，≥300 行的有 0 個；最大的是 `candidate_queries.py` 297 行、`test_stage7_candidates.py` 295 行，`evaluation.py` 292 行 |
| SHA-256 | **通過** | `stage-9-r3-app.log` 和 `logs/app.log` 都是 `b5f47629…a9b8d2e3`，與 `test-report.md:32`、REC-022、9.7 節相同；20,989 行與報告一致；前 19,199 行與 r2 日誌逐位元組相同（`cmp`） |
| 9.7 節兩段日誌逐字比對 | **通過** | A 段 `sed -n '19200,19201p'`（2 行）、B 段 `sed -n '20964,20989p'`（26 行），`diff` 都完全相同 |
| 機密掃描 | **通過（0 命中）** | 見下方說明 |

**機密掃描的範圍：**

- **比對對象**：共 17 組機密、47 個比對字串。
  - `.env` 的 Anthropic、NVIDIA、Google 金鑰，`EMBEDDING_API`，`APP_ENCRYPTION_KEY`，`POSTGRES_PASSWORD`，`DATABASE_URL` 裡的密碼。
  - shell 的 `NVIDIA_API_KEY`。
  - 資料庫 3 筆密文（hex 形式與 Fernet token 形式都比對）以及 3 把解密後的明文。
  - 長度 32 字元以上的值，另外比對前 16 碼與後 12 碼。
- **掃描範圍**：
  - 檔案：`logs/`、`docs/`、`backend/`（不含 `.venv`）、`frontend/src`、`frontend/dist`、SPEC、示意稿 HTML、README 等設定檔、`data/reports`、`data/eval`、`data/uploads`。
  - 本次產生的 `/tmp/rev9r3_logs`、`/tmp/rev9r3_dist` 與 pytest 輸出。
  - 唯讀 `pg_dump` 匯出的資料庫全部資料（8.79 MB，`provider_credential` 另外處理）。
- 合計 272 個檔案、約 51 MB，**命中 0 次**。

---

## 5. r2 小問題的追蹤

| r2 小問題 | 狀態 |
|---|---|
| 更換金鑰成功時 `saved_at` 不會更新 | **已修正**（`credentials.py:137`，有資料庫與日誌佐證） |
| 範圍清除的測試只測了空清單 | **已修正**（`test_stage9_models_eval.py:95-113`） |
| 建立暫時資料後、清除前中斷，資料會殘留 | **未處理**：`finalize_stale_eval_runs`（`eval_tasks.py:92-103`）只填 `finished_at`，不清殘留資料；REC-022 也沒有提到。r2 原本就沒列為不通過，維持小問題 |

---

## 總結

**不通過：無。**

**無法驗證：**
- 9.7 節列的 `model_md5`（`a559be3d…`）與 `cred_md5`（`5130ef02…`）這兩個雜湊值本身。開發者沒有附上快照腳本，我無法用相同算法重現。「前後相同」的結論已由我自己的快照證實。
- r2 留下的「評測判定規則過去有沒有被改過」，仍然無法驗證，因為 `backend/` 還沒有納入 git。

**小問題（不列為不通過，建議處理）：**
1. 列表的「已評測」看任何一次完整評測，面板只看最近一次；最近一次中途結束時，兩處標示不一致。
2. `conftest.py` 用「編號大於某值」來刪除；如果 pytest 執行時有使用者在操作，使用者的 `tool_call`、`approval`、`eval_run` 會被誤刪。
3. 測試裡的機密檢查沒有包含 shell 的 `NVIDIA_API_KEY` 和加密主密鑰。
4. 評測在建立暫時資料後、清除前中斷時，資料會殘留（沿用 r2）。
5. shell 的 `NVIDIA_API_KEY` 仍然匯出在 `~/.bashrc`，程式已不使用，由專案負責人決定是否移除。
