你是獨立的審查者（Claude Code / Opus）。請依專案根目錄的規格文件《實驗用 Prompt SPEC：零件檢驗助理第一版.md》審查**第 3 步（完整影像辨識流程、三模型顯卡記憶體實測、不經助理的直接場景檢驗與 SPEC 9.3 評測）**的成果。

規則：
1. 只相信你自己看到或執行出來的結果，不要修改任何檔案。
2. **請把完整逐項檢查報告（包含檔案與行號、你親自執行的指令與輸出）直接印在你的最終回覆文字中（stdout）**，不要只寫在外部計畫檔。
3. 每一項給出「通過」、「不通過」或「無法驗證」並附依據。
4. 至少親自執行 3 條本步驟相關的檢查或唯讀測試；計算 `docs/evidence/stage-3-app.log` 的 SHA-256，並用 `docs/test-report.md` 寫的 `sed` 指令取出日誌片段逐字比對（注意：請勿將 pytest 日誌或變更寫入專案資料目錄）。

本步驟檢查項目（對照 SPEC 0.2、2.2、3.2、3.3、5、9.3、10.3、10.4、11.3、12.5）：
1. **分層規則、行數上限與無模型訓練（SPEC 0.2、3.2）**：
   - 檢查 `backend/app/vision/*.py` 是否完全不引用 `app.db`、`app.api` 或 `app.services`。
   - 檢查 `backend/app/services/{inspection.py, inspection_classify.py, vision_db.py}` 與 `backend/scripts/{eval_single.py, eval_scene.py, eval_scene_helpers.py, run_eval.py}` 與 `backend/tests/test_stage3_vision.py` 每檔行數是否皆小於 300 行。
   - 搜尋 `backend/app/` 與 `backend/scripts/` 確認無訓練程式碼（無 `torch.optim`、`.backward()`、`optimizer.step()`）。
2. **演算法與服務邏輯正確性（SPEC 5.1–5.7、6.3）**：
   - 讀 `backend/app/vision/{locate.py, segment.py, embed.py, classify.py, cluster.py, registry.py}`，確認三種找法、NMS + 包含抑制、>2000px 錯誤與縮小選項、範例框過小錯誤、MobileSAM 單次編碼＋逐框解碼、遮罩外塗黑、三判定、候選 >= 0.8 歸群。
   - 讀 `backend/app/services/{inspection.py, inspection_classify.py, vision_db.py}`，確認 `log_db_write` 一律在 `db.commit()` 之後呼叫，且透過共用服務連結資料庫與視覺模組。
   - 讀並以不寫入專案檔的方式檢查單元邏輯（可執行唯讀 python snippet 驗證 `locate.py`/`classify.py`/`cluster.py`/`embed.py` 或讀取 `test_stage3_vision.py` 與既有 pytest 結果）。
3. **三模型同時載入 VRAM 與直接場景檢驗一致性（SPEC 2.2、10.3、10.4）**：
   - 親自以 `docker exec part-inspector-db psql -U part_inspector -d part_inspector` 查詢 `uploaded_image`、`inspection`、`detection`、`detection_embedding_vits14` 及檢查 `data/masks/m_b957ae1be1_000.png` 存在性，核對與 `docs/test-report.md` 3.2 節及 `stage3-direct-demo` 日誌三方一致。
4. **SPEC 9.3 評測誠實度與數據一致（SPEC 9.3、11.3、12.5）**：
   - 讀 `backend/scripts/{run_eval.py, eval_single.py, eval_scene.py, eval_scene_helpers.py}` 與 `data/tless/eval_results.json`，核對 8 項指標（少樣本 1/3/5/10/24-shot、監督式 ResNet-50 基準線、相似檢索、未見類別發現、找出零件 `tune`/`report` 分區、範例找零件 1 階段 vs 2 階段、200 場景工單比對、暖機＋GPU 同步分階段平均與 P95 耗時）皆為真實推論產出且與 `docs/test-report.md` 數字完全一致、未美化。
5. **日誌證據與秘密防護（SPEC 3.3、10.4）**：
   - 計算 `sha256sum docs/evidence/stage-3-app.log` 與 `docs/test-report.md` 比對。
   - 執行 `sed -n '990,1003p' docs/evidence/stage-3-app.log` 與 `sed -n '1009p;1013,1014p;1150,1153p;1404p;2728,2730p' docs/evidence/stage-3-app.log`，逐字比對 `docs/test-report.md` 3.2 與 3.3 貼上的片段（確認未改字）。
   - 檢查 `docs/evidence/stage-3-app.log` 無任何明文金鑰／資料庫密碼／加密金鑰外洩，且 `docs/record.md`、`docs/open-questions.md` 已誠實記錄階段 3 發現。

最後請列出「審查總結」，清楚列出所有「通過」、「不通過」與「無法驗證」的項目。
