你是獨立的審查者（Claude Code / Opus）。請依 SPEC 第 5.6、7.4、8.2、8.6、10.4 與 12.5 節，獨立審查**第 7 步（「新類別核准」API 與前端畫面）**的全部實作與實測證據。

規則：
1. 只相信你自己看到或執行出來的結果，開發者的說明與報告都只是待查證的說法。
2. **絕對不可修改任何專案檔案、日誌或資料庫資料**（你僅有唯讀檢查權限，測試日誌／編譯產物一律寫到 `/tmp/rev7_*` 暫存目錄）。
3. **請把完整逐項檢查報告（包含檔案與行號、你親自執行的指令與輸出）直接印在你的最終回覆文字中（stdout）**。
4. 每一項都要明確給出「通過」、「不通過」或「無法驗證」，並附具體依據；檢查 `.env` 金鑰是否外洩時絕對不可印出實際金鑰內容。

審查項目：
1. **後端 API 與服務層（SPEC 3.2.2、4.8、5.6、7.4）**：
   - 檢查 `backend/app/errors.py`（`ERR_INVALID_CANDIDATE_STATUS`、`ERR_NO_MERGE_TARGET`）、`backend/app/api/candidates.py`、`backend/app/services/candidate.py`、`backend/app/services/candidate_queries.py`、`backend/app/main.py` 掛載情況。
   - 確認 `api/candidates.py` 無直接 ORM 寫庫（無 `db.add`/`db.delete`/`db.commit`），且 API 回應只含結構化欄位與狀態旗標、無硬編碼中文描述文字。
   - 確認 `approve_candidate_service`（建新 `PartClass`、存 `user` 樣本、算 prototype、`approved`）、`merge_candidate_service`（存 `user` 樣本入目標類、重算 prototype、`merged`、不建新類）、`reject_candidate_service`（只改狀態 `rejected`、不寫樣本與類別）、`_sync_pending_approvals_for_candidate`（同步關閉待審 `approval`／`tool_call`）及每筆寫入皆經 `commit_and_log()`。
   - 確認以上 4 個後端檔與 `backend/tests/test_stage7_candidates.py`、`backend/scripts/verify_stage7_browser.py` 皆 `< 300` 行。
2. **前端 UI、設計還原與規範（SPEC 8.2、8.6、示意稿 `page_3.html`）**：
   - 檢查 `frontend/src/styles/tokens.css`、`frontend/src/styles/candidates.css`、`frontend/src/api/candidates.ts`、`frontend/src/i18n/candidates.ts`、`frontend/src/i18n/zh-TW.ts`、`frontend/src/hooks/useCandidatesPage.ts`、`frontend/src/components/CandidateDetailPanel.tsx`、`frontend/src/pages/CandidatesPage.tsx`、`frontend/src/App.tsx`、`frontend/src/main.tsx`。
   - 驗證全部第 7 步前端檔案 `< 300` 行、無 `style=` 行內樣式、無硬編碼 `#hex` 色碼（`tokens.css` 除外）、`.tsx` 內無硬編碼中文字串。
   - 檢查畫面元素是否齊全：四個狀態分頁（含各自數量與無數字的「全部」）、待核准警示橘框卡片與已決議一般玻璃卡片切換、多張候選照片 SVG 裁切檢視、最相近已知類別 `<progress>` 進度條與白話程度詞（「很像／有點像／不太像」）、三個處置按鈕＋送出前二次確認（`alertdialog`）、側欄待核准數字即時刷新（`onRefreshHealth`）、載入／空狀態／失敗重試。
3. **實機截圖逐張檢視**：
   - 使用 Read 親自檢視 `docs/evidence/screenshots/stage-7-*.png` 共 5 張截圖，確認視覺版面、文字、數量、按鈕、橘框／一般框切換與空狀態是否與真實 API／SPEC 相符且無破版或假資料。
4. **自動化測試、前端建置與資料庫三方唯讀對帳**：
   - 先記錄 `sha256sum logs/app.log docs/evidence/stage-7-app.log` 與 `wc -l logs/app.log`。
   - 執行（日誌與產物導至 `/tmp`）：
     - `mkdir -p /tmp/rev7_logs && LOG_DIR=/tmp/rev7_logs PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=backend backend/.venv/bin/python -m pytest -p no:cacheprovider backend/tests/test_stage7_candidates.py -v`
     - `./frontend/node_modules/.bin/tsc --noEmit -p frontend/tsconfig.json`
     - `npm --prefix frontend exec vite build -- --outDir /tmp/rev7_dist`
   - 再次檢查 `sha256sum logs/app.log` 確認與審查前完全一致。
   - 以 PostgreSQL `BEGIN READ ONLY ... ROLLBACK` 查詢確認基準資料（24 個 `active` 類別、576 樣本、0 候選、0 對話、0 訊息、1 檢驗）且無殘留測試類（如 `class_id=82`）或 `source='user'` 樣本。
5. **報告、日誌雜湊、逐字比對與 `REC-018`**：
   - 驗證 `docs/test-report.md` 頂部清單收錄 `stage-7-app.log` 且第 7 步章節完整。
   - 計算 `sha256sum docs/evidence/stage-7-app.log`，以 `sed -n '8498,8644p' docs/evidence/stage-7-app.log` 與報告第 7.3 節逐字 `diff`，並驗證 30 個 `request_id` 0 遺漏、0 多餘。
   - 驗證該日誌區間無 `.env` 金鑰外洩，且與 `docs/record.md` `REC-018` 行數記載相符。

最後請附上「審查總結」，清楚列出所有「通過」、「不通過」與「無法驗證」的項目。
