你是獨立的審查者（Claude Code / Opus）。請依專案根目錄的規格文件《實驗用 Prompt SPEC：零件檢驗助理第一版.md》審查**第 2 步（T-LESS 資料與模型下載、核對、DINOv2 特徵擷取、門檻計算與資料匯入）**的成果。

規則：
1. 只相信你自己看到或執行出來的結果，不要修改任何檔案。
2. **請把完整逐項檢查報告（包含檔案與行號、你親自執行的指令與輸出）直接印在你的最終回覆文字中（stdout）**，不要只寫在外部計畫檔。
3. 每一項給出「通過」、「不通過」或「無法驗證」並附依據。
4. 至少親自執行 3 條本步驟相關的檢查或測試；計算 `docs/evidence/stage-2-app.log` 的 SHA-256，並用 `docs/test-report.md` 寫的 `sed` 指令取出日誌片段逐字比對。

本步驟檢查項目（對照 SPEC 3.2、5.3、5.4、5.7、9.1、9.2、10.4、12.5）：
1. **下載腳本與實體檔案核對（SPEC 9.1）**：
   - 檢查 `backend/scripts/download_data.sh` 與 `download_models.sh`，確認可重跑並檢查 `data/tless/`（3 個 zip 與解壓目錄）、`data/models/mobile_sam.pt`、DINOv2 與 OWL-ViT 是否皆存在。
   - 確認 `docs/record.md` 與 `docs/open-questions.md` 是否已如實記錄匯入前 T-LESS 核對結果（zip 大小、目錄層級、`scene_gt.json`/`scene_gt_info.json` 結構、`mode=0` 視角規則、流水號原因 `OQ-010`）。
2. **分層規則、檔案行數與純推論（SPEC 3.2 與 0.1）**：
   - 檢查 `backend/app/vision/*.py`（不引用 `app.db` 或 `app.api`）、搜尋無模型訓練程式（無 optimizer / `.backward()` / training loop）。
   - 檢查 `backend/app/vision/*.py`、`backend/scripts/{tless_helpers,import_tless}.py`、`backend/tests/test_stage2_*.py` 每檔行數是否小於 300 行。
3. **演算法正確性（SPEC 5.3、5.4、5.7）**：
   - 讀 `backend/app/vision/embed.py`（補成正方形黑底 + 224×224 + CLS + L2 norm）與 `classify.py`（留一法第 5 百分位門檻、`known`/`uncertain`/`unseen` 三判定、工單比對 `match`/`mismatch`/`undetermined`）。
   - 親自以 `backend/.venv/bin/pytest -v -p no:cacheprovider`（於 `backend/` 執行，或加 `-c backend/pytest.ini`）驗證全套測試通過（11 項）。
4. **資料庫匯入與評測清單真實性（SPEC 9.2）**：
   - 親自用 `docker exec part-inspector-db psql -U part_inspector -d part_inspector` 查詢 `part_class`（24 筆 `active`）、`sample_image`（576 筆，每類 24 張）、`sample_embedding_vits14`（576 筆）、`class_prototype_vits14`（24 筆）、`expected_list`（20 筆）、`expected_item`（82 筆，無未見類別）。
   - 確認 `data/tless/eval_manifest.json` 含 6 個未見類別（固定 2, 8, 18, 22 ＋ 2 個相似度最低類）、600 張單一零件測試圖（與 `sample_image` 0 重疊）及 200 張場景測試圖（5 個 tune 場景 / 15 個 report 場景）。
   - 檢查 `import_tless.py` 的冪等邏輯（不可在檢查時改變資料庫內容；可讀程式與證據日誌驗證）。
5. **日誌證據與誠實度（SPEC 10.4）**：
   - 計算 `sha256sum docs/evidence/stage-2-app.log` 與 `docs/test-report.md` 比對。
   - 執行 `sed -n '152,154p;184p;209,210p;234p;931p;934,937p' docs/evidence/stage-2-app.log` 與報告中貼的片段逐字比對；檢查有無金鑰外洩。

最後請列出「審查總結」，清楚列出所有「通過」、「不通過」與「無法驗證」的項目。
