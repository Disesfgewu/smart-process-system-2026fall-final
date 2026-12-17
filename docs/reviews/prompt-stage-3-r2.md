你是獨立的審查者（Claude Code / Opus）。請依 SPEC（《實驗用 Prompt SPEC：零件檢驗助理第一版.md》）對**第 3 步複審（r2）**進行驗證。上次審查報告位於 `docs/reviews/stage-3.md`（共有 1 項不通過 `5-4` 與數項附註）。

規則：
1. 只相信你自己看到或執行出來的結果，不要修改任何檔案。
2. **請把完整逐項檢查報告（包含檔案與行號、你親自執行的指令與輸出）直接印在你的最終回覆文字中（stdout）**。
3. 每一項給出「通過」、「不通過」或「無法驗證」並附依據。

本次重點驗證項目：
1. **（原不通過 `5-4`）日誌省略標示與行數正確性（SPEC 10.4 規則 2）**：
   - 重新比對 `docs/test-report.md` 3.3 節中的 5 段 `sed` 指令與對應日誌片段：
     - `sed -n '1009p' docs/evidence/stage-3-app.log`
     - `sed -n '1013,1014p' docs/evidence/stage-3-app.log`
     - `sed -n '1150,1153p' docs/evidence/stage-3-app.log`
     - `sed -n '1404p' docs/evidence/stage-3-app.log`
     - `sed -n '2728,2730p' docs/evidence/stage-3-app.log`
   - 核對四處省略標記的行數（`3 + 135 + 250 + 1,323 = 1,711` 行）與報告總計 `1,711` 是否精確無誤、每一段貼出的原文是否一字未改、且被省略行無 `ERROR` 或 `db insert/update/delete`。
2. **程式碼重構與附註修正**：
   - 檢查 `backend/app/services/{inspection.py, inspection_classify.py, vision_db.py}` 行數是否全數 `< 300` 行，且 `register_uploaded_image` 是否已有 `log_event`、`allow_downscale=True` 時偵測方框是否等比例換算回原圖尺寸座標系。
   - 確認無模型訓練程式碼、分層方向無誤、`log_db_write` 仍在 `db.commit()` 之後。
3. **文件誠實揭露與證據 SHA-256**：
   - 核對 `docs/test-report.md` 3.3 第 6、7 點是否已誠實揭露 `70.00%`（140/200 `mismatch`）多數類基準率與 `3/60 match`、單張特徵暖機 5 張與場景 3 幀之差異，且 `docs/open-questions.md` `OQ-014`／`OQ-015` 已補記完整。
   - 計算 `sha256sum docs/evidence/stage-3-app.log` 與 `sha256sum docs/evidence/stage-3-r2-app.log`，與 `docs/test-report.md` 比對是否完全一致，並檢查 `stage-3-r2-app.log` 無任何金鑰或密碼外洩。

最後請列出「審查總結」，清楚列出所有「通過」、「不通過」與「無法驗證」的項目。
