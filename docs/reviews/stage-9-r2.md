# 第 9 步「模型設定」複審 r2：獨立審查報告

**結論：初審的 8 項不通過，程式部分都修好了，也都有實測依據。初審 4 項無法驗證中，3 項已補齊，1 項仍無法驗證。另外發現 3 項新的不通過。**

最需要注意的新問題：fix (4) 讓中斷的評測會被自動收尾，但收尾之後，只跑完 1 題的評測會被畫面當成完整評測顯示（例如 100%／100%）。

我沒有修改任何專案檔案。不過，依指示執行完整 pytest 時，測試本身寫入了正式資料庫（見第 0 節），這部分無法避免，在此如實揭露。

---

## 0. 前後對帳

快照腳本是 `/tmp/rev9r2_snap.sh`，資料庫連線一律加上 `default_transaction_read_only=on`。我在 pytest 前、pytest 後、全部檢查結束後各拍一次。

| 項目 | pytest 前 | pytest 後／結束時 |
|---|---|---|
| `logs/app.log` 的雜湊 | `8fc5d318…1133` | 不變 |
| `stage-9-app.log`、`stage-9-r2-app.log`、`test-report.md`、`record.md` | — | 雜湊不變 |
| 專案檔案樹（路徑、大小、修改時間；含 `frontend/dist`、`data/`） | — | 不變；`git status` 也不變 |
| `provider_credential` 密文與 `saved_at` | `746bacb7…` | 不變 |
| `eval_run`、`eval_result`、`inspection`、`candidate`、`data/uploads` | — | 不變（`uploads` 為 0 檔） |
| **`model` 表的雜湊** | `c9b947f9…` | **`74f1589a…`**：三家雲端模型的 `listed_at` 從 06:39 推進到 06:48 UTC |
| **`tool_call`／`approval` 筆數** | 756／128 | **790／135**：第 5–8 步的測試留下 34 筆 `tool_call`（call_id 809–843，`message_id` 為空）和 7 筆 `approval`（都已核准或拒絕，沒有待核准） |

tsc、vite build 與機密掃描這三步**沒有造成任何變動**（pytest 後與結束時的快照比對結果完全相同）。另外，pytest 會實際呼叫 Anthropic、Google、NVIDIA 的服務。

---

## 1. 初審 8 項不通過的逐項複驗

### (1) REC-020／REC-021 與 test-report 9.2、9.6 的誠實揭露 —— **通過**

我從證據日誌的 `eval.agent.progress` 逐題取出每次評測的成績，結果與 `record.md:152-157,161` 及 `test-report.md:1836-1837` 完全一致：

| run | 模型 | 成績 | 未通過的題目 |
|---|---|---|---|
| 1 | haiku | 4/5 | write |
| 2 | gemini | 4/5 | write |
| 3 | haiku | 4/5 | write |
| 4 | gemini | 3/5 | write、recover |
| 5 | haiku | 5/5 | — |
| 6 | gemini | 5/5 | — |
| 10 | haiku | 5/5 | — |
| 11 | gemini | 1/5 | 中斷（日誌 17156 在 14:30:35 關閉服務） |
| 12 | haiku | 4/5 | write |
| 15 | haiku | 4/5 | write |
| 16 | gemini | 4/5 | recover |

- 「應用程式外的 SQL 清除沒有日誌」已明確寫出。
- `stage-9-app.log` 與 r2 日誌的前 14,784 行逐位元組相同（`cmp`）。
- 資料庫 run 15 的 5 題延遲為 1977、15127、5163、2337、4987 毫秒，平均 5918 毫秒。run 16 為 2362、3125、4502、1086、3256 毫秒，平均 2866 毫秒。
- 未通過原因有資料庫 trace 佐證：
  - run 15 的 write 題只呼叫了 `locate_parts`、`classify_parts`，沒有呼叫 `propose_class`。
  - run 16 的 recover 題，第一次呼叫 `locate_parts` 就直接成功。
- 附註（不影響判定）：
  - run 7、8、9、13、14 是 pytest 建立的假紀錄（日誌 15611、16429、18299-18300，`model_id=999999`），報告沒有提到。
  - run 5、10、12 是移除 Anthropic 金鑰時連帶刪除的，這有日誌（16621、17213、18580），但報告沒有說明。

### (2) 用無效金鑰「更換金鑰」不會覆寫可用金鑰 —— **通過**

- **後端順序正確**：`credentials.py:125` 先取得加密器 `_get_fernet()`，`:126` 再呼叫 `fetch_provider_models` 驗證金鑰，驗證通過後 `:127-139` 才寫入資料庫。
- **前端**：`useProviderKeyActions.ts:38-54` 失敗時只顯示錯誤並重新讀取狀態，已沒有刪除金鑰的補救動作。
- **E2E 日誌**：`4d88c734` 在整份日誌中只有 3 行（18748-18750）：PUT 請求 → `provider.fetch.error status_code=401` → 回 400。中間**沒有任何資料庫寫入**。
- **截圖**：`cloud-models.png` 顯示 Anthropic「金鑰已儲存」、紅色錯誤訊息，清單也還在。
- **資料庫**：Anthropic 金鑰解密後與 `.env` 相同；Anthropic 模型 14 筆。
- **測試**：`test_stage9_models_eval.py:193-203` 驗證密文與模型筆數不變，本次執行通過。
- 小問題：`saved_at` 只有資料庫預設值（`eval_models.py:39`），所以「成功更換」金鑰時這個時間不會更新。

### (3) 評測只清除本次自己建立的資料 —— **通過**

- **程式**：
  - `tool_audit.py:32-33` 新增兩個欄位，記錄本次建立的檢驗與候選編號。
  - `inspection.py:206-210`、`inspection_classify.py:123-127` 在建立資料後寫入這兩個欄位。
  - `evaluation.py:117-122` 在每題的 `finally` 中呼叫清除。
  - `eval_tasks.py:137-182` 只依精確編號刪除，已沒有「刪除編號大於某值」的邏輯。
- **日誌**：run 15、16 新增的檢驗 336–341、候選 164–165，全部被逐一刪除，沒有刪到其他資料。目前資料庫的 `inspection` 只剩 1 筆（12/2 那筆）。
- 測試偏弱：`test_stage9_models_eval.py:93-95` 只用空清單呼叫清除函式，沒有模擬「評測同時有使用者資料」的情境，所以報告寫的「範圍清理不傷既有檢驗」其實沒有被真正測到。

### (4) 評測中斷或出錯時不會停在「進行中」 —— **通過**（但引發一個新問題，見第 3 節 N1）

- **程式**：
  - `evaluation.py:46-60`：模型不存在時的 `return` 位於 `try` 內。
  - `:161-178`：補上了 `except Exception` 與 `finally`，會強制填入 `finished_at`。
  - `eval_tasks.py:92-103` 的 `finalize_stale_eval_runs` 由 `main.py:72` 在啟動時呼叫。
- **日誌**：第 17628-17629 行為 `db update eval_run pk=11`，以及 `finalized_stale_eval_runs=1`。
- **資料庫**：4 筆 `eval_run`（6、11、15、16）的 `finished_at` 都有值。
- **測試**：`test_eval_error_marks_finished_at_and_scoped_cleanup` 通過。

### (5) `listed_at` 會更新 —— **通過**

- **程式**：`model_listing.py:79` 與 `:142` 在更新既有模型時會一併更新 `listed_at`。
- **資料庫實況**：本機 5 個對話模型的 `listed_at` 都是 06:39:14.798Z，與日誌 `23d2135a` 那次讀取一致。雲端各家的最小值與最大值相同，並且在我執行 pytest 後推進到 06:48。
- **測試**：`:175-191` 驗證 `listed_at` 確實推進。

### (6) 後端不回傳中文畫面文字 —— **通過**

- 後端只回傳代碼：`model_listing.py:238-240` 回 `unavailable_code`，`model_activation.py:40,160,240` 回 `error_code`。
- 搜尋後端與前端，`source_label`、`unavailable_reason` 的出現次數為 0。
- 後端剩下的中文字串只有評測送給語言模型的提示（`evaluation.py:74-78`）和判定用的關鍵字（`eval_tasks.py:127`），都不是畫面文字。
- 前端在 `i18n/models.ts:115-122` 轉成中文，經 `zh-TW.ts:3,19` 匯入，`FeatureModelsPanel.tsx:130,167` 使用。

### (7) 所有檔案少於 300 行 —— **通過**

- 檢查範圍：`backend/app`、`backend/tests`、`frontend/src` 的 `.py`／`.ts`／`.tsx`／`.css`，共 124 個檔案（我另外也掃了整個 `backend/`，不含 `.venv`，結果相同）。
- 最大的檔案：`candidate_queries.py` 297 行、`test_stage7_candidates.py` 295 行、`useChatSession.ts` 290 行。
- 拆分後：`test_stage5_mcp.py` 199 行、`test_stage5_mcp_approval.py` **183 行**。REC-021 寫成 159 行，數字不符，屬小筆誤。

### (8) 定期查詢不記錄、上游錯誤要記錄 —— **通過**

- **後端**：`main.py:90-96` 判斷是否為定期查詢，`:119-138` 是定期查詢時不寫進入與離開的紀錄；出錯時 `:140-142` 仍會記錄。
- **前端**：
  - `api/models.ts:142,180,186` 帶上 `?poll=1`。
  - `useModelsPage.ts:118-130` 的計時器都使用定期查詢參數。
  - `App.tsx:38` 的健康檢查也一樣。
- **實測**：
  - r2 日誌第 14785 行之後，出現 `poll` 的次數為 0。
  - run 15 進行的 30 秒內，`evaluation` 請求只被記錄 1 次（畫面第一次載入那次）。
  - 我執行 pytest 產生的日誌中，補算狀態查詢被記錄 0 次。
- **上游錯誤**：`provider_fetch.py:53` 與 `:62-68` 會記錄 `provider.fetch.error`，包含狀態碼與回應內容前 200 字。日誌 18609、18749 是 401。
- 附註：回應內容前 200 字是原樣寫入日誌的，如果上游服務把使用者輸入的錯誤金鑰原樣回傳，這段文字沒有額外遮蔽。三家服務目前的實際回應都不含金鑰。

---

## 2. 初審 4 項無法驗證與實測核對

| 項目 | 結果 | 依據 |
|---|---|---|
| 全套 pytest | **通過** | **41 passed，96.25 秒**，結束碼 0（`/tmp/rev9r2_pytest.txt`） |
| `_assert_no_secrets_leaked` 是否掃描 `LOG_DIR` | **通過**（有限制） | `config.py:38,47` 讀取 `LOG_DIR`。執行期間 `logs/app.log` 雜湊沒有變，`/tmp/rev9r2_logs/app.log` 寫入 819 行。限制：只掃描檔案最後 40,000 個字元。第 9 步測試的內容位於第 109,790 位元組起，在掃描範圍內，但全檔沒有被掃到。 |
| 測試是否驗證密文與模型筆數不變 | **通過** | `:197-203` |
| tsc／vite build | **通過** | tsc 結束碼 0、沒有輸出；vite build 處理 77 個模組，0.9 秒完成，輸出到 `/tmp/rev9r2_dist` |
| 停用按鈕的對比度 ≥ 4.5:1 | **通過** | `models-eval.css:27-31` 設定 `opacity: 1`，權重高於 `base.css:34` 的 0.55。依 tokens 疊色計算（含綠、藍漸層的最差情況）：使用中模型的名稱 #f8fafc 是 **13.0:1**；「使用中」標籤 #86efac 是 **7.5:1**；「助理正在使用」按鈕是 **11.1:1**。修正前（0.55 透明度）這兩者分別只有 3.5:1 與 4.4:1。 |
| 截圖、資料庫、日誌三方一致 | **通過** | 見下表 |
| 雜湊 | **通過** | `stage-9-r2-app.log` 與 `logs/app.log` 都是 `8fc5d318…a1133`，與 `test-report.md:31`、`record.md` 相同 |
| 9.6 節 6 段日誌逐字比對 | **通過** | 17627-17632、18540-18550、18608-18617、18748-18753、18920-18943、19066-19092 共 6 段，`diff` 全部相同 |
| 機密外洩掃描 | **通過**（0 命中） | 見下方說明 |
| 評測規則過去有沒有被改過 | **仍無法驗證** | `backend/` 仍未納入 git，無從比對歷史版本 |
| 資料庫裡的 NVIDIA 金鑰是否有效 | **已驗證有效**（但來源與紀錄不符，見 N3） | pytest 用這把金鑰即時讀取 NVIDIA 模型清單，回 200 |

**截圖三方比對：**

| 截圖 | 畫面 | 資料庫／日誌 |
|---|---|---|
| local | 沒有錯誤橫幅；本機 5 個模型；qwen2.5:3b 使用中；指標為「—」 | 日誌 `23d2135a` 回 200、`count=5`；資料庫本機有 5 個對話模型 |
| evaluated | 80%／80%／5.9 秒；write 未通過 | run 15：4/5，平均 5918 毫秒 |
| gemini-eval | 80%／80%／2.9 秒；recover 未通過；標示「未確認」與「已評測」 | run 16：4/5，平均 2866 毫秒 |
| invalid-key | Anthropic 尚未設定金鑰，顯示白話錯誤 | 日誌 `be606a37`：401 → 400 |

**機密掃描的範圍與結果：**

- 比對對象：`.env` 的 3 把 API 金鑰、`EMBEDDING_API`、加密主密鑰、資料庫密碼（含 `DATABASE_URL` 裡的密碼）；資料庫中 3 筆密文；資料庫中金鑰**解密後的 3 把明文**；另外還有 shell 環境中的 `NVIDIA_API_KEY`。長度夠的值另外比對前 16 碼與後 12 碼。
- 掃描範圍：`logs`（1 檔）、`docs`（92 檔）、`backend`（183 檔，不含 `.venv`）、`frontend/src`（50 檔）、`frontend/dist`、SPEC、`/tmp/rev9r2_*`、`data/reports`，以及資料庫的完整資料匯出（約 8.8 MB，`provider_credential` 另外處理）。
- **全部 0 命中。**

---

## 3. 新發現

**N1（不通過，fix (4) 引入）：中斷收尾後，部分結果被當成完整評測顯示**

- `evaluation.py:260-268` 只要「已完成題數大於 0、且沒有在執行」，就把 `evaluated` 設為 true，並且用**已完成的題數**當分母計算指標。
- `finalize_stale_eval_runs` 會讓只跑完 1 題的 run 11 變成「已結束」。
- 因此 14:35:46 到 14:39:58（run 16 開始前），gemini 的畫面會顯示 **100%／100%／1.8 秒**，卻沒有任何「只完成 1/5」的提示。前端 `ModelEvalPanel.tsx:108` 只有在評測進行中才會顯示題數進度。
- 這違反 SPEC 12.5「數字沒有被美化」。我是從程式推論出這個結果，那段期間沒有截圖可以印證。

**N2（不通過，測試衛生）：完整測試套件會改動正式資料庫**

- 測試直接使用正式資料庫，留下 `tool_call` +34 筆、`approval` +7 筆，並推進雲端模型的 `listed_at`（見第 0 節）。
- 開發者先前的測試執行也有同樣情形：`tool_call` 從 610 增加到 756。
- 另外，`test_stage9_models_eval.py:112` 會對正式資料庫呼叫 `finalize_stale_eval_runs`；如果當時真的有評測在跑，會被誤判為中斷而收尾。

**N3（不通過，輕微，紀錄不實）：REC-021 第 9 點對 NVIDIA 金鑰的說明與實情不符**

- 資料庫中的 NVIDIA 金鑰，等於 **shell 環境匯出的 `NVIDIA_API_KEY`**。設定讀取時 shell 環境優先於 `.env`。
- 這把金鑰**和 `.env` 的 `NVIDIA_API_KEY`、`EMBEDDING_API` 都不同**。REC-021 寫的「`.env` 兩把不同金鑰」並沒有解釋初審觀察到的現象。
- 這把金鑰出現在 `.env` 之外，也與 SPEC 3.2 第 4 條「金鑰只出現在 `.env`」不一致。我沒有查它是在哪個 shell 設定檔裡匯出的。

**小問題（不列為不通過）：**
- 更換金鑰成功時 `saved_at` 不會更新。
- 範圍清除的測試只測了空清單。
- 如果服務恰好在「建立資料之後、清除之前」中斷，這筆暫時資料不會被啟動收尾一併清掉（run 11 實際上沒有留下殘留）。

---

## 總結

**初審 8 項不通過：全部通過**

| 編號 | 項目 |
|---|---|
| (1) | 誠實揭露 |
| (2) | 無效金鑰不覆寫 |
| (3) | 評測只清除自己建立的資料 |
| (4) | 評測不會卡在進行中 |
| (5) | `listed_at` 更新 |
| (6) | 後端只回代碼 |
| (7) | 行數少於 300 |
| (8) | 定期查詢不記錄、上游錯誤要記錄 |

**初審 4 項無法驗證：3 項通過、1 項仍無法驗證**

- 通過：全套 pytest（41 passed）、停用按鈕的對比度、NVIDIA 金鑰有效性（有效，但來源見 N3）。
- 仍無法驗證：評測判定規則過去有沒有被修改過（`backend/` 沒有納入 git）。

**本次新增的不通過**
1. **N1**：中斷收尾後的部分評測被當成完整結果顯示（`evaluation.py:260-268`）。
2. **N2**：完整測試套件會改動正式資料庫（`tool_call` +34、`approval` +7、`listed_at` 推進）。
3. **N3**：REC-021 第 9 點的 NVIDIA 金鑰說明與實情不符（實際是 shell 環境變數）。另外 REC-021 第 7 點把 `test_stage5_mcp_approval.py` 的 183 行寫成 159 行。

產生的檔案都在 `/tmp`：快照 `/tmp/rev9r2_{before,after,final}.txt`、pytest 輸出 `/tmp/rev9r2_pytest.txt`、tsc／vite 輸出 `/tmp/rev9r2_{tsc,vite}.txt`、日誌片段比對 `/tmp/rev9r2_{rep,log}_1..6.txt`，以及對比度與機密掃描腳本。
