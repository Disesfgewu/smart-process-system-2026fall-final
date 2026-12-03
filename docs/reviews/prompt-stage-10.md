你是獨立的資深程式碼與系統審查員（使用 Claude Opus）。請依專案 `實驗用 Prompt SPEC：零件檢驗助理第一版.md`（特別是第 0.3、3.2、4.8、7.2、7.3、8.3、10、11.1 節及第 12 節審查規範），獨立審查 **第 10 步：刪除規則、T1–T21 全量驗收與乾淨啟動驗證** 的完整實作與證據，**不要相信文件單方面宣稱，請親自用工具讀取檔案、驗證日誌、執行唯讀檢查**。

## 請依序獨立查核以下面向
1. **樣本刪除與最後一張保護（SPEC 4.8、T18／T19）**：
   - 讀取 `backend/app/services/sample_ops.py`、`backend/app/api/classes.py`、`backend/tests/test_stage10_delete.py`、`frontend/src/api/classes.ts`、`frontend/src/components/ClassDetailCard.tsx`、`frontend/src/pages/ClassesPage.tsx`、`frontend/src/i18n/zh-TW.ts`、`frontend/src/styles/pages.css`。
   - 查核刪除樣本時是否：(a) 剩餘 `<= 1` 張時拒絕並回 409 `ERR_LAST_SAMPLE_CANNOT_DELETE`；(b) 從所有 `VECTOR_TABLES_BY_MODEL` 移除該樣本向量；(c) 僅刪除 `source == "user"` 的樣本 PNG 而不誤刪 `dataset` 原始資料；(d) 為所有仍有樣本的模型重算類別原型與門檻（退回 1 張為 `0.75`）；(e) 前端具二次確認、最後一張隱藏刪除鈕與清楚提示。
   - 檢查刪除規則是否未對 MCP 暴露（`backend/app/agent/mcp_server.py` 僅 8 個 SPEC 工具）。
2. **SSE `QueuePool` 連線釋放修復（`backend/app/api/chat.py`）**：
   - 檢查 `/api/conversations/{id}/events` 是否已移除長時間佔用連線池的 `Depends(get_db)`，改以短生命週期 session 檢查存在性後才進入 `StreamingResponse`，並於 keepalive 檢查 `request.is_disconnected()`。
3. **重啟前後全量 T1–T21 證據與三方一致查證**：
   - 檢查 `docs/test-report.md` 第 10 節、`docs/evidence/stage-10-app.log`、`docs/evidence/screenshots/t01.png`～`t21.png`，用指令驗證每個引用之行號區間、`request_id` 與 SHA-256 `99b8c293ae9326563365f689943157609ff661b38292f3c3681a379f3b08305e` 是否完全吻合。
   - 查核 T14 真實重啟日誌（`[shutdown]` -> `[startup versions_and_config]` -> `service.catalog.detail` class 144 -> T21 `DELETE /api/providers/google/key` 409）。
   - 檢查 `OQ-025` 與 `REC-023` 是否誠實揭露尺度落差（`000001` vs `000029`）、OWL-ViT `raw_count=0` 與 T5 重複樣本 LOO 門檻現象，無隱匿或造假。
   - 檢查資料庫目前唯讀狀態是否恢復乾淨基準（24 類、576 樣本、1 檢驗、0 候選、0 對話、0 上傳檔）。
4. **乾淨啟動文件與規範合規檢查**：
   - 檢查 `README.md` 啟動步驟、埠號（28432/28401/28402/11434）與健康檢查指令是否一致且可執行。
   - 檢查全專案 `.py` / `.ts` / `.tsx` / `.css` 行數 `< 300`、分層隔離、`frontend/src` 無 inline style / 違規色碼 / 違規硬編碼中文、以及全專案／日誌無金鑰洩漏（嚴禁印出任何 `.env` 金鑰值）。

## 輸出格式（SPEC 12.2）
請用繁體中文條列輸出，必須包含四個明確段落：
1. **通過項目**：具體列出檢查過的檔案、行數、測試與日誌實測事實。
2. **不通過項目**：任何規格不符、邏輯錯誤、證據不一致、測試遺漏或規範違規（若全部符合，明確寫「無」）。
3. **修改建議**：對應每個不通過項目提出明確修法；若無則列可選改善建議。
4. **結論**：最後明確寫出「通過」或「不通過」（僅當「不通過項目」為「無」時才寫「通過」）。
