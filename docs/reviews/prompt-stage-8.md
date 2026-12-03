你是獨立的審查者（Claude Code / Opus）。請依 SPEC 第 3.2.2、6.4、7.6、8.2、8.8、10.4 與 12.5 節，獨立審查**第 8 步（兩個流程 Skill、NVIDIA Embedding 串接與「助理能做的事」畫面）**的全部實作與實測證據。

規則：
1. 只相信你自己看到或執行出來的結果，開發者的說明與報告都只是待查證的說法。
2. **絕對不可修改任何專案檔案、磁碟檔案或資料庫資料**（你僅有唯讀檢查權限，測試日誌／編譯產物一律導至 `/tmp/rev8_*`）。
3. **請把完整逐項檢查報告（包含檔案與行號、你親自執行的指令與輸出）直接印在你的最終回覆文字中（stdout）**。
4. 每一項都要明確給出「通過」、「不通過」或「無法驗證」並附依據；檢查 `.env` 金鑰是否外洩時絕對不可印出實際金鑰內容。

審查項目：
1. **兩個 Skill、`skills.json`、`AgentClient` 與 NVIDIA Embedding（SPEC 6.4）**：
   - 檢查 `backend/skills/scene-inspection.md`、`backend/skills/add-class.md`、`backend/skills/skills.json`、`backend/skills/skills_empty.json` 與 `backend/app/agent/client.py`（`with_skills` 參數、`ensure_embedding_env()`、`matched_skills` 日誌）。
   - 確認兩個 Skill 皆含 SPEC 6.4 規定的 5 個步驟與「不繞過核准／不出現英文工具名」規範，且 `skills.json` 已快取 `nvidia/nemotron-3.5-embed-1b` 向量。
2. **後端 API 與服務層（SPEC 3.2.2、7.6）**：
   - 檢查 `backend/app/errors.py`（`ERR_INVALID_TOOL_CALL_STATUS`）、`backend/app/services/tools_mgmt.py`、`backend/app/api/tools.py`、`backend/app/main.py` 掛載情況。
   - 確認 `api/tools.py` 無直接 ORM 寫庫（無 `db.add`/`db.delete`/`db.commit`），`toggle_tool_service` 透過 `commit_and_log()` 寫庫並記日誌，`list_tool_calls_api_service` 不回傳敏感參數或金鑰。
   - 確認第 8 步後端與腳本／測試檔（含 `test_stage8_tools_skills.py`、`verify_stage8_browser.py`）皆 `< 300` 行。
3. **前端 UI、設計還原與規範（SPEC 8.2、8.8、示意稿 `page_5.html`）**：
   - 檢查 `tokens.css`、`tools.css`、`api/tools.ts`、`i18n/tools.ts`、`i18n/zh-TW.ts`、`ToolActionsPanel.tsx`、`RecentFailuresPanel.tsx`、`SkillsWorkflowPanel.tsx`、`ToolsPage.tsx`、`main.tsx`。
   - 確認全部 `< 300` 行、無 `style=` 行內樣式、無 `#hex` 色碼（`tokens.css` 外）、`.tsx` 內無中文字串，且畫面完全不出現 8 個工具的英文程式名稱（如 `locate_parts`、`propose_class` 等）。
   - 確認左欄 8 個動作＋寫入橘框與標籤＋二次確認切換（`alertdialog`）、右欄最近失敗與處理（紅色原因、綠色處理）、下方「做事流程」2 張 5 步卡片，以及載入／空狀態／失敗重試皆齊備。
4. **實機截圖逐張檢視**：
   - 使用 Read 親自檢視 `docs/evidence/screenshots/stage-8-*.png` 共 3 張截圖，確認畫面排版、文案、確認對話框、停用狀態與真實資料呈現。
5. **自動化測試、前端建置與資料庫／磁碟前後唯讀對帳**：
   - 記錄重跑前 `logs/app.log` 與 `docs/evidence/stage-8-app.log` 之 `sha256sum`、`data/uploads/` 檔案數、PostgreSQL 9 項唯讀計數（含 `tool_setting` 8 項皆 `enabled=true`、`tool_calls`、`approvals`）。
   - 執行（日誌與產物導至 `/tmp/rev8_*`）：
     - `mkdir -p /tmp/rev8_logs && LOG_DIR=/tmp/rev8_logs PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=backend backend/.venv/bin/python -m pytest -p no:cacheprovider backend/tests/test_stage8_tools_skills.py -v`
     - `./frontend/node_modules/.bin/tsc --noEmit -p frontend/tsconfig.json`
     - `npm --prefix frontend exec vite build -- frontend --outDir /tmp/rev8_dist --emptyOutDir`
   - 再次確認重跑後 `logs/app.log` 雜湊不變、`data/uploads/` 0 檔案、PostgreSQL 9 項計數完全不變。
6. **報告、雜湊、逐字比對與 `REC-019`**：
   - 核對 `docs/test-report.md` 頂部清單收錄 `stage-8-app.log`（SHA-256 `f8a3493c0948d94bda485808c39319afb0925f58e40e92548034b31c7419d911`）。
   - 用 `sed -n '9929,10001p' docs/evidence/stage-8-app.log` 與第 8.3 節逐字 `diff`（73 行，23 個 `request_id` 0 遺漏、0 多餘），並掃描確認 `.env` 全數機密值在日誌／報告／紀錄／程式碼皆 `0` 外洩。
   - 核對 `docs/record.md` `REC-019` 行數與實測相符。

最後請附上「審查總結」，清楚列出所有「通過」、「不通過」與「無法驗證」的項目。
