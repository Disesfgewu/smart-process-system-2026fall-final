請作為獨立審查員（read-only 模式），依據專案規格書 `實驗用 Prompt SPEC：零件檢驗助理第一版.md`（尤其是第 0.2、0.3、4.8、5、6、7、8、10、11.1 步驟 10 與第 12 節）對本專案進行 **第 10 步流程測試與乾淨啟動（複審 r2）** 的嚴格獨立審查，並明確給出 `通過` 或 `不通過`（如有缺失請具體逐條列出檔案路徑、行號與實證）。

請直接閱讀並查核以下檔案與證據（不可僅憑報告摘要採信，請自行執行唯讀檢查與核對）：

### 1. 前次初審（`docs/reviews/stage-10.md`）B1–B6 修正對應檢查
1. **B1（T16 範例尋物）**：
   - 請核對 `docs/test-report.md` 階段 10 r2 的 `T16` 段落、`docs/open-questions.md`（`OQ-026`）、`docs/evidence/screenshots/t16.png` 以及 `docs/evidence/stage-10-r2-app.log` 中 `T16` 的原文日誌（`find_mode='class', class_id=30, matched_count=1`），同時核對 `000006/rgb/000002.png` 類別 33 因 `0.446 < 0.634` 未命中之誠實紀錄。
2. **B2（T5 重複樣本 LOO 門檻夾限）**：
   - 請檢查 `backend/app/vision/classify.py` 中 `MAX_LOO_THRESHOLD = 0.90` 的實作，以及 `docs/test-report.md` `T5`、`docs/evidence/screenshots/t05.png`、`docs/evidence/stage-10-r2-app.log` 與 PostgreSQL 查證是否證實類別 `155` 原型門檻為 `0.9000` 且相鄰視角 `000002/rgb/000001.png` 成功判為 `decision='known'`（藍框 `155`，`sim=0.9885`）。
3. **B3（日誌原文不截斷、`（省略 N 行）` 顯式標示）**：
   - 請檢查 `docs/test-report.md` 第 10 節（lines 2575 起）是否已完全移除 `...}}` 等任何斷行／截斷寫法；請以程式或 `grep` 逐行比對報告中的所有日誌區塊是否與 `docs/evidence/stage-10-r2-app.log` 100% 字元一致，且省略雜訊時必有 `（省略 N 行）`。
4. **B4（T1–T21 可重現 `grep -F` 指令與 PostgreSQL 實證）**：
   - 請核對 `docs/test-report.md` 10.3 與 10.4 是否逐條涵蓋 T1 至 T21（含全部 21 條截圖路徑 `docs/evidence/screenshots/t01.png`..`t21.png`、`t13_models.png`、`t14_classes.png`）、可重現的 `grep -F '| <rid> |' docs/evidence/stage-10-r2-app.log` 指令與唯讀 PostgreSQL SQL＋回傳列。
5. **B5（T1 筆誤勘誤）**：
   - 請核對 `docs/test-report.md` T1 表格與明細是否已更正為 `obj 29 -> 48`（無 `obj 25->48`）。
6. **B6（擴充 `backend/tests/test_stage10_delete.py`）**：
   - 請閱讀 `backend/tests/test_stage10_delete.py`（共 4 項測試函式），確認其覆蓋：全 `VECTOR_TABLES_BY_MODEL`（`dinov2_vits14` + `dinov2_vitb14`）向量刪除、殘留原型清除、單張門檻重算 `0.75`、`source='dataset'` 保留磁碟檔案、`MAX_LOO_THRESHOLD = 0.90`、最後一張 409、MCP 未暴露刪除工具、T20 對話刪除稽核保留，以及 T21 409。

### 2. 加值強化、程式碼規範、安全與文件一致性檢查
- 檢查 `backend/app/services/sample_ops.py`（`with_for_update()` 與殘留原型清理）、`backend/app/services/chat.py`（`ensure_conversation_exists_service`）與 `backend/app/api/chat.py`（SSE `/events` 短生命週期 session + `request.is_disconnected()`）。
- 檢查所有 `backend/app/**/*.py` 與 `frontend/src/**/*.{ts,tsx,css}` 單檔行數皆 `< 300` 行。
- 檢查 `docs/evidence/stage-10-r2-app.log` SHA-256（`ddfa7d38182061cf71d398b418b9aa15623e2f6a55bb0bfe53999665dfbb7047`，`7,243` 行）與 `.env` 機密無洩漏。
- 檢查 `README.md`、`docs/open-questions.md`（`OQ-025` 更新、`OQ-026` 新增）與 `docs/record.md`（`REC-024`）。
- 確認最後 45/45 `pytest`（可視需要於唯讀審查中自行執行或查核結果，但切勿留下任何資料庫髒資料；注意 `.env` 與現有資料庫已還原為乾淨 24 類基準，如需執行請確保測試結束後快照與執行前完全一致，或只執行不改庫之檢查與程式碼審查）。

### 3. 輸出要求
請以繁體中文輸出完整審查報告，包含：
1. 審查範圍與實際檢查之檔案／指令／證據
2. B1–B6 逐項複審判定與實證
3. SPEC 第 10、11.1、4.8 節及工程規則檢查表
4. 發現之問題清單（如有，請分類為「不通過（Blocking）」與「建議事項（Non-blocking）」）
5. 最終審查結論：明確寫出 `結論：通過` 或 `結論：不通過`
