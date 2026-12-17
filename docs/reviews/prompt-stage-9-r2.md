你是獨立審查員（只讀不改），依 `實驗用 Prompt SPEC：零件檢驗助理第一版.md` 第 12 節對「第 9 步：模型設定（複審 r2）」做最嚴格的獨立審查。不可修改任何專案檔案（也不得寫入正式 `logs/`、`data/`、`frontend/dist/` 或資料庫；若要跑 pytest / vite build，請輸出到 `/tmp/rev9r2_*` 並在前後做唯讀資料庫與雜湊對帳）。

請先讀取 `docs/reviews/stage-9.md`，逐項確認初審列出的 **8 項「不通過」與 4 項「無法驗證」** 是否全部確實修復，並針對新改動做完整查核：

1. **對照初審 8 項不通過逐一驗證**：
   - **(1) REC-020 與 `test-report.md` 誠實揭露**：核對 `docs/record.md`（`REC-020`、`REC-021`）與 `docs/test-report.md` 第 9.2／9.6 節是否如實列出 `stage-9-app.log` 之 `eval_run 1–6` 完整成績（含 `run 1–4` 成績與失敗原因、應用程式外 SQL 清除無日誌）與 `stage-9-r2-app.log` 之 `run 10/11/12/15/16`（含 `4/5`、`1/5` 中斷），未隱匿或美化。
   - **(2) 無效金鑰「更換金鑰」不覆寫可用金鑰**：讀 `backend/app/services/credentials.py`、`provider_fetch.py`、`frontend/src/hooks/useProviderKeyActions.ts` 與實際 test / E2E log（`4d88c734`）：確認先檢查主密鑰 `_get_fernet()` 再驗金鑰，失敗時不覆寫 DB 既有可用密文與清單。
   - **(3) 評測清除範圍僅限本次建立 ID**：讀 `tool_audit.py`、`inspection.py`、`inspection_classify.py`、`eval_tasks.py`、`evaluation.py`，確認改為追蹤 `created_inspection_ids` / `created_candidate_ids`，不再以 `id > max` 誤刪並行使用者資料。
   - **(4) 評測中斷／出錯不卡在「進行中」**：檢查 `_run_eval_suite` 的 `except Exception` + `finally:` 強制填入 `finished_at`，以及 `finalize_stale_eval_runs` 於 `main.py` 啟動時收尾殘留未結束之 `EvalRun`（核對 `17628-17629` 日誌與測試）。
   - **(5) `listed_at` 更新**：檢查 `model_listing.py` 更新機制與資料庫實況（雲端各家與本機 5 個 Ollama chat 模型之 `listed_at`）。
   - **(6) 後端不回傳中文畫面文字（SPEC 3.2.2）**：檢查 `model_listing.py`、`model_activation.py`、`api/models.py` 及前端 `i18n/models.ts`、`FeatureModelsPanel.tsx`，確認後端僅回 `unavailable_code`、`error_code`，且不含 `source_label`／`unavailable_reason`。
   - **(7) 檔案行數 < 300**：檢查整個 `backend/app/**/*.py`、`backend/tests/**/*.py`（含拆分後之 `test_stage5_mcp.py` 與 `test_stage5_mcp_approval.py`）與 `frontend/src/**/*.{ts,tsx,css}`，全部必須 `< 300` 行。
   - **(8) 輪詢靜音與上游錯誤日誌（SPEC 3.3 #7, #8）**：檢查 `main.py` `_is_poll_request` 與 `frontend/src/api/models.ts`、`hooks/useModelsPage.ts`（`?poll=1` 不寫入 `logs/app.log`），以及 `provider_fetch.py` 失敗時記錄 `provider.fetch.error`（含原始狀態碼／預覽，且零金鑰外洩）。

2. **補齊初審「無法驗證」與完整實測核對**：
   - 在前後唯讀快照下執行 **完整測試套件**：
     `mkdir -p /tmp/rev9r2_logs && LOG_DIR=/tmp/rev9r2_logs PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=backend backend/.venv/bin/python -m pytest -p no:cacheprovider backend/tests/ -v`
     並檢查 `_assert_no_secrets_leaked` 是否真的掃描 `LOG_DIR`、測試是否驗證密文與模型筆數不變。
   - 執行 `./frontend/node_modules/.bin/tsc --noEmit -p frontend/tsconfig.json` 與 `npm --prefix frontend exec vite build -- frontend --outDir /tmp/rev9r2_dist --emptyOutDir`。
   - 實查 CSS 與截圖：檢查 `frontend/src/styles/models-eval.css` 對 `.models-item-btn-active:disabled` 與 `.models-btn-using:disabled` 的 `opacity: 1` 設定，並計算前景色與背景色的實際對比度是否 `>= 4.5:1`；讀取 `docs/evidence/screenshots/stage-9-{local,invalid-key,cloud-models,evaluated,gemini-eval}.png` 與資料庫實況、`logs/app.log` 三方比對（特別核對 `local` 無錯誤橫幅、`evaluated=80%/80%/5.9s`、`gemini-eval=80%/80%/2.9s`）。
   - 計算 `docs/evidence/stage-9-r2-app.log` 與 `logs/app.log` 的 `sha256sum`，並對 `docs/test-report.md` 9.6 節的 6 段 `sed -n` 日誌片段逐字 `diff` 核對。
   - 全檔與資料庫對 `.env` 全數機密字串及解密後三把金鑰做外洩掃描（必須 0 命中）。

請輸出繁體中文報告，對每個檢查項目明確標示「通過」、「不通過」或「無法驗證」，附上檔案路徑、行號、真實輸出或資料庫數字依據。
