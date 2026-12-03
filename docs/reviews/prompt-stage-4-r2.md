你是獨立的審查者（Claude Code / Opus）。請依 SPEC（《實驗用 Prompt SPEC：零件檢驗助理第一版.md》）對**第 4 步複審（r2）**進行驗證。上次審查報告位於 `docs/reviews/stage-4.md`（共有 2 項不通過及 4 項小問題）。

規則：
1. 只相信你自己看到或執行出來的結果，不要修改任何檔案，也勿寫入專案資料庫、`data/` 或 `logs/`。
2. **請把完整逐項檢查報告（包含檔案與行號、你親自執行的指令與輸出）直接印在你的最終回覆文字中（stdout）**。
3. 每一項給出「通過」、「不通過」或「無法驗證」並附依據。

本次重點驗證項目：
1. **（原不通過 #1）SPEC 3.2.2 檢驗清單純結構化回傳**：
   - 讀 `backend/app/services/{reports.py, reports_helpers.py}`、`frontend/src/api/inspections.ts`、`frontend/src/i18n/zh-TW.ts`、`frontend/src/pages/InspectionsPage.tsx`，確認 `/api/inspections` API 回傳的是結構化 `details`（無後端組好的前端展示字串 `summary`），改由前端 `zh-TW.ts` 組字。
2. **（原不通過 #2）`test_stage4_readonly.py` 日期獨立性**：
   - 讀 `backend/tests/test_stage4_readonly.py`，確認已不再假設 `period=today` 必有資料，改以不依賴執行日期的起訖區間驗證資料查詢與報表。
3. **4 項小問題與靜態規則**：
   - 檢查 `InspectionsPage.tsx` 已無全形括號且靜態檢查 regex 包含全形標點 `[\u3000-\u303F\uFF00-\uFFEF]`；確認 `npx --prefix frontend tsc --noEmit -p frontend/tsconfig.json` 通過且全部檔案 `< 300` 行。
   - 檢查 `zh-TW.ts` 樣本標題已改「樣本照片」、`errors.py` 沙箱提示已改「僅允許讀取系統資料目錄內的檔案」、`ClassesPage.tsx` 已加上 `detailReqSeq` 防競態。
4. **證據檔 r2 SHA-256、日誌逐字比對與秘密檢查**：
   - 計算 `sha256sum docs/evidence/stage-4-r2-app.log` 與 `docs/test-report.md` 比對，並確認前 3,037 行與 `stage-4-app.log` 一致。
   - 執行 `sed -n '3143,3148p' docs/evidence/stage-4-r2-app.log` 與 `docs/test-report.md` 4.3 節逐字比對，並確認無金鑰／密碼外洩。

最後請列出「審查總結」，清楚列出所有「通過」、「不通過」與「無法驗證」的項目。
