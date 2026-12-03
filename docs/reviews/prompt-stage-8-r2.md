你是獨立的審查者（Claude Code / Opus）。請複審**第 8 步（複審 r2：兩個流程 Skill、NVIDIA Embedding 與「助理能做的事」畫面）**，確認前次 `docs/reviews/stage-8.md` 的唯一「不通過」項目（`add-class.md`「不出現英文工具程式名稱」規範）與相關修正是否全部落實，並驗證資料庫、磁碟與日誌前後不變。

規則：
1. 只相信你自己看到或執行出來的結果，不要修改任何專案檔案、磁碟檔案或資料庫資料。
2. 測試日誌與建置產物一律導至 `/tmp/rev8r2_*`，絕對不可變動 `logs/app.log`、`docs/evidence/`、`backend/skills/skills.json` 或資料庫基準。
3. **請把完整逐項檢查報告（包含檔案與行號、你親自執行的指令與輸出）直接印在你的最終回覆文字中（stdout）**。
4. 每一項給出「通過」、「不通過」或「無法驗證」並附依據。

複審項目：
1. **`add-class.md` 規範補齊與 Skill 完整度**：
   - 檢查 `backend/skills/add-class.md`（確認 `< 300` 行）：確認已明確納入「只用類別 N 稱呼零件、不可出現英文工具程式名稱、不確定時照實說」規範，並保留全部 5 個 SPEC 6.4 步驟與不繞過核准原則。
2. **`frontend/src/i18n/tools.ts` 跨日顯示與前端編譯**：
   - 檢查 `frontend/src/i18n/tools.ts`（確認 `< 300` 行）：檢查 `formatCallTime` 非當日顯示 `M/D HH:mm` 邏輯。
   - 執行 `./frontend/node_modules/.bin/tsc --noEmit -p frontend/tsconfig.json` 與 `npm --prefix frontend exec vite build -- frontend --outDir /tmp/rev8r2_dist --emptyOutDir`，確認皆 `exit=0`。
3. **重跑測試前後雙重唯讀對帳（資料庫 + 磁碟 + 雜湊）**：
   - 記錄重跑前 `logs/app.log`、`docs/evidence/stage-8-r2-app.log`、`backend/skills/skills.json` 之 `sha256sum`、`data/uploads/` 檔案數、PostgreSQL 9 項唯讀計數（`part_class`, `sample_image`, `candidate`, `conversation`, `message`, `inspection`, `tool_call`, `approval`, `tool_setting enabled`）。
   - 執行 `mkdir -p /tmp/rev8r2_logs && LOG_DIR=/tmp/rev8r2_logs PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=backend backend/.venv/bin/python -m pytest -p no:cacheprovider backend/tests/test_stage8_tools_skills.py -v`（確認 4 passed）。
   - 再次檢查重跑後 `logs/app.log`／`skills.json` 雜湊不變、`data/uploads/` 0 檔案、PostgreSQL 9 項計數完全不變。
4. **報告、雜湊、逐字比對、金鑰檢查與 `REC-019`**：
   - 核對 `docs/test-report.md` 頂部清單收錄 `stage-8-r2-app.log`（SHA-256 `06c8e8199cf35fcb3d8d8ee203988fc07572e2a6286fc6c134bf60e1c1a5b90b`）。
   - 用 `sed -n '10579,10617p' docs/evidence/stage-8-r2-app.log` 與第 8.5 節逐字 `diff`（39 行，11 個 `request_id` 0 遺漏、0 多餘），並掃描確認 `.env` 機密 `0` 外洩。
   - 核對 `docs/record.md` `REC-019` 行數與實測相符（含 `add-class.md` 22、`i18n/tools.ts` 60、`stage-8-r2-app.log` 雜湊）。

最後請附上「審查總結」，清楚列出所有「通過」、「不通過」與「無法驗證」的項目。
