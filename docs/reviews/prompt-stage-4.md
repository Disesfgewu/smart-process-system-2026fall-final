你是獨立的審查者（Claude Code / Opus）。請依專案根目錄的規格文件《實驗用 Prompt SPEC：零件檢驗助理第一版.md》審查**第 4 步（唯讀 API 與「零件類別」「檢驗紀錄」兩個前端畫面）**的成果。

規則：
1. 只相信你自己看到或執行出來的結果，不要修改任何檔案。
2. **請把完整逐項檢查報告（包含檔案與行號、你親自執行的指令與輸出）直接印在你的最終回覆文字中（stdout）**，不要只寫在外部計畫檔。
3. 每一項給出「通過」、「不通過」或「無法驗證」並附依據。
4. 至少親自執行 3 條本步驟相關的檢查或唯讀測試；計算 `docs/evidence/stage-4-app.log` 的 SHA-256，並用 `docs/test-report.md` 寫的 `sed` 指令取出日誌片段逐字比對（注意：請勿寫入專案資料庫、`data/` 或 `logs/`）。

本步驟檢查項目（對照 SPEC 3.2、3.3、7.1、7.3、7.5、8.1–8.3、8.5、8.7、10.4、12.5）：
1. **程式結構、行數與樣式／i18n 規範（SPEC 3.2、8.1、8.2）**：
   - 檢查 `backend/app/api/{classes,inspections}.py` 與 `backend/app/services/{catalog,reports,reports_helpers}.py` 行數是否全數 `< 300` 行，且路由僅驗證參數並呼叫共用 `services/` 函式。
   - 檢查 `frontend/src/styles/{tokens,pages,inspections}.css`、`frontend/src/i18n/zh-TW.ts`、`frontend/src/api/{classes,inspections}.ts`、`frontend/src/components/{ClassDetailCard,ShortagesCard}.tsx`、`frontend/src/pages/{ClassesPage,InspectionsPage}.tsx` 行數是否全數 `< 300` 行。
   - 檢查 `tokens.css` 是否僅含 `:root` 變數，且 `tokens.css` 以外的所有前端 `.ts/.tsx/.css` 檔案無任何寫死色碼（`#hex`/`rgb`/`rgba`）；所有 `.tsx` 檔案無 `style=` inline style、無寫死中文字串、無固定業務清單或示意數字，且畫面上無 API 路徑／資料表名／資料集代號／英文錯誤訊息。
   - 執行唯讀檢查 `npx --prefix frontend tsc --noEmit`（不寫入 `dist/`，或檢查 TypeScript 型別無誤）與靜態檢查指令。
2. **兩個畫面區域與 UX 規格核對（SPEC 8.2、8.5、8.7 及示意稿 `零件檢驗助理 前端示意稿.html`）**：
   - 讀 `ClassesPage.tsx`＋`ClassDetailCard.tsx`：核對 4 個摘要數字卡（已建立類別、樣本照片、新類別待核准、容易混淆的組合）、左側類別清單格與固定說明句（「類別只有編號，沒有名稱。編號不會重複使用。」）、右側大圖、樣本照片格、引導連結至問助理、容易混淆類別（長條＋文字標籤）、載入／無資料／失敗重試三種狀態。
   - 讀 `InspectionsPage.tsx`＋`ShortagesCard.tsx`：核對標題列期間切換（今天、本週、本月）＋「下載報表」、4 個摘要數字卡、左側檢驗表格（時間、工單、結果標籤、白話說明＋分頁）、右側最常短少類別（長條、次數、連結至問助理）、三種狀態與無紀錄下載錯誤處理。
3. **API 功能、錯誤碼與 `/api/files` 沙箱安全（SPEC 7.1、7.3、7.5）**：
   - 讀 `catalog.py`、`reports.py`、`reports_helpers.py`，確認 `resolve_safe_data_file` 阻擋空路徑、`..`、絕對路徑及符號連結跳出 `data/`；確認無紀錄下載報表回傳 404 `no_inspections_in_range`、查無類別回傳 404、非法期間回傳 400。
   - 可在 `/tmp` 下以唯讀 `TestClient`（禁寫日誌與刪除臨時報表或僅測唯讀端點）或讀 `test_stage4_readonly.py` 驗證端點行為。
4. **實機執行、資料庫與日誌三方一致及 SHA-256（SPEC 10.4）**：
   - 計算 `sha256sum docs/evidence/stage-4-app.log` 與 `docs/test-report.md` 比對。
   - 執行 `sed -n '3012,3037p' docs/evidence/stage-4-app.log` 與 `docs/test-report.md` 4.2 節日誌片段逐字比對（確認未改字）。
   - 親自以 `docker exec part-inspector-db psql -U part_inspector -d part_inspector` 查詢 `part_class`、`sample_image`、`candidate`、`inspection`，並檢查 `data/reports/inspection_report_today_20261203_004023.csv` 內容，核對與報告 4.1 節實機回傳及日誌一致；檢查日誌無任何明文金鑰或密碼。

最後請列出「審查總結」，清楚列出所有「通過」、「不通過」與「無法驗證」的項目。
