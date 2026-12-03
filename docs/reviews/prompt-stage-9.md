你是獨立的審查者（Claude Code / Opus）。請依 SPEC 第 3.2.2、4.5、4.8、7.7、7.8、7.9、8.2、8.9、9.4、10.4 與 12.5 節，獨立審查**第 9 步（「模型設定」畫面：金鑰、三家服務模型清單、切換、評測）**的全部實作與實測證據。

規則：
1. 只相信你自己看到或執行出來的結果，開發者的說明與報告都只是待查證的說法。
2. **絕對不可修改任何專案檔案、磁碟檔案或資料庫資料**（你僅有唯讀檢查權限，測試日誌／編譯產物一律導至 `/tmp/rev9_*`）。
3. **請把完整逐項檢查報告（含檔案與行號、你親自執行的指令與輸出）直接印在最終回覆文字（stdout）**。
4. 每一項明確給出「通過」、「不通過」或「無法驗證」並附依據；檢查 `.env` 金鑰是否外洩時絕對不可印出實際金鑰內容。

審查項目：
1. **金鑰加密與安全（SPEC 7.9、4.8）**：檢視 `backend/app/services/credentials.py`、`backend/app/api/models.py`。確認主密鑰缺失時儲存直接失敗（不改明文）、`GET /api/providers` 與任何回應不含金鑰、日誌與 `tool_call.arguments` 不含金鑰、移除使用中模型所屬服務的金鑰被拒（T21）。以 `.env` 中全部機密值（API 金鑰、加密主密鑰、資料庫密碼）對 `logs/app.log`、`docs/evidence/stage-9-app.log`、`docs/` 與 `backend/`、`frontend/src` 做比對，只回報命中數，不可印出內容。
2. **三家服務模型清單與切換（SPEC 7.7、7.8、11.2）**：檢視 `provider_fetch.py`、`model_listing.py`、`model_activation.py`。確認金鑰無效時回傳白話錯誤且不覆寫既有清單、只有能對話者標 `chat`、無法判斷工具呼叫時 `supports_tools` 為空且畫面標「未確認」、同一種類同時只有一個使用中模型（`uq_model_active_kind`）、影像特徵模型切換需先確認並補算全部樣本、補算期間辨識暫停。核對 `docs/open-questions.md` 的 `OQ-022`、`OQ-023`、`OQ-024` 是否與實際程式相符。
3. **評測（SPEC 9.4）**：檢視 `backend/eval/tasks/default_tasks.json`、`eval_tasks.py`、`evaluation.py`、`approval.py` 的自動拒絕。確認每類 1 題共 5 題、啟動時冪等載入 `eval_task`、評測時寫入型工具自動拒絕且不改動使用者資料、評測題目產生的暫時檢驗與候選被清除、判定規則為決定性且沒有為了讓數字好看而放寬。未評測模型回傳空結果、畫面顯示「—」而非預設數字。
4. **前端與設計規範（SPEC 8.2、8.9、`/tmp/mockup_pages/page_6.html` 若存在，否則以 SPEC 為準）**：檢視 `ModelsPage.tsx`、`ChatModelsPanel.tsx`、`ProviderKeySection.tsx`、`ModelEvalPanel.tsx`、`FeatureModelsPanel.tsx`、`useModelsPage.ts`、`useProviderKeyActions.ts`、`api/models.ts`、`i18n/models.ts`、`models.css`、`models-eval.css`、`tokens.css`。確認全部 `< 300` 行、無 `style=`、`tokens.css` 外無 `#hex`／`rgba()`、`.tsx` 與 `api/` 無中文字串、畫面不出現 API 路徑／JSON／英文錯誤訊息、金鑰輸入為密碼型且已儲存時只顯示圓點。所有後端 `.py` 亦須 `< 300` 行，`api/` 無直接 ORM 寫庫。
5. **實機截圖逐張檢視**：用 Read 檢視 `docs/evidence/screenshots/stage-9-*.png` 共 7 張，確認排版、文案與真實資料（評測數字需與資料庫相符）。
6. **自動化測試、建置與前後唯讀對帳**：
   - 先記錄 `sha256sum logs/app.log docs/evidence/stage-9-app.log`、`ls data/uploads | wc -l`、PostgreSQL 唯讀計數（`provider_credential`、`model`、`eval_task`、`eval_run`、`eval_result`、`sample_embedding_vitb14`、`class_prototype_vitb14`、`candidate`、`conversation`、`message`、`part_class(active)`、`sample_image`）。
   - 執行（導至 `/tmp/rev9_*`）：
     - `mkdir -p /tmp/rev9_logs && LOG_DIR=/tmp/rev9_logs PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=backend backend/.venv/bin/python -m pytest -p no:cacheprovider backend/tests/test_stage9_models_eval.py -v`
     - `./frontend/node_modules/.bin/tsc --noEmit -p frontend/tsconfig.json`
     - `npm --prefix frontend exec vite build -- frontend --outDir /tmp/rev9_dist --emptyOutDir`
   - 重跑後再次對帳，說明任何差異（該測試會暫時覆寫並還原金鑰密文，結束時計數應不變）。
7. **報告、雜湊、逐字比對與 `REC-020`**：核對 `docs/test-report.md` 頂部清單與第 9 節收錄 `stage-9-app.log`（SHA-256 `b67c55388b2f8cd5add458a7baae577f94ad3787acd3d01fc0857c1b5b4eef93`），並以報告中標示的 `sed -n` 指令取出日誌後與報告內程式碼區塊逐字 `diff`。核對 `eval_run`／`eval_result` 的數字與畫面一致。評估 `REC-020` 的「誠實揭露」是否與實情相符（前幾次失敗的腳本留下 eval_run 1–4 後已重置）。

最後請附「審查總結」，清楚列出所有「通過」、「不通過」與「無法驗證」的項目。
