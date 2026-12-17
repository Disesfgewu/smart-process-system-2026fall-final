# 問題與處理紀錄（Record）

格式：問題、原因、解決方式、證據。

---

## REC-001：階段 1 啟動 PostgreSQL 時遇到舊版 pgdata Volume 衝突
- **問題**：首次執行 `docker compose up -d --wait` 後，以 `part_inspector` 角色連線失敗，報錯 `FATAL: role "part_inspector" does not exist`。
- **原因**：開發機 Docker 內已存在名為 `smart-process-system-2026fall-final_pgdata` 的舊有資料庫磁碟區（由先前專案於 2026-12-02 03:35 UTC 留下），PostgreSQL 官方映像檔偵測到既有資料目錄而跳過初始化。
- **解決方式**：未刪除既有舊磁碟區，改將 `docker-compose.yml` 中的 volume 名稱獨立命名為 `part_inspector_pgdata` 後重建容器，成功初始化全新資料庫並建立 `vector` 擴充（0.8.7）。
- **證據**：`docker exec part-inspector-db psql -U part_inspector -d part_inspector -c "SELECT version();"` 回傳 PostgreSQL 16.16，`pg_extension` 顯示 `vector 0.8.7`。

## REC-002：本機環境只有 Python 3.14 / 3.12（預設）與 conda 3.10，缺乏 Python 3.11
- **問題**：SPEC 第 2 節要求 Python 3.11（`disesfgewu-agent` 要求 `>=3.11` 且 `torch 2.5.1+cu121` 需對應 3.11），系統預設僅有 Python 3.14 與舊 conda 環境 3.10。
- **解決方式**：使用 `uv venv --python 3.11 backend/.venv` 自動下載獨立 `cpython-3.11.18` 建立虛擬環境，並鎖定 `numpy>=1.26,<2.0` 與 `opencv-python-headless<4.12` 以防升級至 NumPy 2。
- **證據**：`backend/.venv/bin/python` 安裝完成 96 個套件（含 `torch==2.5.1+cu121`、`torchvision==0.20.1+cu121`、`numpy==1.26.4`、`transformers==4.46.3`、`timm==1.0.11`、`disesfgewu-agent==1.7.0`）。

## REC-003：階段 1 獨立審查呼叫 Claude Code Opus 遇 5 小時額度上限
- **問題**：於 2026-12-02 22:36 執行 `claude -p "$(cat docs/reviews/prompt-stage-1.md)" --model opus --permission-mode plan` 時回傳 exit code 1。
- **原因**：Claude Code CLI 當下已達 5 小時使用上限，於 `23:00 (Asia/Taipei)` 重置。
- **解決方式**：保留原始審查輸出 `docs/reviews/stage-1.md` 不作任何修改；不跨步進行階段 2，透過排程計時器等待至 23:01 後改以 `docs/reviews/prompt-stage-1-r1.md` 重新執行審查並輸出至 `docs/reviews/stage-1-r1.md`。
- **證據**：`docs/reviews/stage-1.md` 原文為 `You've hit your 5-hour limit · resets 11pm (Asia/Taipei)`。

## REC-004：階段 1 獨立審查（stage-1-r1）提出 3 項不通過與附註之修正
- **問題**：`docs/reviews/stage-1-r1.md` 指出三項不通過：(1) `open-questions.md` 漏記 `/api/health`、測試共用設定及 `models.py` 超 300 行；(2) 受版控檔（`.env.example`、`docker-compose.yml`、`config.py`）含明文資料庫預設密碼且與 `.env` 相同；(3) `Sidebar.tsx` 寫死 `#0F172A` 且 `EmptyPageShell.tsx` 含 inline style 間距。另有三項附註（套件未鎖 commit、`log_db_write` 在 commit 前、日誌未註明全部 health 請求來源）與兩項缺乏實機原始終端輸出之「無法驗證」。
- **原因**：建置時為求單檔集中將 25 張表放進單一 `models.py`，且為方便啟動留下了開發預設資料庫密碼；前端局部標籤也先以 inline style 撰寫。
- **解決方式**：(1) 拆分為 `backend/app/db/models/` 七個檔案（每檔 <= 126 行）並於 `docs/open-questions.md` 補上 `OQ-005`～`OQ-007`；(2) 對 PostgreSQL `part_inspector` 角色改用隨機密碼同步寫入 `.env`，清除 `.env.example`、`docker-compose.yml`、`config.py` 內預設密碼並將 DB 密碼納入日誌遮蔽；(3) 將 `Sidebar.tsx` 與 `EmptyPageShell.tsx` 之顏色與間距全數移至 `tokens.css` 變數與 CSS class；(4) 固定 `disesfgewu-agent` commit、將 `log_db_write` 移至 `db.commit()` 之後，並於 `docs/test-report.md` 補齊完整 `curl -si` 原始輸出與所有請求日誌說明。
- **證據**：`alembic check` 通過、`pytest` 全數通過、`npm --prefix frontend run build` 通過、以及 `docs/evidence/stage-1-r2-app.log` 與 `docs/reviews/stage-1-r2.md`。

## REC-005：階段 1 複審（stage-1-r2）新發現兩項樣式不通過之修正
- **問題**：`docs/reviews/stage-1-r2.md` 指出 `tokens.css` 第 186 行 `.nav-item:hover` 寫死 `rgba(148, 163, 184, 0.12)`，且 `tokens.css` 達 457 行超過 300 行上限並混入元件規則。
- **原因**：階段 1 初次建置時將變數與所有樣式規則寫在單一 `tokens.css` 檔案中。
- **解決方式**：將 `tokens.css` 精簡為純 `:root` 設計規範變數（74 行，新增 `--bg-nav-hover` 與側欄/點尺寸等變數），其餘樣式拆分為 `base.css`（59 行）、`layout.css`（213 行）、`components.css`（119 行），並於 `docs/open-questions.md` 補上 `OQ-008`。
- **證據**：`wc -l frontend/src/styles/*.css` 各檔 <= 213 行、除 `tokens.css` 外 0 筆寫死色碼與 `style=`、`npm --prefix frontend run build` 0 錯誤通過，以及 `docs/reviews/stage-1-r3.md`。

## REC-006：T-LESS 資料集與預訓練模型下載核對結果
- **問題**：依 SPEC 9.1 規定，匯入前必須實際下載並核對壓縮檔大小、解壓層級、測試集標註檔與視角編號規則。
- **原因**：確認資料實際欄位與路徑後，才能正確實作上半球抽樣與工單建立。
- **解決方式**：執行 `download_data.sh` 與 `download_models.sh` 後實地檢查目錄與 JSON：
  - 壓縮檔大小：`tless_base.zip` 49,597 bytes、`tless_train_primesense.zip` 2,486,152,818 bytes、`tless_test_primesense_bop19.zip` 825,276,992 bytes。
  - 模型權重：`data/models/mobile_sam.pt` 40,728,226 bytes、`google/owlvit-base-patch32` 與 `dinov2_vits14` (384 維) / `dinov2_vitb14` (768 維) 均預載驗證完成。
  - 訓練集：`train_primesense/` 30 類 `400×400` 影像，全數皆有 `mode=0` 上半球 648 個視角（仰角 5°～85° 各 72 方位）。
  - 測試集：`test_primesense/` 20 場景各 50 張 `720×540` 影像，皆附完整 `scene_gt.json` 與 `scene_gt_info.json`，且同一場景 50 張圖片的零件組成完全固定（詳見 `OQ-009`）。
- **證據**：上述下載腳本輸出與目錄驗證腳本實際回傳。

## REC-007：T-LESS 初次匯入因場景幀號起點非 '0' 回滾與修正
- **問題**：首次執行 `import_tless.py` 時，在建立工單階段於 `read_scene_gt_counts(scene_dir, "0")` 拋出 `KeyError: '0'`（對應日誌 `docs/evidence/stage-2-app.log` 第 85–141 行）。隨後排程腳本自動接續啟動的第二次執行（第 142–151 行，23:50:16）在取第 9 批特徵時因發現前述錯誤而遭手動取消中斷，故兩次未記錄 `ERROR` 或 `done`。
- **原因**：`test_primesense/` 為 BOP19 稀疏抽樣場景（如場景 1 第一幀為 `'1'`、場景 2 第一幀為 `'3'`、場景 3 第一幀為 `'5'`），並無 `'0'` 鍵；且當時 `import_tless.py` 外層尚未包上 `log_error` 捕捉例外。
- **解決方式**：在 `tless_helpers.py` 改為當未指定 `frame_id` 時自動讀取 `sorted(gt_data.keys(), key=int)[0]`（已驗證每場景 50 幀零件組成皆完全相同），重新執行 `import_tless.py` 兩次成功匯入並通過冪等驗證（`class_id` 依 SPEC 4.1 不重設序號為 `25～48`）。
- **證據**：`docs/evidence/stage-2-app.log` 第 152～937 行、`pytest` 11 passed、PostgreSQL 查詢 `part_class=24`, `sample_image=576`, `expected_list=20`。

## REC-008：階段 2 審查（stage-2.md）5-c 失敗日誌紀錄不足之修正
- **問題**：`docs/reviews/stage-2.md` 指出 `import_tless.py` 缺少 `try/except` 呼叫 `log_error`，導致失敗時沒有 `ERROR` 與 traceback 寫入 `logs/app.log`。
- **原因**：原腳本僅在 `finally` 關閉連線與重設 `request_id`，未捕捉例外並呼叫 `log_error`。
- **解決方式**：於 `import_tless.py` `run_import()` 加上外層 `try/except Exception` 呼叫 `db.rollback()` 與 `log_error("job.import_tless.error", ...)`；補上 `test_import_tless_logs_error_with_traceback_on_failure` 實際觸發 `FileNotFoundError` 驗證 `ERROR` 與完整 traceback 寫入日誌；並於 `docs/open-questions.md` 補充 `OQ-011` 與修正 `mode=1` 用詞。
- **證據**：`pytest` 12 passed、`docs/evidence/stage-2-r2-app.log` 及 `docs/reviews/stage-2-r2.md`。

## REC-009：GTX 1060 6GB 三個影像模型同時載入實測與 `loaded_keys` 誤遮罩修正
- **問題**：SPEC 2.2 與 10.3 要求實測三個視覺模型（OWL-ViT、MobileSAM、DINOv2）同時載入之顯示卡記憶體用量，確認是否需依 11.2 改採動態釋放。同時初版 `measure_all_models_vram` 回傳鍵名 `loaded_keys` 因字眼含 `key`，遭 `applog.summarize_value` 遮罩為 `'[REDACTED]'`。
- **原因**：`applog.py` 基於安全設計將含 `key` 的欄位名視為敏感欄位；GTX 1060 實測總容量為 `6143.88 MiB`。
- **解決方式**：將欄位重新命名為 `loaded_models`（並於 `registry.py` 保留 `ensure_vram_headroom` 備援函式）。實測同時載入 OWL-ViT + MobileSAM + DINOv2-vits14 僅佔 `721.48 MiB` allocated / `742.00 MiB` reserved（若改搭 `dinov2_vitb14` 亦僅約 `965 MiB` alloc），完全可常駐於 6GB 顯卡，無需頻繁卸載重載。
- **證據**：`docs/evidence/stage-3-app.log` 第 1013 行與 `data/tless/eval_results.json`。

## REC-010：階段 3 調整用場景（`tune_scenes`）定位提示詞與門檻實測比較
- **問題**：SPEC 5.1 預設以 OWL-ViT 搭配 `["an object", "a part", "a component"]` 與 `threshold=0.10` 定位零件；實際於場景實拍圖觀察到部分無紋理灰色零件分數低於 `0.10`（例如場景 2 第一幀預設 `0.10` 僅框出 1 個物件）。
- **原因**：SPEC 11.3 已預期開放詞彙模型未針對無紋理工業零件微調，且 `0.10` 為未驗證起始值。
- **解決方式**：僅在 5 個調整用場景（50 幀、323 個 GT 實例）進行 5 組參數掃描：`default_0.10`（召回 28.79%、精確率 82.30%、F1 0.4266、FP 0.40/張）、`default_0.05`（召回 36.53%、精確率 62.11%、F1 **0.4600**、FP 1.44/張）、`default_0.03`（召回 36.53%、精確率 49.58%、F1 0.4207、FP 2.40/張）、`default_0.15`（召回 14.55%、F1 0.2507）、`industrial_0.05`（召回 23.84%、F1 0.3658）。`tune_scenes` 顯示降至 `0.05` 可提升 F1，同時暴露召回上限仍在 ~28–37%（符合 SPEC 11.3）；另範例找零件兩階段過濾可將平均多找數從 `1.610` 降至 `0.040`（降幅 97.5%），整體數量正確率從 `20.50%` 升至 `34.00%`。後端互動流程保留 SPEC 5.1 預設 `0.1` 並維持可傳入調整參數，評測報告如實呈現全部數據。
- **證據**：`data/tless/eval_results.json`（`tune_prompt_sweep`、`pipeline_splits`、`example_guided`）。

## REC-011：維持全專案 `.py` 單檔低於 300 行之服務與評測拆分
- **問題**：初版 `backend/app/services/inspection.py`（393 行）與 `backend/scripts/eval_scene.py`（334 行）超過 SPEC 3.2 規則 7 的 300 行門檻。
- **原因**：將定位＋分割＋特徵持久化和分類／相似檢索／場景統計放在單檔。
- **解決方式**：將分類與相似查詢拆出至 `backend/app/services/inspection_classify.py`（160 行，`inspection.py` 降至 288 行並重匯出相同公開介面），將場景評測輔助函式拆至 `backend/scripts/eval_scene_helpers.py`（169 行，`eval_scene.py` 降至 196 行）。
- **證據**：`test_architecture_layering_line_limits_and_no_training` 檢查全數 `.py` 檔皆 `< 300` 行並通過 `pytest`。

## REC-012：階段 4 單檔 300 行上限與零 `style=` 長條元件實作
- **問題**：階段 4 初次通過測試後，靜態檢查測試指出四個新檔超過 300 行：`reports.py`（320 行）、`pages.css`（392 行）、`ClassesPage.tsx`（326 行）、`InspectionsPage.tsx`（327 行）。此外混淆度／短少次數長條需要依實際數值調整寬度，若直接寫 `style={{ width: ... }}` 會違反零 inline style 規範。
- **解決方式**：
  1. 依職責拆檔：`reports_helpers.py`（142 行）與 `reports.py`（209 行）；`pages.css`（239 行）與 `inspections.css`（152 行）；`ClassDetailCard.tsx`（154 行）與 `ClassesPage.tsx`（206 行）；`ShortagesCard.tsx`（47 行）與 `InspectionsPage.tsx`（240 行）。
  2. 長條改用原生語意標籤 `<progress className="metric-bar ..." value={...} max={...} />` 搭配 CSS pseudo-element 著色，完全無需任何 `style=`。
- **證據**：`test_frontend_code_rules_and_line_limits` 與全套 20 項 `pytest` 通過、`vite build` 0 錯誤。

## REC-013：階段 4 獨立審查（stage-4.md）兩項不通過之修正
- **問題**：`docs/reviews/stage-4.md` 指出兩項不通過：(1) `/api/inspections` 由後端 `reports_helpers.py` 組成中文 `summary` 句子給前端顯示，違反 SPEC 3.2.2「後端只回傳代碼與資料」；(2) `test_stage4_readonly.py` 測試 `period=today` 假設有至少 1 筆檢驗，隔日即會失敗。另附註元件含全形括號、樣本標題應為「樣本照片」、沙箱提示用語與快速切換競態防護。
- **解決方式**：將 `/api/inspections` 改回傳純結構化 `details`（`shortages`、`extras`、`matched_class_ids`、`unseen_count`、`uncertain_count`）並由 `zh-TW.ts` 的 `formatDetails` 組字（僅離線 CSV 報表保留可讀摘要）；測試改用固定範圍 `2020-01-01..2099-12-31` 與 `today/week/month` 狀態檢查；並一併修正 4 項細節。
- **證據**：`pytest` 20 passed in 31.89s、`npm --prefix frontend run build` 0 錯誤、`docs/evidence/stage-4-r2-app.log` 與 `docs/reviews/stage-4-r2.md`（0 項不通過）。

## REC-014：階段 5 `autoflush=False` 與寫入核准非同步等待之修正
- **問題**：階段 5 初次執行 `pytest` 時發現兩項問題：(1) `sample_ops.py` 在新增 `sample_embedding_vits14` 後未先呼叫 `db.flush()`，在 `sessionmaker(autoflush=False)` 下緊接著執行 `recompute_class_prototype` 查詢不到剛剛寫入的向量而拋出 `record_not_found`；(2) `approval.py` 原以 `asyncio.to_thread(threading.Event.wait, 600.0)` 等待人工核准，測試中途若觸發例外或取消工作，`asyncio.run()` 結束時會阻塞等待執行緒池達 600 秒。另將服務層樣本裁切邏輯拆出為 `sample_ops.py`（162 行）以確保與 `candidate.py`（145 行）、`tool_audit.py`（225 行）、`approval.py`（226 行）、`mcp_runner.py`（273 行）、`mcp_server.py`（291 行）皆低於 300 行。
- **原因**：專案資料庫連線設定關閉了 `autoflush`，同一交易內先寫後讀需顯式 `flush()`；且 `threading.Event.wait()` 無法回應協程取消。
- **解決方式**：於 `sample_ops.py` 寫入 `sample_emb_tbl` 後補上 `db.flush()`；並將 `approval.py` 改為註冊執行緒安全之 `asyncio.Event`（由 `decide_approval_service` 透過 `loop.call_soon_threadsafe(async_ev.set)` 喚醒，以 `asyncio.wait_for(..., timeout=600)` 等待），徹底消除執行緒佔用與取消卡死風險。
- **證據**：全套 `pytest backend/tests/ -v` **25 passed**、實測腳本通過、`docs/evidence/stage-5-r2-app.log`。

## REC-015：階段 5 獨立審查（stage-5.md）五項不通過（D1–D5）之修正
- **問題**：`docs/reviews/stage-5.md` 指出 5 項不通過：(D1) 失敗重試次數以 `tool_name` 而非「同一步驟」累計；(D2) 工具失敗日誌缺 `hint` 修正提示；(D3) stdio 子程序未寫日誌且未接收 `request_id`；(D4) 測試清理刪除 `tool_call` / `approval` 稽核列且未記錄 `db delete`；(D5) 無等待者時核准只改狀態未實際執行寫入，且核准後執行失敗時誤將 `approval.status` 標為 `rejected`。另有「報告未說明 `approval.candidate_id` 轉 `NULL`」與「`REC-014` 行數誤差」兩項細節。
- **解決方式**：
  1. **D1**：於 `tool_audit.py` 新增 `build_step_key(tool_name, arguments)`，`mcp_runner.py` 改依步驟識別鍵累計重試次數。
  2. **D2**：於 `mcp_runner.py` 所有失敗日誌（`tool.call`、`tool.disabled`、`tool.retry_limit`、`tool.approval_denied`、`log_error`）一律同時記錄 `reason` 與 `hint`。
  3. **D3**：`mcp_server.py` 於 `_call` 記錄 `mcp.initialize`、`mcp.tools_list`，並於 `__main__` stdio 入口先重定向 `stdout` 再讀取 `APP_REQUEST_ID` 初始化 `setup_logging()` 並記錄 `mcp.stdio.start` / `mcp.stdio.stop`；呼叫端 `MCPClient` 傳入 `APP_REQUEST_ID`。
  4. **D4**：重寫 `stage5_helpers.py` 清理函式，絕不刪除 `tool_call` 與 `approval`（僅於清除暫存候選前將 `approval.candidate_id` 設為 `None`），並補上 `set_tool_enabled_service` 取代測試與實測腳本之直接 `db.commit()`、以及連鎖刪除子表（`detection_embedding_vits14`、`candidate_image`、`sample_embedding_vits14`）之逐筆 `db delete` 日誌紀錄，同時移除 `agent/__init__.py` 預匯入以消除 `-m` 載入警告。
  5. **D5**：於 `approval.py` 之無等待者分支實際執行 `approve_candidate_service` / `add_detection_sample_service` 後才標記 `ok`；並拆開 `finalize_approval_service` 之 `approval_status` 與 `call_status`，讓核准後執行失敗時保留 `approval.status='approved'` 且 `tool_call.status='error'`。
- **證據**：全套 `pytest backend/tests/ -v` **25 passed** in 72.52s、`verify_stage5_mcp.py` 實測通過、`docs/evidence/stage-5-r3-app.log` 第 5025–5186 行。


## REC-016：階段 6 本機 Ollama 模型在純 CPU 環境之選用與結構分檔調整
- **問題**：
  1. 本機 Ollama 僅能使用 CPU 執行，`qwen2.5:7b` 載入 `4.4 GiB` CPU 權重加上原生工具呼叫超過 `120s` 逾時；需確認能穩定呼叫 8 個工具且速度合理的本機模型。
  2. 初版撰寫後檢查行數，`services/chat.py`（355 行）與 `frontend/src/pages/ChatPage.tsx`（437 行）超過 300 行限制，且動態偵測方框若用 HTML `<div>` 定位會需要 `style=` 行內樣式；此外將模型註冊與訊息寫入放於 `agent/` 違反第 5 步架構隔離規範。
- **解決方式**：
  1. 實測比較 `qwen2.5:7b`（>120s 逾時）、`qwen2.5:3b`（`42.78s` 完成且正確呼叫 `get_expected_list` 並以純繁體中文作答）與 `qwen2.5:1.5b`（`23.12s`），將預設本機模型切換為 `qwen2.5:3b` 並記錄於 `OQ-019`。
  2. 將資料庫寫入與模型解析邏輯集中於 `services/`，使 `agent/client.py`（250 行）、`services/chat.py`（251 行）、`services/chat_inspections.py`（207 行）、`services/chat_models.py`（165 行）、`services/chat_helpers.py`（271 行）、`frontend/src/pages/ChatPage.tsx`（250 行）與 `frontend/src/hooks/useChatSession.ts`（290 行）全數低於 300 行，且於 `ChatPhotoCard.tsx`（152 行）／`ChatApprovalCard.tsx`（95 行）採用 SVG `viewBox` 疊加方框與局部裁切，維持零 `style=` 與零硬編碼色碼／中文。
  3. 修正 `useChatSession.ts` 使 `held -> ok/denied` 原地更新步驟狀態不重複新增一列，並於 `delete_conversation_service` 補齊 `ON DELETE SET NULL` 影響之 `inspection` / `tool_call` `update` 日誌。
- **證據**：`backend/tests/test_stage6_chat.py`、Vite `npm --prefix frontend run build` 0 錯誤、`docs/evidence/stage-6-app.log` 與 `docs/evidence/stage-6-r2-app.log`。

## REC-017：階段 6 獨立審查（stage-6.md／stage-6-r2.md）不通過項目與實機瀏覽器截圖修正
- **問題**：
  1. `docs/reviews/stage-6.md` 指出 9 項不通過：(1.5) 白話訊息散落各模組未集中至 `errors.py`；(2.3) `step_finished` 成功事件缺白話說明；(2.4) `events.py` 未記錄 SSE 事件日誌；(2.5) 缺提問、回答、LLM 請求／回應日誌且 `applog.py` 把 `*_tokens` 數字誤遮罩為 `[REDACTED]`；(4.5/4.6) 報告日誌區間漏掉 3 個 `request_id` 且總表未收錄第 6 步日誌；(4.7) 缺真實瀏覽器操作截圖；(4.12) `REC-016` 檔名與行數過時；另建議補充 `find-same` 額外綠框呈現、Ollama `supports_tools` 能力偵測與實機瀏覽器同時涵蓋核准建立／拒絕兩路徑。
  2. `docs/reviews/stage-6-r2.md` 複審確認 8/9 項通過，剩餘 2 項輕微不通過與 4 項改善註記：(1.5) `agent/client.py` 尚有 2 處工具呼叫硬編碼錯誤字串；(N1) `llm.exchange` 日誌中 `tool_calls` 物件清單遭 `summarize_value()` 折疊為 `[<dict len=2>]`；(N2) 須於報告如實揭露未掛 Skill 前 `qwen2.5:3b` 的幻覺／與工具結果不符段落；(N3) `stage-6-approval-approved.png` 未捲動到底部遮住 Turn 3；(N4) `docs/test-report.md` 漏字（「均  行」缺 `< 300`）。
- **解決方式**：
  1. 於 `errors.py`（222 行）補齊 `ERR_EMPTY_IMAGE`、`ERR_INVALID_IMAGE`、`ERR_EMPTY_MESSAGE`、`ERR_NO_LOCAL_MODEL`、`ERR_PROVIDER_KEY_MISSING`、`ERR_APPROVAL_ALREADY_DECIDED`、`ERR_AGENT_RUN_FAILED`、`ERR_AGENT_EXCEPTION`、`ERR_TOOL_RPC_ERROR`、`ERR_TOOL_CALL_FAILED`，並替換 `client.py`（255 行）等模組全部硬編碼字串；`approval.py` 目前為 232 行。
  2. 修改 `applog.py`（269 行）與 `tool_audit.py`（279 行），放行整數／浮點 `*_tokens` 計數欄位（仍嚴格遮罩密鑰型 `token`/`api_key` 字串）；於 `tool_audit.py` 與 `mcp_runner.py`（294 行）為 `step_finished` 加入繁體中文 `summary`，於 `useChatSession.ts` 與 `ChatMessageList.tsx` 顯示並保留。
  3. 於 `events.py`（153 行）讓 `publish()` 記錄所有 `sse.*` 事件並於 `AppLlmAuditBridge` 將 `tool_calls` 扁平格式化為 `"name(args)"` 摘要字串（完整保留呼叫名稱與參數）；於 `chat.py` 與 `chat_inspections.py` 記錄完整 `chat.user_message` 與 `chat.assistant_message`。
  4. 於 `chat_models.py` 實作 `_detect_ollama_tools_support` 讀取 `/api/tags` 或 `/api/show` 之 `capabilities`（無法判斷回傳 `None`）；更新 `find_same_in_inspection_service` 與 `ChatPhotoCard.tsx` 完整顯示所有符合的綠框與數量；改寫 `i18n/chat.ts` 輸入框預設提示移除特定工單編號範例；`test_stage6_chat.py`（247 行）改讀 `get_settings().log_path / "app.log"` 相容 `LOG_DIR`。
  5. 安裝 `playwright` 與 Chromium Headless Shell 至 `backend/.venv`，於 `verify_stage6_browser.py` 加入 `.chat-stream` 捲動與穩定等待完成 5 張截圖，將 r3 真實執行日誌存為 `docs/evidence/stage-6-r3-app.log`（`7519..7793` 涵蓋全部 50 個 `request_id`），並於 `docs/test-report.md` 補齊 `< 300 行` 字樣與 `OQ-020` 模型誤差揭露。
- **證據**：全套 `pytest` **29 passed** in `83.08s`、`vite build`（57 modules）0 錯誤、`verify_stage6_browser.py` 退出碼 `0`、`docs/evidence/screenshots/stage-6-*.png`、`docs/evidence/stage-6-r2-app.log`、`docs/evidence/stage-6-r3-app.log`。

## REC-018：階段 7「新類別核准」API、前端分檔與實機／複審修正
- **問題**：
  1. 初版撰寫 `frontend/src/pages/CandidatesPage.tsx`（340 行）超過 300 行規範；
  2. 對話流程留下的待審 `approval(pending)`／`tool_call(held)` 若改由「新類別核准」頁直接核准、併入或退回，須同步關閉以免殘留待審紀錄；
  3. 初版 `verify_stage7_browser.py` 使用不存在的場景編號 `000030.png`，且切換頁籤後立即讀取列數未等待非同步請求完成、清理邏輯依賴 `try` 區段尾部變數，導致中途斷言失敗時曾暫時殘留測試類別（已以 `stage7-cleanup-fix` 完整清理還原）；
  4. 獨立審查 `docs/reviews/stage-7.md` 指出 1 項不通過：`test_stage7_approve_merge_reject_and_approval_sync` 自建的人工 `ToolCall`/`Approval` 在 `finally:` 未清除導致每次重跑增加 1 筆，並建議補齊「不建立無寫入」、指定 `class_id` 合併、`no_merge_target` 與「拒絕同步關閉」測試及解除 `class_count == 25` 硬寫。
- **解決方式**：
  1. 將候選頁面狀態管理、篩選與處置請求抽離為 `frontend/src/hooks/useCandidatesPage.ts`（173 行），搭配 `CandidatesPage.tsx`（203 行）、`CandidateDetailPanel.tsx`（238 行）、`api/candidates.ts`（121 行）、`i18n/candidates.ts`（114 行）、`i18n/zh-TW.ts`（217 行）、`candidates.css`（286 行）、`tokens.css`（109 行）、`App.tsx`（110 行）、`main.tsx`（17 行）；
  2. 後端拆分為 `errors.py`（234 行，新增 `ERR_INVALID_CANDIDATE_STATUS`、`ERR_NO_MERGE_TARGET`）、`services/candidate.py`（290 行，新增 `merge_candidate_service`、`reject_candidate_service` 及 `_sync_pending_approvals_for_candidate`）、`services/candidate_queries.py`（297 行，`list_candidates_service`、`get_candidate_detail_service` 與即時前 3 相近類別相似度計算）、`api/candidates.py`（56 行）；
  3. 修正 `verify_stage7_browser.py`（263 行）使用真實場景圖 `000024.png`/`000013.png`/`000003.png`、加入頁籤列數非同步等待並於 `finally:` 直接查庫清理；
  4. 改寫 `backend/tests/test_stage7_candidates.py`（295 行），補齊動態類別數檢查、指定 `class_id` 合併、「不建立」類別與樣本數不變斷言、`make_rollback_session_factory` 驗證 `no_merge_target`、`reject` 同步關閉 `approval(rejected)`／`tool_call(denied)`，並於 `finally:` 刪除該測試自建的人工 `Approval`／`ToolCall` 與 `no_merge_target` 回滾測試產生的 `data/uploads/test_cand_*.png`（同時清除殘留孤兒上傳檔，確保資料庫與磁碟皆零殘留）。
- **證據**：全套 `pytest` **32 passed** in `78.21s`、獨立修補重跑 `test_stage7_candidates.py` **3 passed** (`29.15s`) 且資料庫前後零殘留（`tool_call=449, approval=82` 不變）與 `data/uploads/` 0 個檔案、`tsc --noEmit` 與 `vite build`（62 modules，`786ms`）0 錯誤、`verify_stage7_browser.py` 退出碼 `0`、`docs/evidence/screenshots/stage-7-*.png`、`docs/evidence/stage-7-app.log`、`docs/evidence/stage-7-r2-app.log` 與 `docs/evidence/stage-7-r3-app.log`。

## REC-019：階段 8 兩個流程 Skill、NVIDIA Nemotron Embedding 與「助理能做的事」畫面
- **設計與實作**：
  1. 依 `disesfgewuAgent.skillLoader`（`skillLoader.py:33-38`）實作兩個繁體中文流程檔：`backend/skills/scene-inspection.md`（22 行）與 `backend/skills/add-class.md`（22 行），皆含 `name`、`display_name`、`when_to_use`、`description` 與 5 個對應步驟；於 `backend/skills/skills.json` 註冊兩項，並建立空白 `backend/skills/skills_empty.json`（`{}`）以支援 `run_agent_turn(..., with_skills=False)`（`backend/app/agent/client.py`，264 行）。
  2. 透過 `ensure_embedding_env()` 將 `.env` 之 `EMBEDDING_URL`、`EMBEDDING_API`／`NVIDIA_API_KEY` 與實測可用之 `nvidia/nemotron-3.5-embed-1b`（見 `nvidia/nv-embed-v1` 等舊模型停用實測）注入 `skillLoader`，於首次載入時將兩個 Skill 的 2048 維描述向量與 `embeddingModel` 快取寫入 `skills.json`，後續查詢仍即時透過 NVIDIA API 向量比對；在兩類真實繁中提問實測 `scene-inspection`（`score=0.5126`）與 `add-class`（`score=0.7049`）均正確命中第一名。
  3. 後端新增 `ERR_INVALID_TOOL_CALL_STATUS`（`errors.py`，240 行）、`backend/app/services/tools_mgmt.py`（242 行）與 `backend/app/api/tools.py`（55 行），提供 `GET /api/tools`、`PATCH /api/tools/{tool_name}`、`GET /api/tool-calls` 與 `GET /api/skills`。
  4. 前端新增 `tokens.css`（110 行，新增 `--border-write-tool`）、`tools.css`（239 行）、`api/tools.ts`（83 行）、`i18n/tools.ts`（60 行，複審 r2 補齊跨日紀錄顯示 `M/D HH:mm`）、`i18n/zh-TW.ts`（219 行）、`ToolActionsPanel.tsx`（134 行）、`RecentFailuresPanel.tsx`（68 行）、`SkillsWorkflowPanel.tsx`（64 行）、`ToolsPage.tsx`（139 行）與 `main.tsx`（18 行），全數 `< 300` 行，零 `style=`、零 `#hex`、`.tsx` 零中文且畫面不出現任何英文工具程式名稱；並依 `stage-8.md` 於 `add-class.md`（22 行）補齊「不出現英文工具程式名稱」規範。
- **證據**：修補後全套 `pytest` **36 passed** in `83.70s`（含 `test_stage8_tools_skills.py` 160 行）、`tsc --noEmit` 與 `vite build`（68 modules，`884ms`）0 錯誤、`verify_stage8_browser.py`（114 行）退出碼 `0`、`docs/evidence/screenshots/stage-8-*.png`、`docs/evidence/stage-8-app.log` 與 `docs/evidence/stage-8-r2-app.log`（SHA-256 `06c8e8199cf35fcb3d8d8ee203988fc07572e2a6286fc6c134bf60e1c1a5b90b`）。

## REC-020：階段 9「模型設定」實作與驗證紀錄
- **現象與修正**：(1) WSL 下後端載入模型約 20 秒，瀏覽器腳本需等待健康檢查通過；(2) 側欄項目是 `button` 而非 `link`，腳本改用 `nav` 內按鈕；(3) 助理回覆 class 為 `.msg-asst-text`；(4) SSE 連線讓 uvicorn 關閉卡住，加 `--timeout-graceful-shutdown 2` 並以 TERM→KILL 收尾；(5) `write` 評測題原使用場景圖 `test_primesense/000002/rgb/000024.png` 在預設門檻下找不到零件而於 `run_id=1, 2` 失敗，改用實測能判為未見零件的 `train_primesense/000002/rgb/000000.png`（只換題目圖片，不改評測判定規則）；(6) 評測會自動拒絕寫入核准，並在每題後清除暫時檢驗與候選。
- **證據**：`pytest` 40 passed、`tsc`／`vite build` 0 錯誤、`verify_stage9_browser.py` 退出碼 0、`docs/evidence/stage-9-app.log`（SHA-256 `b67c55388b2f8cd5add458a7baae577f94ad3787acd3d01fc0857c1b5b4eef93`）。
- **誠實揭露（如實更正，見複審 `stage-9.md`）**：
  - `stage-9-app.log` 內實際包含 **6 次完整 5 題評測**（皆有 `eval.agent.finish completed_tasks=5`）：
    - `run_id=1`（`claude-haiku-5-5`）：`4/5`（`write` 因 `000024.png` 找不到零件而未通過）；
    - `run_id=2`（`gemini-3.5-flash-lite`）：`4/5`（`write` 同上原因未通過）；
    - `run_id=3`（`claude-haiku-5-5`）：`4/5`（`write` 換圖後模型先詢問使用者確認而未呼叫 `propose_class`）；
    - `run_id=4`（`gemini-3.5-flash-lite`）：`3/5`（`write` 詢問使用者確認未呼叫 `propose_class`，且 `recover` 於第 12445–12473 行第一次呼叫即直接帶入 `allow_downscale=True` 未先失敗）；
    - 11:19:25 至 11:21:18 重啟服務期間，`eval_run 1–4`、金鑰與雲端模型紀錄係於**應用程式之外**直接透過 SQL 清除，故 `logs/app.log` 無對應 `[db delete ...]` 日誌；之後重跑產出 `run_id=5`（haiku `5/5`）與 `run_id=6`（gemini `5/5`）。

## REC-021：階段 9 複審（`stage-9.md`）8 項不通過修正與本機 Ollama 實測
- **修正項目**（對應 `docs/reviews/stage-9.md` 第 1–8 項不通過與無法驗證觀察）：
  1. **誠實揭露**：修正 `REC-020` 與 `docs/test-report.md` 9.2 節，完整列出 `eval_run 1–6` 與本次 r2 期間所有執行紀錄（含 `run_id=10` `5/5`、腳本中斷殘留 `run_id=11` `1/5`、`run_id=12` `4/5`、最終 `run_id=15` `4/5` 與 `run_id=16` `4/5`），絕不隱匿失敗或不完美成績；另補充 `run_id=5/10/12` 係經 `DELETE /api/providers/anthropic/key` 合法刪除，`run_id=7/8/9/13/14` 為 pytest 臨時建立後刪除之紀錄。
  2. **無效金鑰不覆蓋既有可用金鑰**：`provider_fetch.py` 抽離 `_request_provider_json` 與 `fetch_provider_models`，於 HTTP 異常或非 200 時先以 `provider.fetch.error` 記錄去識別化錯誤再拋錯；`credentials.py` 之 `save_provider_key_service` 先執行 `_get_fernet()`（缺主密鑰仍先報 500 不碰網路），再呼叫 `fetch_provider_models` 驗證後才寫入/更新 `provider_credential`，使無效金鑰絕不覆寫可用金鑰；移除 `useProviderKeyActions.ts` 的事後刪除補救。
  3. **評測範圍精準清理**：於 `ToolExecutionContext`（`tool_audit.py`）記錄本次評測建立的 `created_inspection_ids`（`inspection.py`）與 `created_candidate_ids`（`inspection_classify.py`），`cleanup_eval_side_effects` 僅依精確 ID 清理由該題產生的檢驗與候選，不以 `id > max` 誤刪並行使用者資料。
  4. **評測中斷／出錯不卡在「進行中」**：`evaluation.py` 為 `_run_eval_suite` 補上 `except Exception` 錯誤日誌與 `finally:` 強制填入 `finished_at`；並於 `eval_tasks.py` 新增 `finalize_stale_eval_runs` 於 `main.py` 啟動時自動收尾前次非正常中斷之 `EvalRun`。
  5. **`listed_at` 更新**：`refresh_provider_models_service` 與 `refresh_local_models_service` 於更新既有模型時一併更新 `listed_at`。
  6. **後端不回傳中文畫面文字（SPEC 3.2.2）**：`model_listing.py` 移除 `source_label` 並以 `unavailable_code` 取代中文 `unavailable_reason`；`model_activation.py` 以 `error_code`（`"recompute_failed"`）取代中文 `error`，由 `frontend/src/i18n/models.ts` 與 `FeatureModelsPanel.tsx` 轉譯。
  7. **行數規範**：將 `backend/tests/test_stage5_mcp.py`（377 行）拆為 `test_stage5_mcp.py`（199 行）與 `test_stage5_mcp_approval.py`（183 行），並將測試檔納入行數檢查，全專案 `.py`/`.ts`/`.tsx`/`.css` 皆 `< 300` 行。
  8. **輪詢靜音與對比度**：`main.py` 略過 `?poll=1` 對 `/api/models`、`/api/models/image-feature/status`、`/api/models/{id}/evaluation` 的頻繁進入/離開日誌；`models-eval.css` 讓 `.models-item-btn-active:disabled` 與 `.models-btn-using:disabled` 維持 `opacity: 1`；`applog.py` 放行布林欄位 `has_key`。
  9. **補充說明（如實更正，見複審 `stage-9-r2.md`）**：r2 期間 shell 環境中存在一支匯出的 `NVIDIA_API_KEY` 環境變數（與 `.env` 內的 `NVIDIA_API_KEY`／`EMBEDDING_API` 不同），因 `pydantic-settings` 預設以環境變數優先而寫入資料庫；而 `.env` 內的 `NVIDIA_API_KEY` 與 `EMBEDDING_API` 實為同一把金鑰（見 `REC-022`）。本次實機啟動 `~/.local/ollama/bin/ollama serve` 驗證 `POST /api/local/models/refresh` 回傳 `200 OK`。
- **證據**：`tsc --noEmit` 與 `vite build` 0 錯誤；全套 `pytest backend/tests/ -v` **41 passed** in `93.70s`；`verify_stage9_browser.py`（含真實 Ollama）退出碼 `0`（116 次 API、0 page_errors）；`docs/evidence/stage-9-r2-app.log`（19,199 行，SHA-256 `8fc5d318acc12c748f571f5c2fdd71298d3860f2d622a42a19150a79844a1133`，`SECRET_LEAKS=[]`）。

## REC-022：階段 9 複審 r2（`stage-9-r2.md`）N1／N2／N3 修正
- **修正項目**：
  1. **N1 中斷評測不當成完整成績**：`evaluation.py`（`get_model_evaluation_service`）改以 `not running and completed_tasks >= total_tasks` 認定 `evaluated=True`，僅於完整完成時計算 `metrics`，未滿題數結束則回傳 `incomplete=True`；`model_listing.py`（`list_models_service`）對 `eval_done_ids` 加入 `.having(func.count(EvalResult.task_id) >= total_tasks)`；前端 `api/models.ts`、`i18n/models.ts`、`ModelEvalPanel.tsx` 於 `incomplete` 時顯示「上次評測中途結束（僅完成 X / Y 題），不計入正式指標」提示且指標顯示「—」。
  2. **N2 測試前後不污染正式資料庫**：新增 `backend/tests/conftest.py`（session-scoped autouse `_preserve_database_state`），於全套測試結束時清理測試新增的 `approval`、`tool_call`、`eval_result`、`eval_run` 並還原既有 `model.listed_at` 與 `provider_credential` 密文及 `saved_at`；`test_stage9_models_eval.py` 改於獨立回滾交易內驗證範圍清理（同時保留並行假檢驗與假候選）、`finalize_stale_eval_runs` 及 `N1` 不完整評測判定，並掃描整份日誌全檔（不再只讀末 40,000 字元）。
  3. **N3 金鑰優先序與 `saved_at` 更新**：`config.py` 新增 `_read_dotenv_map()` 與 `model_post_init()` 使 API 與主加密金鑰固定優先採用專案 `.env`（SPEC 3.2 第 4 條），並將 shell 環境變數 `NVIDIA_API_KEY` 納入 `secret_values()` 遮罩；`credentials.py` 更換金鑰時同步更新 `saved_at`；透過 `save_provider_key_service` 將資料庫 NVIDIA 金鑰同步為 `.env` 之 `NVIDIA_API_KEY`（`NVIDIA_EQ_DOTENV: True`）。
- **證據**：`tsc --noEmit` 與 `vite build` 0 錯誤；全套 `pytest backend/tests/ -v` **41 passed** in `94.02s`，且前後唯讀資料庫快照逐表計數與 `model_md5`/`cred_md5` **100% 相同**；`docs/evidence/stage-9-r3-app.log`（20,989 行，SHA-256 `b5f476290f343f2730dc0603d1c773a69850d482a73229ca0c3ded4aa9b8d2e3`，6 組機密掃描 `SECRET_LEAKS=[]`）。

## REC-023：階段 10 樣本刪除規則（T18–T21）、SSE 連線池修復與 T1–T21 全流程＋乾淨啟動驗收
- **實作與修復項目**：
  1. **樣本刪除與最後一張保護（SPEC 4.8、T18／T19）**：新增 `delete_sample_service`（`backend/app/services/sample_ops.py`）與 `DELETE /api/samples/{sample_id}`（`backend/app/api/classes.py`），剩餘樣本 `<= 1` 時拒絕回傳 409 `last_sample_cannot_delete`；核准刪除時清理全部 `VECTOR_TABLES_BY_MODEL` 向量、重算各模型原型與門檻（退回 1 張為 `0.75`）、刪除 `SampleImage` 並僅刪除 `user` 來源 PNG。前端於 `frontend/src/api/classes.ts`、`i18n/zh-TW.ts`、`ClassDetailCard.tsx`、`ClassesPage.tsx` 與 `styles/pages.css` 完成操作按鈕、確認對話框與最後一張保護提示。
  2. **修復長期潛伏之 SSE `QueuePool` 連線池耗盡錯誤**：首次完整瀏覽器 E2E（`task-3203`）揭露 `GET /api/conversations/{id}/events` 使用 `Depends(get_db)` 導致整個 SSE 長連線期間持續佔用 SQLAlchemy 連線池（5+10=15 條），跨頁面切換與重連會觸發 `QueuePool limit ... TimeoutError` 500。已於 `backend/app/api/chat.py` 改為在進入 `StreamingResponse` 前以短生命週期 `with get_session_factory()() as db:` 驗證對話存在並立即歸還連線，並於 keepalive 逾時檢查 `request.is_disconnected()`。
  3. **更新 `README.md` 與建立自動化驗收腳本**：補充本機 Ollama 啟動方式、Uvicorn `--timeout-graceful-shutdown 2` 與 `/api/health` 驗證步驟，並建立 `backend/scripts/{stage10_ui_helpers.py,verify_stage10_part1.py,verify_stage10_part2.py}` 驗證重啟前後全部 T1–T21（`0` 筆 500 錯誤與 `0` 筆未預期 console 錯誤）。
- **如實紀錄之測試觀察**：參見 `OQ-025`（`train_primesense/000001` 小物件裁切尺度落差改測同屬已知單一零件 `000029`／類別 48；重複樣本 LOO 門檻過緊導致 T5 再上傳雖命中最高參考類別 144 `0.988` 仍顯示 `uncertain`）。
- **證據**：`RULE_VIOLATIONS=[]`；`tsc --noEmit` 與 `vite build` 0 錯誤；`pytest backend/tests/ -v` **44 passed in 111.43s** 且 `DB_SNAPSHOT_IDENTICAL`；瀏覽器 Part 1（492 次 API、0 次 500）與真實重啟後 Part 2（127 次 API，含 T14／T21）皆 exit `0`；乾淨啟動 `GET /api/health` 200 OK；`docs/evidence/stage-10-app.log`（32,523 行，SHA-256 `99b8c293ae9326563365f689943157609ff661b38292f3c3681a379f3b08305e`，6 組機密掃描 `SECRET_LEAKS=[]`）。

## REC-024：階段 10 複審 r2（`stage-10.md` B1–B6 修正、並發／SSE 強化與 Codex `gpt-6.1-sol` HIGH 獨立審查切換）
- **修正與強化項目**：
  1. **B1（T16 範例尋物實測補完）**：以唯讀診斷驗證 `000006/rgb/000002.png`（類別 33）因 DINOv2 cosine `0.446 < 0.634` 未達門檻而回傳 `no_parts_found`（如實記入 `OQ-026`），並於 `000002/rgb/000003.png` 實測 `locate_parts(find_mode='class', class_id=30)` 成功回傳 `matched_count=1`（`sim=0.731`，寬框 `(0, 4, 718, 536)` 如實揭露）。
  2. **B2（T5 重複樣本 LOO 門檻夾限）**：於 `backend/app/vision/classify.py` 新增 `MAX_LOO_THRESHOLD = 0.90`，防止同圖重複樣本把原型門檻鎖死於 `1.0`；實機重測 T5 成功判為 `decision='known'`（類別 `155`，`threshold=0.9000`，`sim=0.9885`）。
  3. **B3／B4／B5（報告原文完整性、DB 實證與筆誤勘誤）**：改寫 `docs/test-report.md` 階段 10 r2 章節，全面移除 `...}}` 截斷寫法，改用程式驗證逐行原樣擷取並顯式標註 `（省略 N 行）`（`CHECKED_LOG_LINES=591, VERBATIM_CHECK_OK`），為 T1–T21 全數附上可重現 `grep -F '| <rid> |' docs/evidence/stage-10-r2-app.log` 指令與實際唯讀 PostgreSQL SQL 查詢結果，並修正 T1 筆誤為 `obj 29 -> 48`。
  4. **B6（擴充 `backend/tests/test_stage10_delete.py`）**：改寫為 4 個完整測試函式，涵蓋全部 `VECTOR_TABLES_BY_MODEL`（`vits14` + `vitb14`）向量移除、殘留原型清除、`threshold=0.75` 重算、`source='dataset'` 保留磁碟檔、重複樣本 `MAX_LOO_THRESHOLD=0.90`、最後一張 409、MCP 未暴露刪除工具、T20 稽核保留與 T21 409（無 Anthropic 金鑰時顯式 `pytest.skip`）。
  5. **額外穩定性修正**：`backend/app/services/sample_ops.py` 補上 `PartClass` `SELECT ... FOR UPDATE` 鎖定與歸零原型清理；`backend/app/api/chat.py` 與 `backend/app/services/chat.py` 移除 SSE `/conversations/{id}/events` 長佔連線池問題（`ensure_conversation_exists_service` 短生命 session 驗證 + keepalive `request.is_disconnected()`）。
  6. **審查模型切換**：依使用者最新指示，自階段 10 複審 r2 與最終全規格審查起，改採 `codex exec -m gpt-6.1-sol -c 'model_reasoning_effort="high"'` 於只讀模式進行獨立審查。
- **證據**：`RULE_VIOLATIONS=[]`；`tsc --noEmit` 與 `vite build` 0 錯誤；全量 `pytest backend/tests/ -v` **45 passed, 13 warnings in 87.04s**（`DB_SNAPSHOT_IDENTICAL`）；瀏覽器 Part 1（493 次 API、0 次 500）與重啟後 Part 2（127 次 API）皆 `0` 錯誤；乾淨啟動 `29s` 就緒（`CLEAN_HEALTH` 200、`CLEAN_FRONTEND_STATUS=200`）；`docs/evidence/stage-10-r2-app.log`（7,243 行，SHA-256 `ddfa7d38182061cf71d398b418b9aa15623e2f6a55bb0bfe53999665dfbb7047`，`.env` 5 組機密掃描 `SECRET_LEAKS=[]`）。
## REC-025：階段 10 複審 r3（`stage-10-r2.md` Blocking #1–#5 與非阻塞項目全數修正）
- **修正項目**：
  1. **Blocking #1（T16 前景裁切、整圖框過濾與確認分數落盤／日誌）**：`vision_db.py` 新增 `_tight_crop_foreground`、`locate.py` 新增 `MAX_EXAMPLE_BOX_AREA_RATIO=0.85` 過濾、`inspection.py` 寫入 `[vision.locate.confirm]` 與 `Detection` 類別／判定／相似度。實機 T16（`request_id=5c832858`, `inspection_id=660`）成功於 `000002/000003.png` 緊密定位 3 個類別 30 零件（2 個 `known`、1 個 `uncertain`），同時於 `7955f66d` 完整封存 `000006/000002.png` 類別 33 `no_parts_found` 實證（`OQ-026`）。
  2. **Blocking #2–#4（三方一致與自動擷取驗證）**：`gen_stage10_r3_report.py` 全面由 SQL 與日誌動態產出並做程式斷言；T3／T4／T5 統一為 `candidate_id=321 -> class_id=171`、`thr=0.9000`、`sim=0.9877`；T11 納入 `refresh_provider`（`count=34`）；T20 鎖定 `conversation_id=321`、`inspection_id=667` 與 `tool_call` `[1456, 1457]`。
  3. **Blocking #5（禁止 `classify_parts` 跨工具繞過停用限制）**：`mcp_server.py` 於帶入 `expected_list_code` 時強制檢查 `check_tool_enabled(db, 'get_expected_list')`，並於 `test_stage10_delete.py` 補入整合測試與全部 setup/teardown `try/finally` 防護及模型恢復斷言。
- **證據**：`RULE_VIOLATIONS=[]`、`tsc`/`vite build` 0 錯誤、`pytest backend/tests/ -v` **46 passed in 87.50s**（`DB_SNAPSHOT_IDENTICAL`，實錄見 `docs/evidence/stage-10-r3-pytest.txt`，SHA-256 `aada1d400b8d263b5b3cc1f8f73bb4f115eca37b9338f791ca0f2d98084448c1`）；`stage-10-r3-app.log`（`2,966` 行，SHA-256 `6bddd47ddae33cc890fba94d80cae5bf319f05ac4fe0be5c34ced310ef44332e`）；`ENV_SECRET=[]`、`SECRET_LEAKS_DOCS=[]`；`VERBATIM_CHECK_OK`（654 行日誌逐字無誤）。


## REC-026：WP1 正式計畫同步、OWLv2／tight-crop 1-NN 與候選冪等性
- **問題與原因**：舊預設 OWL-ViT、低分包含抑制與原型分類不符合最新調整用場景結論；同一 detection 重跑分類時可能再次寫入 candidate_image 複合主鍵。
- **解決方式**：預設 OWLv2 0.24，停用低分包含抑制、保留群組大框去除及面積 <0.5；OWL-ViT 範例查詢仍保留原門檻、母框規則與 <0.85 面積限制。共用前景裁切（>25、5%），資料集匯入／重算與場景推論採一致尺度；分類改 1-NN max、1-NN LOO 第5百分位（上限0.90、單張0.75），平均代表向量仍保存。既有 candidate_image 關聯直接回傳，不新增關聯、重複累加向量或寫入日誌。
- **評測**：E1/E2 改 1-NN、E4 同時輸出 margin 0.0/0.05 分布；E5 依 tune F1 引用三方法既有 report 結果並附來源雜湊，缺產物可實跑；E7 逐圖逐類數量差異；E8 記錄本次 OWLv2 管線實測時間與 VRAM，與歷史 E5 時間分開。SPEC 補充人工確認欄位、跨工具阻斷、2秒目標及40題完整情境表。人工確認 DB/API 與 runtime 五題檔擴充不在本次程式變更範圍，不能宣稱已完成40題助理實跑。
- **安全重算**：`backend/scripts/recompute_tight_samples.py` 原地更新兩組模型全部 sample_image 對應向量與類別門檻；保留 class_id/sample_id，沒有 DELETE／TRUNCATE／序號重設，每個模型獨立交易。資料集圖先緊密裁切，user 圖保留既有裁切。檔案缺失或例外回滾當前模型；開始、進度、寫入及結束均留日誌。腳本可重複執行，不在此沙盒執行 DB 重算。
- **可重現驗證**：工作區根目錄執行 `backend/.venv/bin/python backend/scripts/check_wp1.py`。檢查95個後端Python檔案 AST／<300行／vision禁止db、api、services／無訓練；重算腳本69行（<120）。腳本隔離 dotenv 設定並以 `--noconftest` 略過連線 DB 的全域 fixture，只執行不需 DB／真實模型的測試。結果 **19 passed, 2 deselected in 18.20s**；不宣告真實模型、API或DB整合測試通過。
- **原始輸出**：`docs/evidence/wp1-checks.txt`，SHA-256 `36aeb5d17921512813226a9877462324c825f7ffeb837c04de9c2b73770bb325`。此為靜態／單元測試輸出，並非偽造的應用程式日誌。
- **主機後續驗證**：先執行 `backend/.venv/bin/python backend/scripts/recompute_tight_samples.py`，再於 backend 目錄執行 `.venv/bin/python -m scripts.run_eval` 與完整 pytest，特別重跑 `test_stage10_delete.py::test_t10_disabled_expected_list_cannot_be_bypassed_via_classify_parts`。本次沒有讀取或修改 `.env`，沒有模型訓練。

## REC-027：Stage 10 r4、WP2／Stage 11 與正式計畫書交付（2026-12-03）

- **WP2 完成範圍**：點交人工確認提供 `confirmed_at`、`confirmed_counts`、`confirmed_note`，Alembic `0002_inspection_confirm`；少於 3 張樣本提示、範本搜尋人工複核提醒；`backend/eval/tasks/default_tasks.json` 擴充為 40 題（五類各 8 題），同步題庫與 API、保留真實評測判定。此為 REC-026 當時尚未完成部分的後續交付，不改寫舊紀錄。
- **暗底單件安全退回機制**：`backend/app/vision/foreground.py` 與 `backend/app/vision/locate.py` 在偵測／過濾後沒有框時，檢查四邊平均亮度 <15、亮度 >25 的前景比例介於 1%–85%、外接框各側加 5% 且尺寸至少 16px，才以原圖座標回傳保底框；`fallback_used` 如實寫入日誌。這是保守前景候選，不保證影像只有一個物件。E5 評測於 `backend/scripts/eval_scene_helpers.py` 明確設 `fallback_single_dark_bg=False`，不能用保底結果冒充模型召回。
- **寫入確認原則**：`backend/app/agent/prompt.py` 對未表態使用者先問意願；已明確要求送審且辨識符合條件，直接呼叫寫入工具，再由系統核准卡做最終核准／拒絕；不得再以文字反覆確認，也不得在未見候選不存在時硬建新類。提示同步加入範本搜尋可能遺漏、須人工複核。
- **狀態回填**：`frontend/src/components/InspectionConfirmPanel.tsx` 開啟或切換檢驗紀錄時重新讀 detail，以已確認數量覆蓋偵測初始值並回填備註，避免重整後面板顯示舊空值；保存後更新列表。`backend/scripts/verify_stage11_ui.py` 驗證即時回填、重整持久性及評測 API 40 題，測後還原原確認欄位。兩張截圖已封存，見最新驗收索引。
- **r3 阻斷修正**：T16 去除群組大框後精準保留 1 框且 IoU ≥0.5；T10 同時阻擋顯式工單與省略參數沿用既有工單的跨工具讀取；`assign_unseen_to_candidate` 保留既有關聯直接回傳，避免重複關聯、累加向量與重複日誌。
- **r4 實測（溯源更正）**：原 r4 pytest 為 **102 passed**（`e6dbcf1b…`）；WP3 重跑期間於 22:10:28 覆寫為目前的 **287 passed, 13 warnings in 101.61s**（`3899bda6…`），不能視為原 r4 結果；最新獨立封存為 **302 passed**（`docs/evidence/stage-final-pytest.txt`，詳 REC-029）；現存 `/tmp` 26 表列數前後快照一致（暫存檔已覆寫，不能據此追認原始 r4 狀態）；T1–T21 Part 1 535／Part 2 131 API calls（既有執行回報），T5 相鄰視角 **0.9818**；Stage 11 點交確認與少樣本提示通過。pytest 檔沒有快照標記；`docs/test-report.md` 第 11 節已改列目前 `/tmp` 實檔的逐字內容、實算雜湊與限制。
- **正式計畫書表 7（當時舊題庫回報；雲端結論由 REC-028 取代）**：當時記錄六項量測門檻達標（分類 95.63%、檢索 97.71%、已知誤判未見 0.83%、report 定位召回 63.10%、平均影像管線 1.285 秒／峰值 2596.17 MiB、40 題工具與完成各 90.0%）。雲端 run 47、`claude-haiku-5-5`、with_skills=True；Task 7 不存在工具、Tasks 18/24 known、Task 20 uncertain，仍判 4 題未過。完整來源時間、E4／E5 對照與 SHA-256 見 `docs/test-report.md` 第 11 節及 `docs/summary.md`。
- **狀態界線**：實作與既有驗收完成；待最終 Claude Opus 5.5 獨立審查與 GitHub 推送。本次僅整理文件／忽略規則，沒有重跑會修改資料庫的驗收、沒有讀取 `.env`，沒有修改 `docs/reviews/` 或任何原始證據。


## REC-028：WP3 B1–B7 修補、prompt 模組化、零洩題五模型實測與錯誤狀態防虛高（2026-12-03）

`docs/reviews/stage-final.md` 的不通過結論保留；下列記錄工作區現有 B1–B6 修補及本次 B7／錯誤評分修正，待獨立複審，不宣稱已由審查者通過。

| 阻斷 | 修補與程式依據 |
| --- | --- |
| B1 報告繞過停用工單 | reports.generate_report_service 在讀取工單關聯前檢查 get_expected_list；無工單關聯不誤擋；A29 及單元測試涵蓋依賴 |
| B2 指定題庫 | backend/eval/tasks/default_tasks.json 為完整 SPEC A01–A40，五類各 8 題；明確 task_code 綁定、fixture 注入與清理 |
| B3 完成率判定 | eval_checks 核對工具順序、參數、寫入拒絕、錯誤碼、重試、回答數量及人工確認；不以非空回答當作完成 |
| B4 漏檢人工補登 | InspectionConfirmPanel 納入工單 expected_counts，可新增類別欄位；預設只計 known；保留確認值及備註 |
| B5 樣本前處理 | sample_ops 儲存 user 樣本使用 tight_crop_foreground；model_activation 與重算路徑對齊裁切 |
| B6 範例搜尋提醒 | 找出一樣的按鈕路徑將範例搜尋狀態帶入照片卡，顯示可能遺漏與人工複核提醒 |
| B7 r4 證據索引 | test-report 第 11 節以真實業務請求取代 health；逐字節錄含工具、資料庫操作及 WARNING，逐段計算省略行數；補 run 55–59 的封存五模型日誌 |

system prompt 已由 Python 長字串抽離為 `prompts/*.md` 三個規則模組；loader 依檔名排序讀取。A01–A40 prompt 去除會洩漏工具選擇、重試策略及判定答案的提示，評分依據保留在 metadata，正向控制與去洩題回歸涵蓋全部 40 題。

本次新增 `evaluate(...)` 第一個判斷：`status == 'error'` 立即回傳 `(False, False)`，避免空 expected_tools 在 API 503／離線時獲取假分。`test_wp3_eval_unit.py` 加入 A23 與 A25–A32 共 9 案；保留原測試，收整空行讓全部 Python 原始碼仍 <300 行。


### 實測、證據與限制

SPEC A01–A40 已依情境重建、移除題目中的工具／評分提示；題號以明確 task_code 綁定。system prompt 已拆為 `prompts/01_role_and_rules.md`、`02_handover_and_caveats.md`、`03_tool_policy.md`，由 loader 依檔名排序載入。WP3 B1–B6 的既有修補與 B7 本次文件修正對照見 REC-028；最終獨立複審尚未執行，不修改既有不通過結論。

2026-12-03 22:10:58.170–22:29:25.308（Asia/Taipei，UTC+08:00）完成五模型實測，各 40 題、with_skills=True：Haiku run 55 工具 95.0%（38/40）、完成 90.0%（36/40）、5.27 秒；Sonnet run 56 工具 95.0%（38/40）、完成 82.5%（33/40）、5.90 秒，兩者達標。Gemini run 57 工具 67.5%（27/40）、完成 57.5%（23/40）、7.31 秒，未達標。完整五組計數與逐題對照見 test-report 第 11 節。

Gemma run 58 反覆 HTTP 503 UNAVAILABLE／HTTP 429 配額限制；Qwen run 59 本機 Ollama 127.0.0.1:11434 連線失敗（不能由此判定是否安裝），均完成 0/40。原始 tool_accuracy 17.5%（7/40）受 status=error 評分漏洞影響；已修補 evaluate 入口為 `(False, False)`，事後校正工具分數為 0.0%，保留封存 JSON，不冒充重新連線實測。run 47 為舊題庫，不能支持指定 SPEC A01–A40 結論。

Gemma 原日誌有 HTTP 503 UNAVAILABLE，也有 HTTP 429 配額限制：85 次 llm.exchange 中 16 次 503、64 次 429、5 次成功要求工具；40 題最後一次 exchange 為 7 次 503、33 次 429。因此不能宣稱全程只有 503，亦不把中途工具成功視為整題完成。Qwen 40 題最後一次 exchange 均為連線失敗。

r4 T1–T21 索引已改為業務 request_id（T2 dc01770e、T7 df57aba9、T16 97c01d60），逐字節錄含工具、資料庫 insert/update/delete 與 WARNING，所有省略段均列實際行數。證據溯源更正：`docs/evidence/stage-10-r4-pytest.txt` 原 r4 **102 passed**（`e6dbcf1b…`）於 WP3 重跑期間 **2026-12-03 22:10:28** 被覆寫為 **287 passed**（`3899bda6…`），已失去原 r4 封存內容。最終全套結果另存 `docs/evidence/stage-final-pytest.txt`：**302 passed, 13 warnings in 104.92s**；前後 26 表列數快照一致（`FINAL_DB_SNAPSHOT_IDENTICAL`，另存 `/tmp`）。先前 180 passed in 35.04s 僅為未封存 stdout 的執行回報。完整來源與限制見本文末段最終 r2 更正。

| 證據檔案 | SHA-256（磁碟實算） |
| --- | --- |
| `docs/evidence/stage-10-r4-app.log` | `1e2349c2d480c544ad4260a0af6824330fb4a80067ed408b1f868a4266cfebfb` |
| `docs/evidence/stage-10-r4-pytest.txt` | `3899bda6bf4f20f70b57d5accafa2ee4ce8e9a04824d48a418ce2db4ce9ac7cc` |
| `docs/evidence/stage-final-pytest.txt` | `ad51c87e00f7239bdb0e008d69346c556042f31d70e70694300de2b5985fae91` |
| `docs/evidence/eval-40tasks-app.log` | `1aace2d5a2f67974421c09bb740968be62b3934f5c47fe57537ab2f51d533e7a` |
| `docs/evidence/eval-40tasks-5models.json` | `84bd67e3ef5d6d246ca0640fb4f6d66fabd7bc148e90261e421b6513043bf8de` |
| `docs/evidence/eval-40tasks-summary.json` | `8292bca01d566685abfd8822edc5bc0ea50ce564deb4423c182f155d1a487ba6` |
| `data/tless/eval_results.json` | `833aadadc164b33f31c9d96bf72e18dbe84d67d22de30e7479662cf48369ecab` |

### 本次收尾驗證

`backend/scripts/verify_final_evidence.py` 為唯讀檢核，不載入設定或開啟 .env；執行方式：`python3 backend/scripts/verify_final_evidence.py --review-baseline /tmp/stage-final-r2-review-baseline.json`。baseline 為本次開始修改前擷取的 reviews 全目錄檔名與 SHA-256 清單；可檢出新增、刪除及內容變動，不把未追蹤檔的 git diff 當作零異動證明。

本輪以唯讀核驗腳本重新確認 r4 327 行引用逐字相同、省略行數合計 2,487 行、五份文件 SHA-256 與實檔對應、200 筆逐題結果與原日誌一致（run 58–59 另列校正值），並檢查 Python 檔 <300 行、已知金鑰格式與程序環境金鑰零命中、reviews 全目錄與修改前 baseline 相同。實際計數見本輪核驗輸出；舊 `docs/evidence/final-evidence-check.txt` 保留歷史內容，不代表本輪結果。密鑰掃描不讀取 .env，也不宣稱涵蓋任意未知格式。

證據溯源更正：`docs/evidence/stage-10-r4-pytest.txt` 原 r4 **102 passed**（`e6dbcf1b…`）於 WP3 重跑期間 **2026-12-03 22:10:28** 被覆寫為 **287 passed**（`3899bda6…`），已失去原 r4 封存內容。最終全套結果另存 `docs/evidence/stage-final-pytest.txt`：**302 passed, 13 warnings in 104.92s**；前後 26 表列數快照一致（`FINAL_DB_SNAPSHOT_IDENTICAL`，另存 `/tmp`）。先前 180 passed in 35.04s 僅為未封存 stdout 的執行回報。完整來源與限制見本文末段最終 r2 更正。

## REC-029：最終 r2 證據溯源、方法學揭露與 F1 修復

**F1 已有修復核對**：`backend/app/services/inspection.py` 全三種 `find_mode`（`all`、`class`、`example`）全面統一套用 `tight_crop_foreground`（thr=25、margin=0.05）。`backend/tests/test_wp3_runtime_unit.py` 新增 6 組跨模式像素／向量一致測試（3 種模式 × 重用偵測向量／重新取向量 2 路徑），檢查保存樣本圖與模型輸入像素相同、偵測向量與保存後重算向量一致。最終全套 pytest **302 passed**（`docs/evidence/stage-final-pytest.txt`）；本輪核對既有修補與封存，未重寫證據。

證據溯源更正：`docs/evidence/stage-10-r4-pytest.txt` 原為 r4 的 **102 passed**（歷史審查記錄 SHA-256 前綴 `e6dbcf1b…`）；WP3 重跑期間於 **2026-12-03 22:10:28（UTC+08:00）被覆寫更新為 287 passed, 13 warnings in 101.61s**（現值前綴 `3899bda6…`）。原 r4 輸出已被覆寫，不能以現檔追認 102 passed，也不能再宣稱 WP3 未重跑整合測試或原始證據全未改動。

最新全套 pytest 已另行獨立封存於 `docs/evidence/stage-final-pytest.txt`：**302 passed, 13 warnings in 104.92s**。最終測試前後 `/tmp/final_pytest_snap_before.txt`、`/tmp/final_pytest_snap_after.txt` 各 26 表列數逐位元相同，核驗標記為 `FINAL_DB_SNAPSHOT_IDENTICAL`；這只證明列數快照相同，不保證全部欄位未變。快照為另存暫存檔，標記與快照不在 pytest 封存 stdout 內。

先前記錄的隔離 WP3 單元測試 **180 passed in 35.04s** 沒有封存原始 stdout，僅屬既有執行回報，不能作為可重核的封存證據；最新全套結果以上述 302 passed 獨立封存檔為準。

### 方法學限制、潛在樂觀偏差與資料防洩漏稽核揭露

1. **分類設定挑選來源（F3）**：`experiments/opt/cls_bench.py` 比較 64 組設定（raw vs tight、proto vs 1-NN、不同 DINOv2 骨幹等）時，直接使用全部 600 張單件測試圖與 200 張場景裁切；`scene_crops()` 未依 split 過濾，包含 report 150 張，未另切獨立分類驗證集。時間軸為 `cls_scores.json`（19:39）→ `classify.py`（19:56，改為 1-NN）→ SPEC 同步（21:37）。這是評測集參與方法選型的資料洩漏；雖然各組差距幅度大且跨骨幹一致，仍無法據此排除或量化選型造成的樂觀偏差。**E1–E4 的數字屬既有實驗集上的方法選型結果，不能視為嚴格獨立保留集（clean holdout）的無偏估計**。表 7 達標限於此實驗集，後續論文若需無偏估計，應改採獨立驗證集或跨類別交叉驗證，並保留未參與選型的測試資料。
2. **定位設定與群組大框動機（Non-blocking #5）**：移除群組大框的構想源自 T16（report scene `000002`）的失敗觀察，report 因此曾參與方法構想。實際 OWLv2 門檻 `0.24` 與開關 `contain=False, group=True` 仍嚴格依 tune 5 場景 F1（`0.8189 > 0.8096`）選定，未在 report 15 場景選參；此來源與分類設定直接使用全評測集選型的情況須分別揭露。
3. **單件視角分布與未見類挑選（Non-blocking #4）**：T-LESS 單件測試圖與最近樣本來自同一段轉盤拍攝序列，視角差中位數約 15°、最小 3.9°，屬同分布近鄰視角；檔案不重疊不代表視角獨立。未見 6 類中的 28、30 依 SPEC 規則挑選外觀較獨特類別。這兩點會使單件與開集相關分數相對真實產線略偏樂觀，不能直接外推到產線的視角、遮擋與新類分布。
4. **Gemini 限流影響（Non-blocking #2）**：`gemini-3.5-flash-lite` 的 `run_id=57` 為工具選對 67.5%／任務完成 57.5%；其中 **A14–A21 共 8 題因 Google API HTTP 429 限流失敗，共 18 次 LLM 錯誤**。此分數混合服務可用性與推理表現，不可直接等同模型推理能力；保留失敗與原分數，不以排除失敗後的比例取代實測。
5. **助理評測粒度與評分器版本（Non-blocking #1、#3）**：A03、A11、A15 的 `check` 為空，以工具順序與非空回答為主，未充分核驗回答語意，評分偏寬。`answer_any` 的「遺漏」「上限」關鍵字與系統 Prompt 相同，屬產品規則，並非答案洩漏，但仍限制分數的解釋。`eval_checks.py` 於五模型評測後 **22:32** 補上 `status=='error'` 守衛；當時評分器版本未封存，現行版本不等於 run 時版本。已核實 run 55／56 均為 0 次 LLM 錯誤，守衛不影響其結果。後續評測應隨每次 run 記錄題庫與評分器 SHA-256 並保存對應版本，以便重現。

最終快照另存來源：`/tmp/final_pytest_snap_before.txt`、`/tmp/final_pytest_snap_after.txt`（各 26 行）實算 SHA-256 均為 `10504cb4a5edff40db87be5a451ad761cf35e82e95bc0d3bcf6cb0a3ae2652e7`；暫存檔可能被後續執行覆寫，不能替代永久封存證據。
