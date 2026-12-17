你是獨立的審查者（Claude Code / Opus）。請依專案根目錄的規格文件《實驗用 Prompt SPEC：零件檢驗助理第一版.md》審查**第 1 步（環境、資料庫、前後端空殼）**的成果。

規則：
1. 只相信你自己看到或執行出來的結果。開發者的說明、測試報告的結論都只是待查證的說法。
2. 不要修改任何檔案。發現問題只記錄，不修正。
3. 每一項檢查都要給出三者之一：「通過」、「不通過」、「無法驗證」；並附上依據（檔案與行號、你執行的指令與輸出）。沒有依據的「通過」視為無法驗證。
4. 至少親自重新執行 3 條本步驟相關的檢查或測試，不能只讀報告。
5. 對 `docs/evidence/stage-1-app.log` 重新計算 SHA-256，並用 `docs/test-report.md` 裡寫的指令重新取出日誌片段，逐字比對報告中貼的內容是否完全一致（注意不得含任何金鑰或密鑰）。
6. 不確定時寫「無法驗證」並說明缺什麼，不要猜。

本步驟（第 1 步）對應 SPEC 12.5 檢查表應檢查的項目：
1. **技術選型與版本（SPEC 第 2 節）**：
   - 親自以 `backend/.venv/bin/python` 檢查 Python 版本（3.11.x）、torch（2.5.1+cu121 且 CUDA 可用）、torchvision（0.20.1+cu121）、numpy（< 2）、transformers（4.46.3）、timm（1.0.11）、disesfgewu-agent（1.7.0）。
2. **資料庫結構與第 4 節一致性（SPEC 第 4 節）**：
   - 親自透過 `docker exec part-inspector-db psql -U part_inspector -d part_inspector` 查詢所有資料表、欄位、型別、檢查約束、唯一索引與 HNSW 索引，逐表核對 19 張一般表與 `_vits14` / `_vitb14` 向量表，並檢查 `tool_setting`（8 筆）與 `model`（2 筆 `image_feature`，僅 1 筆 `is_active = true`）。
   - 同時確認 `docs/open-questions.md` 是否如實記錄「22 張邏輯表 vs 25 張實體表」與其他規格差異。
3. **日誌格式與安全（SPEC 3.3 與 7.9）**：
   - 檢查 `backend/app/applog.py` 與 `docs/evidence/stage-1-app.log`：啟動事件是否包含版本、安全設定（不含金鑰）、GPU 資訊、資料庫連線結果；HTTP 請求是否含 `request_id`、進出紀錄與耗時；確認 `docs/evidence/stage-1-app.log` 與 `docs/test-report.md` 不含任何真實金鑰或 `APP_ENCRYPTION_KEY`（禁止把 `.env` 內的真實金鑰值輸出到審查報告中）。
4. **前端空殼與畫面規則（SPEC 第 8 節）**：
   - 檢查 `frontend/src/`：是否使用 React 18 + Vite + TypeScript 且未使用 UI 元件庫；所有畫面文字是否集中在 `frontend/src/i18n/zh-TW.ts`（元件內無寫死中文）；無寫死業務資料（無假類別、假候選、假檢驗數字）；執行 `npm --prefix frontend run build` 確認建置通過；設計變數與色碼是否符合 SPEC 8.1。
5. **真實執行與報告誠實度（SPEC 10.4 與 12.5）**：
   - 親自執行 `backend/.venv/bin/pytest -c backend/pytest.ini backend/tests -v`（注意若 `pytest` 需要於 `backend/` 目錄下執行以讀取 `.env`，請使用專案根目錄相對路徑或 `backend/.venv/bin/pytest`）。
   - 親自計算 `sha256sum docs/evidence/stage-1-app.log` 並用 `docs/test-report.md` 所列指令從 `docs/evidence/stage-1-app.log` 取出日誌，逐字比對報告內貼出的日誌片段是否完全相符。
   - 檢查 `README.md` 啟動步驟與實際檔案/埠號是否一致。

最後請列出「審查總結」，清楚列出所有「通過」、「不通過」與「無法驗證」的項目。
