# 建置進度追蹤（Progress）

## 最終進度表（2026-12-03）

以下為目前狀態；後續各階段原段落保留當時的驗證與審查歷史，舊「下一步」不代表目前仍停在 r3。

| 範圍 | 實作／驗收狀態 | 證據與剩餘工作 |
| --- | --- | --- |
| 階段 1–9 | **全部完成** | 各階段既有獨立審查紀錄保留 |
| 階段 10 r4 | **完成** | 原 r4 102 passed 封存於 WP3 被覆寫為 287 passed（22:10:28）；最終獨立封存 302 passed；T1–T21 含重啟全部通過，T16／T10 阻斷已修正；待最終獨立審查 |
| WP1 | **完成** | OWLv2 預設、tight-crop 1-NN、候選冪等性、E4／E5／E8 實測 |
| WP2／Stage 11 | **完成** | 人工點交確認、少於 3 張提示、範本提醒、面板回填與重整持久性、40 題同步 API |
| 零洩題 SPEC A01–A40 五模型評測 | **實測完成** | run 55：38/40、36/40；run 56：38/40、33/40，均達標；run 57 未達標，58／59 服務失敗，詳見下表 |
| 正式計畫書交付文件 | **完成** | test-report 第 11 節、REC-028、open-questions、summary、README 與證據雜湊同步 |
| 最終 Claude Opus 5.5 獨立審查 | **待執行** | 未宣稱通過；不修改任何既有審查報告 |
| 推送 GitHub | **待執行** | 本次未提交或推送 |

表 7 六大目標全部實測達標；完整來源生成時間、對照、限制及 SHA-256 見 `docs/test-report.md` 第 11 節與 `docs/summary.md`。此次文件整理不重新執行資料庫或瀏覽器寫入測試；歷史 Stage 8 日誌的舊雜湊引用亦已依磁碟實算更正，未改動日誌原件。


## WP3 收尾與五模型最新實測（2026-12-03，REC-028）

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

本文件記錄 SPEC 第 11.1 節十個建置步驟的進度、證據與獨立審查結果。

---

## 階段 1：環境建置（已完成並通過審查）
- **已完成項目**：
  - `docker-compose.yml`（PostgreSQL 16.16 + pgvector 0.8.7，專屬 volume `part_inspector_pgdata`，埠號 `127.0.0.1:28432`，隨機密碼僅存於 `.env`）
  - Python 3.11.18 虛擬環境（`backend/.venv`）與鎖定套件安裝（`torch==2.5.1+cu121` CUDA、`numpy==1.26.4`、`transformers==4.46.3`、`timm==1.0.11`、`disesfgewu-agent==1.7.0 @ 86c45dc`）
  - `backend/app/config.py`、`applog.py`、`errors.py`
  - `backend/app/db/models/`（拆分為 7 個檔案，各自 ≤ 126 行）、`session.py`、Alembic 初始遷移 `0001_initial`（19 一般表 + 6 向量表 = 25 張業務資料表 + HNSW cosine 索引）
  - `backend/app/main.py` 與 6 支路由空殼、`GET /api/health`
  - `frontend/` React 18 + Vite + TypeScript 空殼（`styles/{tokens,base,layout,components}.css`、`i18n/zh-TW.ts`、`api/client.ts`、6 頁面空殼，`npm --prefix frontend run build` 0 錯誤）
- **證據位置**：
  - `docs/test-report.md`（階段 1 章節：`pytest` 4 passed、`alembic check`、直連/代理/停機 500 實測、`npm run build`）
  - `docs/evidence/stage-1-app.log`（SHA-256 `6ae5898bd41141744c7f3f4b5182697d212a099e35a8f95bacdceb4b73074f99`）
  - `docs/evidence/stage-1-r2-app.log`（SHA-256 `737f4debd8982d2cbb585a870a416db5906823e2a5de6b123321f2603e2c4523`）
- **審查結果**：
  - `docs/reviews/stage-1.md`（22:36 遇 Claude Code 5 小時上限）
  - `docs/reviews/stage-1-r1.md`（31 項通過、3 項輕微不通過）
  - `docs/reviews/stage-1-r2.md`（17 項通過，r1 問題全數修正；新發現 `tokens.css` 寫死 `rgba` 與行數 2 項）
  - `docs/reviews/stage-1-r3.md`（5 項通過、0 項不通過；`npm --prefix frontend run build` 已於修正後實跑 0 錯誤）
- **下一步**：進入**階段 2**：下載並核對 T-LESS 資料集與模型權重（OWL-ViT、MobileSAM、DINOv2），實作 `backend/app/vision/embed.py` 與 `backend/scripts/import_tless.py`，完成 24 個已知類別、樣本特徵與工單匯入。

---

## 階段 2：T-LESS 下載核對、DINOv2 特徵與資料匯入（已完成並通過審查）
- **已完成項目**：
  - `backend/scripts/download_data.sh` 與 `download_models.sh`（下載並核對 T-LESS 3 個 zip、`train_primesense` 30 類、`test_primesense` 20 場景、`mobile_sam.pt`、`google/owlvit-base-patch32`、`dinov2_vits14`/`dinov2_vitb14` 與本機 Ollama `qwen2.5:7b`）
  - `backend/app/vision/{__init__.py, registry.py, embed.py, classify.py}`（純推論，嚴守不引用 `db` 或 `api`，留一法第 5 百分位數門檻、三判定與工單比對）
  - `backend/scripts/{tless_helpers.py, import_tless.py}`（匯入 24 類 `part_class` `class_id 25..48`、576 筆 `sample_image` 與 `sample_embedding_vits14`、24 筆 `class_prototype_vits14`、20 張工單 `W-0001..W-0020` 與 82 筆工單品項、`eval_manifest.json` 600 單一圖 0 重疊 + 200 場景圖 5 tune / 15 report；未見類別 `[2, 8, 18, 22, 28, 30]`；具外層 `log_error` traceback 與冪等重跑保護）
  - `backend/tests/{test_stage2_unit.py, test_stage2_data.py}`（`pytest -v` 12 passed）
- **證據位置**：
  - `docs/test-report.md`（階段 2 章節）
  - `docs/evidence/stage-2-app.log`（SHA-256 `33b3541a3ce90c54ecffa894999700a148ffcbf954939b93a92c52fe886c2a1f`）
  - `docs/evidence/stage-2-r2-app.log`（SHA-256 `1acaa7e4c0dd123404714ac5862ccc02eed4279faac27c411a787858f78ec512`）
- **審查結果**：
  - `docs/reviews/stage-2.md`（15 項通過、1 項 5-c 不通過）
  - `docs/reviews/stage-2-r2.md`（10 項通過、0 項不通過；12 項測試已於最終編輯後實跑通過）
- **下一步**：進入**階段 3**：實作完整影像流程（OWL-ViT 三種找法與包含抑制、MobileSAM 輪廓分割、遮罩裁切取特徵、相似檢索、未見零件分群、完整 `services/inspection.py`），實測 GTX 1060 6GB 三模型同時載入 VRAM 用量，並執行一次 SPEC 9.3 影像辨識評測（`scripts/run_eval.py`）。

---

## 階段 3：完整影像流程、VRAM 實測與 SPEC 9.3 評測（已完成並通過審查）
- **已完成項目**：
  - 於 `backend/.venv` 安裝並鎖定 `mobile-sam==1.0`（commit `f706ad9c4eb7f219c00d9050e46328518ffb65d2`），與既有 `torch==2.5.1+cu121`、`numpy==1.26.4`、`timm==1.0.11`、`transformers==4.46.3` 相容驗證。
  - `backend/app/vision/` 完整純推論模組（`registry.py`, `locate.py`, `segment.py`, `embed.py`, `classify.py`, `cluster.py`, `__init__.py`，各檔皆 ≤ 258 行，0 引用 `db`/`api`/`services`，0 訓練碼）：OWL-ViT 三種找法、NMS+包含抑制、>2000px 與縮小選項、範例框過小檢查、MobileSAM 單次編碼＋逐框解碼、遮罩外塗黑、未見零件 >= 0.8 分群與顯卡記憶體快照。
  - `backend/app/services/`（`__init__.py`, `vision_db.py` 238 行, `inspection_classify.py` 160 行, `inspection.py` 244 行）：實作 `register_uploaded_image`、`locate_parts_service`、`classify_parts_service`、`find_similar_service`、`inspect_scene_service`，嚴守 `log_db_write` 在 `db.commit()` 之後。
  - 實測 GTX 1060 6GB 三模型同時駐留 VRAM：`721.48 MiB` allocated / `742.00 MiB` reserved（總量 `6143.88 MiB`，無需卸載）；並執行不經助理之直接場景檢驗（`stage3-direct-demo`，`inspection_id=1`, `detection_id=1`, `masks/m_b957ae1be1_000.png`）。
  - 實作並執行 `backend/scripts/{eval_single.py, eval_scene_helpers.py, eval_scene.py, run_eval.py}`，產出完整 SPEC 9.3 8 項指標於 `data/tless/eval_results.json`（含 `dinov2_vits14`/`vitb14` vs 監督式 `resnet50` 少樣本、Top-1 檢索 `97.29%`、`tune`/`report` 分區、範例兩階段比較、200 場景工單比對及 70% 基準率揭露、暖機＋GPU 同步分階段耗時平均 `250.331 ms` / P95 `310.914 ms`）。
  - `backend/tests/test_stage3_vision.py`（全套 `pytest -v` **17 passed** in 31.71s）。
- **證據位置**：
  - `docs/test-report.md`（階段 3 章節）
  - `docs/evidence/stage-3-app.log`（SHA-256 `581a2fd74483d6ef38cc054bd1708ab470d75b1d5dea7e58a4e818aabb880865`）
  - `docs/evidence/stage-3-r2-app.log`（SHA-256 `076fd518d337a1ebada33852f358e32d3d967aef8ec03c60b89e8591f7de30d8`）
  - `data/tless/eval_results.json`
- **審查結果**：
  - `docs/reviews/stage-3.md`（僅 1 項 `5-4` 省略行數與標記格式不通過）
  - `docs/reviews/stage-3-r2.md`（11 項通過、**0 項不通過**）
- **下一步**：進入**階段 4**：實作唯讀服務與 API（`GET /api/classes`、`GET /api/classes/summary`、`GET /api/classes/{id}`、`GET /api/files/{path}` 嚴限 `data/` 內、`GET /api/inspections`、`GET /api/inspections/summary`、`GET /api/reports`）以及「零件類別」「檢驗紀錄」兩個前端畫面，依示意稿還原視覺與繁中 i18n，完成測試與 Opus 獨立審查。

---

## 階段 4：唯讀 API 與「零件類別」「檢驗紀錄」兩個畫面（已完成並通過審查）
- **已完成項目**：
  - `backend/app/services/{catalog.py (238L), reports_helpers.py (166L), reports.py (210L)}` 與 `errors.py`（`ERR_INVALID_FILE_PATH`、`ERR_INVALID_PERIOD`）：實作類別清單與摘要、混淆組合（門檻 `0.85`）、安全檔案沙箱 `resolve_safe_data_file`（嚴格阻擋穿越與符號連結逃逸）、期間檢驗清單（回傳純結構化 `details` 遵守 SPEC 3.2.2）、最常短少類別統計與 UTF-8 BOM CSV 報表下載。
  - `backend/app/api/{classes.py (42L), inspections.py (66L)}`：實作 SPEC 7.3（唯讀端點＋`/api/files/{path}`）與 SPEC 7.5（`/api/inspections/summary`、`/api/inspections`、`/api/reports`）。
  - `frontend/src/`（全數檔案皆 `< 245` 行、`tokens.css` 純 `:root` 變數、0 寫死色碼、0 `style=`、0 寫死中文或全形標點、0 假資料）：
    - `styles/{tokens.css, pages.css, inspections.css}`（長條使用原生 `<progress>`）
    - `i18n/zh-TW.ts`（含 `formatDetails` 與 `pagination.formatSummary`）
    - `api/{classes.ts, inspections.ts}`
    - `components/{ClassDetailCard.tsx, ShortagesCard.tsx}`、`pages/{ClassesPage.tsx, InspectionsPage.tsx}`、`App.tsx`（含 `detailReqSeq` 防競態、載入／空狀態／失敗重試三種狀態）。
  - `backend/tests/test_stage4_readonly.py`（全套 `pytest -v` **20 passed** in 31.89s；`npm --prefix frontend run build` 通過 0 錯誤；透過 Vite 代理實測 8 支端點與停機 500）。
- **證據位置**：
  - `docs/test-report.md`（階段 4 章節）
  - `docs/evidence/stage-4-app.log`（SHA-256 `feb3f604f7d72722ecd350077906988ca98c7fe22a6d11c4c55be9916a73fca7`）
  - `docs/evidence/stage-4-r2-app.log`（SHA-256 `83eee25b762575afc77c5a86585d2aed2f5d6f4229c68a89e04d4eb837ca72cd`）
- **審查結果**：
  - `docs/reviews/stage-4.md`（2 項不通過：結構化明細 `summary`、測試日期依賴；另有 4 項小建議）
  - `docs/reviews/stage-4-r2.md`（12 項通過、**0 項不通過**）
- **下一步**：進入**階段 5**：實作 MCP 伺服器與八個工具（`backend/app/agent/mcp_server.py`），依 `disesfgewu-agent` v1.7.0 規格與 SPEC 第 6 節自動寫入 `tool_call`（`attempt_no`、`duration_ms`、`error_reason`、`fix_hint`）、覆蓋全部 9 種失敗情況、支援停用工具封鎖、修改資料工具進入 `approval(pending)` + `tool_call(held)` 等待機制，並逐一以直接呼叫實測（含失敗與重試）。

---

## 階段 5：MCP 伺服器與八個工具（已完成並通過審查）
- **已完成項目**：
  - `backend/app/errors.py`（162 行）：新增 `ERR_MAX_RETRIES_EXCEEDED`、`ERR_APPROVAL_DENIED`、`ERR_APPROVAL_TIMEOUT`、`ERR_CANDIDATE_ALREADY_DECIDED`。
  - `backend/app/services/` 共用服務拆分（全檔皆 `<= 238` 行）：`expected_list.py`（89 行，查工單與最接近 3 編號建議，並整合至 `inspection.py`）、`tool_audit.py`（201 行，停用檢查、重試追蹤、參數遮罩、`tool_call` 寫入與查詢）、`sample_ops.py`（161 行，遮罩裁切存樣與代表特徵重算）、`candidate.py`（145 行，太像既有類別檢查與核准建類）、`approval.py`（149 行，寫入型工具等待／核准／拒絕／10 分鐘逾時機制）。
  - `backend/app/agent/`（全檔皆 `<= 273` 行，0 直接寫庫）：`__init__.py`、`tool_schemas.py`、`mcp_runner.py`、`mcp_server.py`（繼承 `MCPServer` 動態依 `tool_setting.enabled` 過濾 `tools/list`，註冊 8 個 SPEC 6.1 工具並提供 stdio JSON-RPC 入口）。
  - `backend/tests/{stage5_helpers.py, test_stage5_mcp.py}` 與 `backend/scripts/verify_stage5_mcp.py`：`pytest` **25 passed** in 42.59s；`verify_stage5_mcp.py` 實測真實 `MCPClient` stdio 握手、8 工具、9 種失敗與縮小重試、停用封鎖、重試 3 次上限與核准／拒絕／逾時全部通過。
- **證據位置**：
  - `docs/test-report.md`（階段 5 章節）
  - `docs/evidence/stage-5-app.log`（SHA-256 `b6de9e26bb039a15cd37d1d770a2255152ba90a38cae21eeb8c98810d37090e1`）
  - `docs/evidence/stage-5-r2-app.log`（SHA-256 `7e348795c113add0eefbff292f0fc911de0b5b451ba1a86e355dcaaac7c60b14`）
  - `docs/evidence/stage-5-r3-app.log`（SHA-256 `5d603ba083e7560b61dbd0b7b67c220a1f746fc7aa1b293a37ba02e585464f6e`）
- **審查結果**：
  - `docs/reviews/stage-5.md`（26 項通過、5 項不通過 D1–D5、1 項無法驗證）
  - `docs/reviews/stage-5-r2.md`（9 項通過：D1/D2/D3/D5 等；僅 D4 剩餘 `tool_setting` 更新與連鎖刪除子表未記日誌）
  - `docs/reviews/stage-5-r3.md`（**D1–D5 全數通過、0 項不通過**；`-m app.agent.mcp_server` 警告消除、SHA-256 與 162 行逐字相符、資料庫三方一致）
- **下一步**：進入**階段 6**：實作助理客戶端（`backend/app/agent/client.py` + `events.py`，串接 `disesfgewuAgent.AgentClient` 與 `PartInspectorMCPServer` / SPEC 6.5 系統提示）、先啟動並驗證本機 Ollama `qwen2.5:7b`（依 SPEC 11.2 實測工具呼叫與速度並記錄差異）、實作 `backend/app/api/chat.py`（上傳、對話、訊息、SSE 即時步驟、檢驗細節、點選找相同、核准/拒絕），以及完成「問助理」前端畫面與核准卡片。

---

## 階段 6：本機對話助理、問助理畫面與即時核准流程（已完成並通過審查）
- **已完成項目**：
  - `backend/skills/skills.json`（空白索引 `{}` 避免載入預設 skill）、`backend/app/config.py`（純 CPU Ollama 預設改為 `qwen2.5:3b`，見 `OQ-019`）與 `backend/app/errors.py`（222 行，補齊全部階段 6 `ERR_*` 常數）。
  - `backend/app/applog.py`（269 行，放行整數／浮點 `*_tokens` 計數欄位同時維持字串密鑰遮罩）與 `backend/app/services/tool_audit.py`（279 行，新增 `summarize_tool_step` 步驟白話摘要）。
  - `backend/app/agent/`（全檔 `< 300` 行，0 直接寫庫）：`prompt.py`（113 行，SPEC 6.5 繁中系統提示與動態上下文）、`events.py`（153 行，`ConversationEventBus` 記錄 `sse.*` 並以 `AppLlmAuditBridge` 記錄具名 `tool_calls` 與 token 用量）、`client.py`（255 行，`InProcessMCPBridge` + `AgentClient(onApprove=None)`）、`mcp_runner.py` / `mcp_server.py`（各 294 行）。
  - `backend/app/services/`（全檔 `< 300` 行）：`chat.py`（251 行）、`chat_helpers.py`（271 行）、`chat_inspections.py`（207 行）、`chat_models.py`（165 行，含 Ollama `supports_tools` 能力偵測）、`approval.py`（232 行）、`candidate.py`（157 行）與 `backend/app/api/{chat.py (135L), inspections.py (89L)}`。
  - `frontend/src/`（全檔 `<= 290` 行，0 `style=`、0 硬編碼色碼與元件中文）：`styles/{tokens.css, chat.css}`、`i18n/{chat.ts, zh-TW.ts}`、`api/chat.ts`、`hooks/useChatSession.ts`、`components/{ChatPhotoCard.tsx, ChatApprovalCard.tsx, ChatMessageList.tsx}`、`pages/ChatPage.tsx`（含 SVG `viewBox` 偵測框、`find-same` 額外綠框、核准互動卡與刪除對話確認）。
  - **實機與自動化驗證**：`pytest` 全套 **29 passed**（`83.08s`）、`vite build`（57 modules）0 錯誤；`verify_stage6_browser.py`（Playwright Chromium `1440x960`）於真實 Ollama + Uvicorn + Vite 上完成上傳場景、點框找相同、候選拒絕（`approval_id=76`）、核准建類（`approval_id=77` → `類別 76`）與刪除對話並復原基準資料。
- **證據位置**：
  - `docs/test-report.md`（階段 6 章節）
  - `docs/evidence/stage-6-app.log`（SHA-256 `08a079ec5a25cc614febb6df2569049b8e530d960132bcb2170456b17a3ade1d`）
  - `docs/evidence/stage-6-r2-app.log`（SHA-256 `874f34ab70a8b48d382705e9fe93d7a5d0ae7c8f4fc88929d2a969481fa01ec8`）
  - `docs/evidence/stage-6-r3-app.log`（SHA-256 `910d74849c44e81246fe77cc48300b91eb0eefc468a7338a506e362e0592e554`）
  - `docs/evidence/screenshots/stage-6-*.png`（5 張實機截圖）
- **審查結果**：
  - `docs/reviews/stage-6.md`（9 項不通過：`1.5`、`2.3`、`2.4`、`2.5`、`4.5/4.6/4.7`、`4.12` 等）
  - `docs/reviews/stage-6-r2.md`（8/9 項通過；僅剩 `1.5` 2 處硬編碼與 `N1` `tool_calls` 折疊）
  - `docs/reviews/stage-6-r3.md`（前次 `1.5`、`N1` 及 `N2–N4` 全數通過、**0 項不通過**；已同步更新 `OQ-020`）
- **下一步**：進入**階段 7**：實作「新類別核准」頁面（SPEC 第 7.4、8.6 節與示意稿 `page_3.html`），包含 `GET /api/candidates`、`GET /api/candidates/{id}`、`POST /api/candidates/{id}/{approve,merge,reject}`、側欄／頂部統計、相似度進度條、與現有類別並排比較、三種處置操作與「問助理」角標聯動，完成實測與 Opus 獨立審查。

---

## 階段 7：「新類別核准」API 與前端畫面（已完成並通過審查）
- **已完成項目**：
  - `backend/app/errors.py`（234 行，新增 `ERR_INVALID_CANDIDATE_STATUS`、`ERR_NO_MERGE_TARGET`）、`services/candidate.py`（290 行，新增 `merge_candidate_service`、`reject_candidate_service` 及 `_sync_pending_approvals_for_candidate`）、`services/candidate_queries.py`（297 行，`list_candidates_service`、`get_candidate_detail_service` 與即時前 3 最相近已知類別）、`api/candidates.py`（56 行）。
  - `frontend/src/`（全檔 `< 300` 行，0 `style=`、0 硬編碼色碼與元件中文）：`styles/{tokens.css, candidates.css}`、`api/candidates.ts`、`i18n/{candidates.ts, zh-TW.ts}`、`hooks/useCandidatesPage.ts`、`components/CandidateDetailPanel.tsx`、`pages/CandidatesPage.tsx`、`App.tsx`、`main.tsx`。
  - `backend/tests/test_stage7_candidates.py`（295 行，全套 `pytest` **32 passed** in `78.21s`、獨立重跑 **3 passed** in `29.15s`，執行前後資料庫 8 項計數完全不變、磁碟 `data/uploads/` 0 殘留檔案）；`tsc --noEmit` 與 `vite build`（62 modules，0 錯誤）。
  - `backend/scripts/verify_stage7_browser.py`（263 行）：Playwright Chromium `1440x960` 完成真實 T-LESS DINOv2 候選清單載入、核准建類（`類別 82`）、2 張照併入（`sample_count=3`）、不建立與空待核准分頁、4 分頁篩選與側欄角標聯動，並完整清理還原乾淨基準。
- **證據位置**：
  - `docs/test-report.md`（階段 7 章節）
  - `docs/evidence/stage-7-app.log`（SHA-256 `c19b00d907b32b34e2e937a68c37b0afa381b15c8b3b35efba155825e824ad23`）
  - `docs/evidence/stage-7-r2-app.log`（SHA-256 `16fd44491021b1be972da60f71c71284e97339fef69e9e5d8b3113ad24ff86a1`）
  - `docs/evidence/stage-7-r3-app.log`（SHA-256 `9cced0023fe3fa85d1690583d46ccdc42fecb02744f4227432de6e057fc539a8`）
  - `docs/evidence/screenshots/stage-7-*.png`（5 張實機截圖）
- **審查結果**：
  - `docs/reviews/stage-7.md`（1 項不通過 `4-5`、1 項無法驗證 `4-3`）
  - `docs/reviews/stage-7-r2.md`（`4-5` DB 與 `4-3` 皆通過；新發現 `4-5a` 回滾測試留暫存上傳檔）
  - `docs/reviews/stage-7-r3.md`（**5 項全部通過、0 項不通過、0 項無法驗證**；資料庫與磁碟皆確認零殘留）
- **下一步**：進入**階段 8**：完成兩個流程 Skill（`scene-inspection.md`、`add-class.md`）與 `AgentClient` + NVIDIA Nemotron Embedding 串接、實作 `GET /api/tools`、`PATCH /api/tools/{name}`、`GET /api/tool-calls`、`GET /api/skills` 及「助理能做的事」前端畫面（SPEC 6.4、7.6、8.8、`page_5.html`），完成實測與 Opus 獨立審查。

---

## 階段 8：兩個流程 Skill、NVIDIA Nemotron Embedding 與「助理能做的事」畫面（已完成並通過審查）
- **已完成項目**：
  - `backend/skills/`：`scene-inspection.md`（22 行）、`add-class.md`（22 行，r2 補上禁輸出英文工具名規則）、`skills.json`（含 `nvidia/nemotron-3.5-embed-1b` 2048 維快取向量）與 `skills_empty.json`（`{}` 供 `with_skills=False` 對照）。
  - `backend/app/agent/client.py`（264 行，支援 `with_skills: bool = True`、`ensure_embedding_env()` 與 `matched_skills` 紀錄）、`backend/app/errors.py`（240 行，`ERR_INVALID_TOOL_CALL_STATUS`）、`backend/app/services/tools_mgmt.py`（242 行，`list_tools_service`、`toggle_tool_service`、`list_tool_calls_api_service`、`get_skills_loader`、`list_skills_service`）與 `backend/app/api/tools.py`（55 行）。
  - `frontend/src/`（全檔 `< 300` 行，0 `style=`、0 硬編碼色碼與元件中文）：`styles/{tokens.css, tools.css}`、`api/tools.ts`、`i18n/{tools.ts, zh-TW.ts}`、`components/{ToolActionsPanel.tsx, RecentFailuresPanel.tsx, SkillsWorkflowPanel.tsx}`、`pages/ToolsPage.tsx`、`main.tsx`。
  - **實機與自動化驗證**：`pytest` 全套 **36 passed** in `83.70s`；`tsc --noEmit` 與 `npm --prefix frontend run build`（68 modules）0 錯誤；`verify_stage8_browser.py`（114 行）Playwright Chromium 實測通過、產出 3 張截圖（`docs/evidence/screenshots/stage-8-*.png`），NVIDIA Nemotron 實測比對分數 `scene-inspection=0.5126`、`add-class=0.7049`。
- **證據位置**：
  - `docs/test-report.md`（階段 8 章節，`REC-019`）
  - `docs/evidence/stage-8-app.log`（SHA-256 `f8a3493c0948d94bda485808c39319afb0925f58e40e92548034b31c7419d911`）
  - `docs/evidence/stage-8-r2-app.log`（SHA-256 `06c8e8199cf35fcb3d8d8ee203988fc07572e2a6286fc6c134bf60e1c1a5b90b`）
  - `docs/evidence/screenshots/stage-8-*.png`（3 張實機截圖）
- **審查結果**：
  - `docs/reviews/stage-8.md`（1 項不通過：`add-class.md` 缺禁輸出英文工具名稱規定）
  - `docs/reviews/stage-8-r2.md`（**4 項全部通過、0 項不通過、0 項無法驗證**；資料庫三方一致、0 殘留）
- **下一步**：進入**階段 9**：實作「模型設定」頁面（SPEC 4.5、4.8、7.7–7.9、8.9、9.4 與 `page_6.html`），包含 Fernet 金鑰加密管理、三家雲端與本機模型清單讀取與切換、影像特徵模型重算確認、5 題助理評測流程與前端畫面，完成實測與 Opus 獨立審查。

---

## 階段 9：「模型設定」頁面、金鑰加密、三家服務清單與評測（已完成並通過審查）
- **已完成項目**：
  - 後端：`errors.py`（288 行，補齊 8 項階段 9 `ErrorSpec`）、`config.py`（108 行，`.env` API／加密主密鑰優先於 shell 環境變數且將環境 `NVIDIA_API_KEY` 納入遮罩）、`applog.py`（269 行，放行 `has_key` 布林欄位）、`main.py`（190 行，啟動同步 `eval_task` 及收尾中斷評測，並對 `?poll=1` 靜音）、`services/{credentials.py (214L), provider_fetch.py (165L), model_listing.py (254L), model_activation.py (260L), eval_tasks.py (193L), evaluation.py (292L), chat_models.py (169L), tool_audit.py (282L), inspection.py (248L), inspection_classify.py (176L)}`、`api/models.py`（106 行）、`backend/eval/tasks/default_tasks.json`（5 類各 1 題）。
  - 前端（全檔 `<= 244` 行、0 `style=`、0 硬編碼色碼與元件中文、`.models-item-btn-active:disabled`／`.models-btn-using:disabled` 維持 `opacity: 1` 對比 ≥ 7.5:1）：`styles/{tokens.css, models.css, models-eval.css}`、`api/models.ts`、`i18n/{models.ts, zh-TW.ts}`、`hooks/{useProviderKeyActions.ts, useModelsPage.ts}`、`components/{ProviderKeySection.tsx, ChatModelsPanel.tsx, ModelEvalPanel.tsx, FeatureModelsPanel.tsx}`、`pages/ModelsPage.tsx`、`main.tsx`。
  - 測試衛生與驗證：`backend/tests/conftest.py`（全測試前後自動還原資料庫）、將 `test_stage5_mcp.py` 拆分為 `test_stage5_mcp.py`（199 行）與 `test_stage5_mcp_approval.py`（183 行）、`test_stage9_models_eval.py`（277 行，回滾交易驗證範圍清理與 `incomplete` 評測＋全檔機密掃描）；全套 `pytest backend/tests/ -v` **41 passed** in `94.02s`，前後唯讀資料庫快照 100% 相同；`tsc --noEmit` 與 `vite build`（77 modules）0 錯誤；`verify_stage9_browser.py`（含本機 Ollama `200 OK`、T11/T12/T13/T21、雙模型評測與 `dinov2_vitb14` 重算）通過。
- **證據位置**：
  - `docs/test-report.md`（階段 9 章節 9.1–9.7，含 `REC-020`–`REC-022` 如實揭露）
  - `docs/evidence/stage-9-app.log`（SHA-256 `b67c55388b2f8cd5add458a7baae577f94ad3787acd3d01fc0857c1b5b4eef93`）
  - `docs/evidence/stage-9-r2-app.log`（SHA-256 `8fc5d318acc12c748f571f5c2fdd71298d3860f2d622a42a19150a79844a1133`）
  - `docs/evidence/stage-9-r3-app.log`（SHA-256 `b5f476290f343f2730dc0603d1c773a69850d482a73229ca0c3ded4aa9b8d2e3`）
  - `docs/evidence/screenshots/stage-9-*.png`（7 張實機截圖）
- **審查結果**：
  - `docs/reviews/stage-9.md`（8 項不通過、4 項無法驗證）
  - `docs/reviews/stage-9-r2.md`（初審 8 項不通過全數通過；新發現 N1–N3 不通過）
  - `docs/reviews/stage-9-r3.md`（**N1–N3 及先前 8 項全部通過、0 項不通過**，全檔 < 300 行、機密掃描 0 命中、前後唯讀資料庫對帳完全相同）
- **下一步**：進入**階段 10**：實作刪除樣本功能（`DELETE /api/samples/{id}`、最後一張樣本 409 保護與「零件類別」刪除操作）、以真實瀏覽器完整執行並記錄 **T1 至 T21** 全部流程測試（含 T14 重啟持久化）、依 `README.md` 驗證乾淨環境啟動、撰寫總審查（`stage-final.md`）與誠實 `docs/summary.md`。

---

## 階段 10：刪除規則、T1–T21 全流程測試與乾淨環境重啟驗證（r3 已實測與取證；審查第三次未過，依 SPEC 12.6.4 暫停交專案負責人）
- **已完成項目**：
  - 樣本刪除與保護（SPEC 4.8）：`backend/app/services/sample_ops.py`（`delete_sample_service`，含 `PartClass` `SELECT ... FOR UPDATE` 鎖定、清空 `VECTOR_TABLES_BY_MODEL` 全模型向量與歸零殘留原型、退回單張原型門檻為 `0.75`、僅刪除 `source='user'` 磁碟檔、剩餘 `<= 1` 張回 409 `last_sample_cannot_delete`）；`backend/app/api/classes.py`（`DELETE /api/samples/{sample_id}`）與前端「零件類別」刪除操作及最後一張保護提示（`ClassDetailCard.tsx`、`ClassesPage.tsx`、`i18n/zh-TW.ts`）。
  - 穩定性與安全修正：
    - `backend/app/api/chat.py` & `backend/app/services/chat.py`：移除 SSE `/events` 之 `Depends(get_db)` 長佔連線池問題（`ensure_conversation_exists_service` 短生命 session 驗證＋keepalive `request.is_disconnected()`）。
    - `backend/app/vision/classify.py`：新增 `MAX_LOO_THRESHOLD = 0.90` 防止同圖重複樣本鎖死新類別門檻（修正 r1 B2 / T5）。
    - `backend/app/services/vision_db.py`、 `backend/app/vision/locate.py`、`backend/app/services/inspection.py`：新增 `_tight_crop_foreground` 樣本去黑邊、`MAX_EXAMPLE_BOX_AREA_RATIO = 0.85` 整圖退化框過濾、`[vision.locate.confirm]` 日誌與確認分數／類別落盤（修正 r2 Blocking #1 / T16）。
    - `backend/app/agent/mcp_server.py`：`classify_parts` 帶入 `expected_list_code` 時強制檢查 `check_tool_enabled(db, 'get_expected_list')` 阻斷跨工具繞過停用限制（修正 r2 Blocking #5 / T10）。
  - 腳本與自動化測試：`backend/tests/test_stage10_delete.py`（5 項測試，涵蓋全模型向量、dataset 保留檔、`MAX_LOO_THRESHOLD`、最後一張 409、T20 稽核保留、T21 409、跨工具停用保護與全 `try/finally` 清理）；`backend/scripts/{stage10_ui_helpers.py, verify_stage10_part1.py, verify_stage10_part2.py}`。
- **證據位置**：
  - `docs/test-report.md`（階段 10 r3 章節，654 行日誌 `VERBATIM_CHECK_OK`、T1–T21 逐條精確主鍵 SQL 與 `grep -F` 指令）
  - `docs/evidence/stage-10-app.log`（SHA-256 `99b8c293ae9326563365f689943157609ff661b38292f3c3681a379f3b08305e`）
  - `docs/evidence/stage-10-r2-app.log`（SHA-256 `ddfa7d38182061cf71d398b418b9aa15623e2f6a55bb0bfe53999665dfbb7047`）
  - `docs/evidence/stage-10-r3-app.log`（2,966 行，SHA-256 `6bddd47ddae33cc890fba94d80cae5bf319f05ac4fe0be5c34ced310ef44332e`）
  - `docs/evidence/stage-10-r3-pytest.txt`（114 行，SHA-256 `aada1d400b8d263b5b3cc1f8f73bb4f115eca37b9338f791ca0f2d98084448c1`，含 `46 passed, 13 warnings in 87.50s` 與 26 張 public 表 `DB_SNAPSHOT_IDENTICAL`）
  - `docs/evidence/screenshots/t01.png`–`t21.png`、`t13_models.png`、`t14_classes.png`（23 張實機截圖）
  - `ENV_SECRET: []`、`SECRET_LEAKS_DOCS: []`、`RULE_VIOLATIONS: []`、`tsc`/`vite build` 0 錯誤、`CLEAN_STARTUP_READY_AFTER=27s`（`GET /api/health` 200、`GET /` 200）
- **審查結果**：
  - `docs/reviews/stage-10.md`（Opus 初審：`不通過` B1–B6）
  - `docs/reviews/stage-10-r2.md`（Codex `gpt-6.1-sol` HIGH：`不通過`，Blocking #1–#5 + 5 項建議）
  - `docs/reviews/stage-10-r3.md`（Codex `gpt-6.1-sol` HIGH：**`結論：不通過`**。Blocking #2 T3/T4/T5、#3 T20、#4 T11、清理／T21 恢復、654 行日誌逐字一致、行數與機密掃描皆**通過**；僅餘 **Blocking #5** 省略 `expected_list_code` 時 `classify_parts` 仍沿用既有 `inspection.list_id` 比對工單，以及 **Blocking #1** T16 `000002/000003` 真值僅 1 個物件 7 卻因低分群組大框 `(173,97,350,363)` 包住高分真框 `(265,258,255,197)` 等導致過計為 2 `known`/3 候選）。
- **下一步（觸發 SPEC 12.6.4 停機條款）**：因 Blocking #1（T16 範例尋物）已於 `stage-10.md`、`stage-10-r2.md`、`stage-10-r3.md` 連續三次審查未通過，依規格「同一項目來回超過三次仍未通過，停下來交給專案負責人」及使用者期限／額度指示，完整將實況、兩項剩餘 Blocking 與 SPEC 修改建議寫入 `docs/summary.md`，等待專案負責人裁決是否由 Codex 接手修補 Blocking #5 與群組母框反向抑制（並放寬或保留 T16 誠實評估）後再進入 `stage-final.md`。

### 本次收尾驗證

`backend/scripts/verify_final_evidence.py` 為唯讀檢核，不載入設定或開啟 .env；執行方式：`python3 backend/scripts/verify_final_evidence.py --review-baseline /tmp/stage-final-r2-review-baseline.json`。baseline 為本次開始修改前擷取的 reviews 全目錄檔名與 SHA-256 清單；可檢出新增、刪除及內容變動，不把未追蹤檔的 git diff 當作零異動證明。

本輪以唯讀核驗腳本重新確認 r4 327 行引用逐字相同、省略行數合計 2,487 行、五份文件 SHA-256 與實檔對應、200 筆逐題結果與原日誌一致（run 58–59 另列校正值），並檢查 Python 檔 <300 行、已知金鑰格式與程序環境金鑰零命中、reviews 全目錄與修改前 baseline 相同。實際計數見本輪核驗輸出；舊 `docs/evidence/final-evidence-check.txt` 保留歷史內容，不代表本輪結果。密鑰掃描不讀取 .env，也不宣稱涵蓋任意未知格式。

證據溯源更正：`docs/evidence/stage-10-r4-pytest.txt` 原 r4 **102 passed**（`e6dbcf1b…`）於 WP3 重跑期間 **2026-12-03 22:10:28** 被覆寫為 **287 passed**（`3899bda6…`），已失去原 r4 封存內容。最終全套結果另存 `docs/evidence/stage-final-pytest.txt`：**302 passed, 13 warnings in 104.92s**；前後 26 表列數快照一致（`FINAL_DB_SNAPSHOT_IDENTICAL`，另存 `/tmp`）。先前 180 passed in 35.04s 僅為未封存 stdout 的執行回報。完整來源與限制見本文末段最終 r2 更正。

## 最終 r2 修正（REC-029）

證據溯源更正：`docs/evidence/stage-10-r4-pytest.txt` 原為 r4 的 **102 passed**（歷史審查記錄 SHA-256 前綴 `e6dbcf1b…`）；WP3 重跑期間於 **2026-12-03 22:10:28（UTC+08:00）被覆寫更新為 287 passed, 13 warnings in 101.61s**（現值前綴 `3899bda6…`）。原 r4 輸出已被覆寫，不能以現檔追認 102 passed，也不能再宣稱 WP3 未重跑整合測試或原始證據全未改動。

最新全套 pytest 已另行獨立封存於 `docs/evidence/stage-final-pytest.txt`：**302 passed, 13 warnings in 104.92s**。最終測試前後 `/tmp/final_pytest_snap_before.txt`、`/tmp/final_pytest_snap_after.txt` 各 26 表列數逐位元相同，核驗標記為 `FINAL_DB_SNAPSHOT_IDENTICAL`；這只證明列數快照相同，不保證全部欄位未變。快照為另存暫存檔，標記與快照不在 pytest 封存 stdout 內。

方法學限制、潛在樂觀偏差與資料防洩漏稽核揭露完整列於 `docs/summary.md`、`docs/test-report.md`、`docs/record.md` REC-029 與 `docs/open-questions.md`；E1–E4 非 clean holdout 無偏估計，run 57 混有限流失敗，不能直接當作模型能力。

最終快照另存來源：`/tmp/final_pytest_snap_before.txt`、`/tmp/final_pytest_snap_after.txt`（各 26 行）實算 SHA-256 均為 `10504cb4a5edff40db87be5a451ad761cf35e82e95bc0d3bcf6cb0a3ae2652e7`；暫存檔可能被後續執行覆寫，不能替代永久封存證據。
