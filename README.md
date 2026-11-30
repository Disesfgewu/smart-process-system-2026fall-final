# EvoSkill-MCP

EvoSkill-MCP 是一個面向智慧加工產線的異常檢驗與技能蒸餾原型系統。當產線換線後出現系統尚未見過的新瑕疵時，初始檢驗只會回傳無法判定，避免盲猜。工程師複判一次並框出瑕疵影像範本後，系統會結合視覺範本、異常感測條件與製程文件檢索語句，將經驗蒸餾為一份 `SKILL.md` 文件。該技能須通過自動化安全掃描與 L2 人工核准（MCP Elicitation；終端機 `evoskill demo` 例外，為自動核准的評測模式）才能熱發佈至 PostgreSQL；後續遇到同類工件時，系統即可動態展開技能依賴圖（Skill DAG）並經由 MCP 工具完成檢驗與全程稽核。

## 架構一覽

整個系統收斂為單一分層 Python 套件 `src/`、一份原生 ES modules 前端 `frontend/` 與一個 PostgreSQL（pgvector）容器。依賴方向只能由上往下：`main → api → services → db`；`core` 與 `schemas` 可被任何層使用：

```text
瀏覽器 (frontend/index.html，/static 提供 css/ 與 js/)
   │  REST + SSE (http://127.0.0.1:8791)
   ▼
FastAPI (src/api/app.py + src/api/routes/*.py)
   │  RunManager (src/services/inspection/runs.py) 呼叫 inspect / distill / ticket
   ▼
Harness (src/services/inspection/harness/) ──► Reasoner (src/services/llm/：RuleReasoner / LlmReasoner + CliLlmRouter)
   │  MCP streamable-HTTP (http://127.0.0.1:8790/mcp)
   │  含 L2 Elicitation 人工核准回呼
   ▼
FastMCP Server (src/api/mcp/server/：app.py 組裝、每個工具一檔；稽核裝飾器在 src/api/mcp/audit.py)
   ├── tools: oneshot_visual_locate / query_sensor_and_rag / distill_and_publish_skill / open_maintenance_ticket
   ├── resource: skill://machining/{name}/SKILL.md
   ├── VisionBackend (src/services/vision/：模板比對／PatchCore 式，registry 依名稱選擇)
   ├── Embedder (src/services/embedding/：HashEmbedder / OpenAIEmbedder)
   └── Skills & Safety (src/services/skills/、src/services/safety.py、src/services/sensors.py)
   │
   ▼
Repositories (src/db/repos.py) ──► PostgreSQL 16 + pgvector (localhost:5433，10 張資料表，src/db/schema.sql)
```

目錄與職責：

```text
src/
  main.py            # 唯一進入點：子命令登錄表（seed, mcp, api, demo, ablation, redteam, fetch-dataset, index-images, batch, calibrate, train-prompt, compare, bench-vision, bench-vlm）與 main()
  cli/               # 進入點層的 Command 類別，每組一檔：base.py（Command 介面、--spec-file 合併、可取消執行、結束碼）、servers.py（seed/mcp/api）、datasets.py（fetch-dataset/index-images）、job_options.py（工作命令共用參數與規格驗證）、jobs.py（batch/calibrate）、training.py（train-prompt）、evaluation.py（demo/ablation/redteam/compare/bench-*）
  container.py       # 組裝層：Container 延遲組裝 repos、embedder、reasoner、vision registry（只被進入點層使用）
  core/              # config.py（Settings，EVOSKILL_ 前綴）、errors.py、logging.py（setup_logging）、version.py
  schemas/           # 不落地的值物件與 API DTO：common.py、inspection.py、skill.py、api.py
  db/                # models/（10 張表的實體，每個聚合一檔；含包裝實體的 RagHit、SensorRagResult、InspectionAnswer、PublishResult）、mappers.py、repos.py（SQL 只在此）、schema.sql
  services/
    inspection/      # _mcp_client.py（MCP 連線、命中規則等共用函式）、runs.py（RunManager）
      harness/       # 唯一 MCP client：core.py（Harness：inspect/distill/revise_skill/open_ticket）、client.py（MCP session、風險檢查的工具呼叫、L2 Elicitation）、nodes.py（技能圖展開與單一節點執行）、recheck.py（VLM 複判與判定規則）、verdict.py（decide_verdict 與結果彙總）、events.py（事件內容）、publish.py（distill 與 revise 共用的發佈步驟）
    skills/          # parser.py、graph.py、compaction.py、audit.py、factory.py
    llm/             # providers.py（ProviderRegistry、LlmSelectionStore）、command_policy.py（命令範本的佔位符與 CommandPolicy 檢查）、router.py（CliLlmRouter）、vlm_response.py（回應解析）、decision.py、observations.py（ObservationCache）
      reasoner/      # base.py（Reasoner 協定、VisualCheckMeter）、wording.py（判定用語與證據敘述）、rule.py（RuleReasoner）、prompts.py（所有提示詞建構；快取鍵依賴其文字）、llm.py（LlmReasoner）、switchable.py（SwitchableReasoner、pin_reasoner）、factory.py（get_reasoner）
    vision/ embedding/
    datasets/        # catalog.py（DatasetCatalog）、process_map.py（製程↔資料集類別對應，讀 config/process_datasets.json）、references.py（參考圖策略 fixed／nearest，與線上最近鄰查詢 OnlineNearestReference）、embeddings.py、splits.py、download.py、mvtec_loco.py
    seeding/         # seeder.py（seed 流程、文件分塊、基礎技能、manifest）、_io.py（下載與影像共用函式）
      sources/       # 每個資料來源一檔：base.py（DatasetSource 協定、DEFAULT_SEED、allocate_slice_counts）、tl_caxton.py（TlCaxtonSource）、mvtec_loco.py（MvtecLocoSource）；__init__.py 的 SOURCES 登錄表
    safety.py sensors.py
    evaluation/      # demo.py、ablation.py、redteam.py（語料、隔離資料庫、執行）、redteam_summary.py（結果模型、彙總、終端摘要）、redteam_corpus.json、calibration.py、compare.py、intervals.py、benchmarks/（base.py 樣板；vision.py（VisionBenchmark、build_methods）、vision_datasets.py、vision_methods.py（介面、模板比對、PatchCore）、vision_dinov2.py（DINOv2 方法）；vlm.py（run_evaluation、CLI 與對外名稱）、vlm_benchmark.py（VlmBenchmark）、vlm_prompts.py（資料模型與提示策略）、vlm_sampling.py（抽樣與防洩漏檢查）、vlm_clients.py（VLM 用戶端、單樣本評估、指標）、vlm_patchcore.py（PatchCore 評分、V3 裁切、基準列））
      batch/         # 批次測試：resolve.py（規格解析）、scoring.py（評分策略註冊表）、local.py（本機評分器與分數快取）、vlm.py（VLM 階段與呼叫預算）、runner.py（BatchRunner）、metrics.py、reports.py（報告檔與終端摘要）、jobs.py（各工作共用的 id、報告與事件檔）
      jobs/          # 工作子行程：base.py（JobKind 策略介面、工作紀錄）、batch.py／training.py／calibration.py（各工作種類）、manager.py（JobManager：子行程生命週期、事件檔追蹤、SSE 重播；JOB_KINDS 登錄表）
      prompt_training/  # Prompt 訓練：spec.py（dev/holdout/校正集與預算）、candidates.py（候選審核、獎勵、錯誤樣本）、scoring.py（候選經 BatchRunner 評分）、trainer.py（PromptTrainer 迴圈）、reports.py（報告與摘要）
  api/               # app.py、deps.py、routes/、mcp/
    mcp/             # audit.py（稽核裝飾器）、server/：app.py（build_server 組裝與相依注入）、common.py（ToolDeps、UUID 解析、風險閘門、L2 Elicitation）、locate.py（oneshot_visual_locate；對應到資料集類別時附最近鄰良品參考）、sensor_rag.py（query_sensor_and_rag）、publish.py（distill_and_publish_skill）、ticket.py（open_maintenance_ticket）、resources.py（skill:// 資源）
tests/               # 鏡像 src/ 的分層：tests/core、tests/schemas、tests/db、tests/services/...、tests/api、tests/test_main.py
results/             # 評測輸出 JSON
logs/app.log         # 預設日誌檔（已列入 .gitignore）
```

## 前置需求

- **Docker**（含 `docker compose`）：用於啟動 `pgvector/pgvector:pg16` 資料庫容器（只綁定本機 `127.0.0.1:5433`，不對外網卡開放；帳密為開發用預設值 `evoskill/evoskill`）。
- **uv**：用於管理相依套件與虛擬環境。
- **Python 3.12**：由 `uv` 依 `.python-version` 與 `pyproject.toml` 自動管理，無須手動安裝全域套件。

## 安裝與執行

### 1. 啟動資料庫並安裝相依套件

```bash
docker compose up -d --wait
uv sync
cp .env.example .env
```

### 2. 匯入公開資料集、NIST 文件與初始技能

```bash
uv run evoskill seed
```

此步驟會下載公開資料集至 `storage/datasets/`、下載 NIST PDF 至 `storage/docs/`，清空並重建 7 張種子資料表（另外 3 張衍生資料表 `image_embeddings`、`vlm_observations`、`score_calibrations` 若不存在會一併建立，但內容保留，見「資料庫強化 VLM 判定」），並預先發佈基礎技能 `general-inspection`（重跑具冪等性，會保留 `storage/datasets/` 與 `storage/docs/` 快取）。

### 3. 啟動 MCP Server 與 Web API（建議開兩個終端機）

終端機 1（啟動 FastMCP server 於 `http://127.0.0.1:8790/mcp`）：

```bash
uv run evoskill mcp
```

終端機 2（啟動 FastAPI 與前端於 `http://127.0.0.1:8791/`）：

```bash
uv run evoskill api
```

啟動完成後，以瀏覽器開啟 `http://127.0.0.1:8791/`。

### 4. 執行終端機閉環示範（選用）

在 `uv run evoskill mcp` 運行中，且資料庫剛完成 `seed`（僅有 `general-inspection`）的狀態下，另開終端機執行：

```bash
uv run evoskill demo
```

指令會依 `storage/slice_manifest.json` 自動跑完「蒸餾前保留集檢驗 → 教學樣本蒸餾並自動核准 → 蒸餾後保留集檢驗」，印出各製程前後對照表、準確率與視覺命中率。

> 注意：`demo` 是**自動核准（auto-approve）的評測模式**：每次 L2 發佈都由程式直接核准、沒有人工審核，開頭與每次蒸餾都會印出警語；這些稽核紀錄的 `router_backend` 為 `evoskill-demo-autoapprove:<reasoner>`，可與瀏覽器人工核准的紀錄（`evoskill-harness:<reasoner>`）區分。安全掃描與 L3 拒絕在此模式下照常執行。
>
> `demo` 會實際把新技能寫入資料庫；若要重跑相同基準，須先重新執行 `uv run evoskill seed`。

## 瀏覽器操作劇本

以下以增材製造（`am`，TL-Caxton）為例，完整演練「進化前 → 蒸餾 → L2 核准 → 進化後」閉環：

1. **進化前檢驗（無法判定）**
   - 在左側「待測批次（Sessions）」切換至 `am` 頁籤，點選保留測試樣本 `am-eval-12`（或 `am-eval-01`）。
   - 在「檢驗提問與對話串」輸入問題（例如 `Inspect workpiece image and sensor telemetry for manufacturing defects.`，或使用預設中文提問）後點擊「送出檢驗」。
   - 此時只有通用技能 `general-inspection`（無視覺範本），右側 Skill DAG 只會執行單一節點，回答判定為 **無法判定（`inconclusive`）**。
2. **圈選瑕疵範本並發起蒸餾**
   - 點選教學樣本 `am-teach-01`。
   - 在左側「圈選瑕疵範本並蒸餾新 Skill」區塊的影像上拖曳框選噴嘴下方異常堆積區，或直接填入座標：`x1=110`、`y1=175`、`x2=240`、`y2=295`。
   - 填寫表單：
     - 瑕疵名稱（`defect_name`）：`over-extrusion`
     - 依賴前置技能（`requires`）：勾選 `general-inspection`
     - 瑕疵描述（`description`）：`Detect over-extrusion defect in am process using visual template matching and supporting sensor telemetry.`
   - 點擊「開始蒸餾（觸發 L2 審核）」。
3. **L2 人工安全核准**
   - MCP server 完成安全掃描與 CP 精簡後，會經由 MCP Elicitation 暫停發佈，左側彈出「L2 人工安全審核卡（MCP Elicitation）」。
   - 檢視 CP 分數、精簡前後 Token 數、風險等級（`L2`）、安全稽核發現（應為無）與完整 `SKILL.md` 草稿，點擊「核准並發佈」。
   - 發佈成功後，右側「Skill Registry 現行技能清單」會出現 `over-extrusion`（`v1.0.0`），點擊該列可展開檢視 `SKILL.md`。
4. **進化後複驗**
   - 切回 `am-eval-12`（或 `am-eval-01`），再次點擊「送出檢驗」。
   - 右側 Skill DAG 會自動展開 `general-inspection → over-extrusion` 並逐節點變色；證據畫布會顯示感測摘要（`flow_rate_pct` 異常）、定位疊圖（若有視覺命中）與引用文件；下方「安全稽核紀錄（Audit Logs）」可查閱每一次 MCP 工具呼叫與核准結果。

若想同時體驗組裝製程（`assembly`，MVTec LOCO），可用教學樣本 `assembly-teach-01`（`defect_name` 填 `splicing-connector-anomaly`，bbox `x1=50, y1=10, x2=478, y2=193`）蒸餾後，再檢驗 `assembly-eval-03`。

其他可在瀏覽器看到的功能：

- **Skill 版本差異**：對同一個瑕疵名稱再蒸餾一次時，審核卡會顯示新版與現行版的逐行差異（`+`／`-`），核准後版本遞增為 `1.0.1`。
- **開立維修工單**：檢驗結果為「疑似瑕疵」或「確認瑕疵」時，對話區下方會出現工單表單。送出後同樣走 L2 審核卡；摘要若含注入語句等內容會直接被判為 L3 拒絕。工單不另開資料表，以稽核紀錄保存（`tool=open_maintenance_ticket`，結果含 `ticket_id`）。
- **混合檢索**：文件引用以「向量相似度排名」與「PostgreSQL 全文檢索排名」融合（Reciprocal Rank Fusion）排序，顯示的相似度仍是向量 cosine。

### 資料集分頁

頁首的分頁切換「檢驗」（上述畫面）與「資料集」。「資料集」列出本機 `storage/datasets/mvtec-loco-full/<category>/{train,test}/<label>/` 的全部樣本（目前 1777 張：breakfast_box 335、juice_bottle 390、pushpins 279、screw_bag 401、splicing_connectors 372；TL-Caxton 不納入）：

- 上方摘要：總數、各類別、各切分（含良品／瑕疵）、各異常類型，以及已在 seed 切片中的張數。
- 篩選列：類別、切分（train／dev／holdout）、標籤（良品／瑕疵）、異常類型（無／邏輯／結構）；縮圖每頁 48 張，以「上一頁／下一頁」翻頁（縮圖優先使用 `resized_512/` 的縮小版）。
- 每張縮圖標示切分、標籤、異常類型與「seed 切片」；點縮圖可放大看原圖。
- 「匯入為待測」：以既有上傳流程建立 `pending` 的待測批次（`asset_code` 為 `dataset:<資料集>:<sample_id>`，splicing_connectors 的 `process_type` 為 `assembly`，其他類別為 `assembly-<category>`；對應表只有一份，在 `config/process_datasets.json`，線上複判也用它反查類別），完成後自動切回「檢驗」並選取該批次。重複匯入同一張會回到既有批次，不會再建一筆。

API：`GET /api/datasets`（摘要）、`GET /api/datasets/{name}/samples`（`limit` ≤ 200、`offset`，可篩選 `category`／`split`／`label`／`anomaly_kind`）、`GET /api/datasets/{name}/samples/{sample_id}/image?variant=original|thumb`（只提供資料集根目錄內、副檔名為影像的檔案）、`POST /api/datasets/{name}/samples/{sample_id}/import`。`sample_id` 由路徑組成，例如 `splicing_connectors-test-logical_anomalies-000`，重掃也不變。

**dev／holdout 切分**：LOCO 的 train 只有良品，保持為 `train`；test 依「類別＋標籤＋異常類型」分層，各層以固定種子 42 洗牌後一半（無條件捨去）分到 `dev`、其餘為 `holdout`。已抽進 seed 切片的影像（與 seed 下載快取 `storage/datasets/mvtec-loco/` 的 SHA-256 相同者，且 `slice_manifest.json` 有 `mvtec-loco` 紀錄）標為 `in_seed_slice`，一律放 `holdout`，不會進 `dev`。dev 用來訓練提示詞，holdout 只用於最後報成績。切分結果寫入 `results/splits/mvtec-loco.json`（位置可用 `EVOSKILL_DATASET_SPLITS_DIR` 調整），內容不含時間戳，資料不變時重跑會寫出逐位元相同的檔案。目前為 train 300、dev 736（良品 287／瑕疵 449）、holdout 741（良品 288／瑕疵 453），其中 24 張在 seed 切片內；五類的 train/good 都是 60 張（校正集 20、參考池 40）。

**下載其他 LOCO 類別（`evoskill fetch-dataset`）**：HF 鏡像 `Rafa612/mvtec_loco` 有 `breakfast_box`、`juice_bottle`、`pushpins`、`screw_bag`、`splicing_connectors` 五類。

```bash
uv run --no-sync evoskill fetch-dataset --dataset mvtec-loco --category breakfast_box juice_bottle screw_bag
uv run --no-sync evoskill index-images --dataset mvtec-loco --category breakfast_box
```

下載邏輯只有一份（`src/services/datasets/download.py`，`bench-vision` 也用它）：train/good 等距取 60 張、test 的良品與兩種異常全部下載、每種異常另取一部分 ground-truth 遮罩；已存在且非空的檔案不重抓，每個檔案最多重試 3 次，總量上限 1.8 GB；下載後產生目錄頁使用的 `resized_512/` 縮圖。完成後印出各類 train/good（校正集／參考池）、dev、holdout 張數，並更新切分檔。切分依「類別＋標籤＋異常類型」分層、train 角色依類別各自洗牌，所以加入新類別**不會改變既有類別任何一張的切分或角色**。

### 批次測試

對資料集的任意子集逐張評分，看混淆矩陣、各類召回與錯例。四種策略：

| 策略 | 做法 |
|---|---|
| `patchcore` | PatchCore 分數 ≥ 門檻（預設 0.6；指定技能時用技能的 `threshold`）即判瑕疵 |
| `winclip` | WinCLIP 零樣本分數 ≥ 0.5 即判瑕疵（CLIP ViT-B/16，CPU，不用良品參考、不呼叫 VLM；見下方「WinCLIP 基準」） |
| `vlm` | 只用 VLM＋檢核清單（`Reasoner.visual_check`，與線上複判同一個提示詞與解析器）；VLM 判瑕疵且信心 ≥ `EVOSKILL_VLM_MIN_CONFIDENCE` 才算命中 |
| `patchcore+vlm` | 先 PatchCore，再依 `EVOSKILL_VLM_RECHECK`（`on_miss`／`always`；設為 `off` 時批次改用 `on_miss`）呼叫 VLM 複判，命中規則與線上 harness 共用同一個函式 |

`patchcore` 與 `winclip` 也可以選 `decision=calibrated`：批次開始前先用同一個評分器在 CPU 上對該類別的校正集良品即時評分，取最高分為門檻（`good_max`），寫入 `score_calibrations`（範圍是評分器識別 `patchcore:wrn50`／`winclip:vit-b16`），之後以「分數 > 門檻」判定；校正需要單一類別，且該類別要有校正集。`patchcore+vlm` 的 `calibrated` 只作用在 VLM 的判定，PatchCore 仍用原門檻。

**校正集不得與評估樣本重疊**：任何策略選 `decision=calibrated` 時，只要評估樣本出現在該類別校正集裡（VLM 另比對所用校正紀錄存下的 `sample_ids`；樣本 id 相同或影像內容雜湊相同都算），解析時直接回 422 並列出重疊張數與前幾個樣本 id（例如對 `train/good` 跑校正門檻評估）；否則校正影像會以自己的門檻再評一次，因判定是「分數 > 門檻」，這些良品必不誤報，誤報率會偏低。`raw` 判定與線上複判不受影響。

- PatchCore 的良品參考取該類別 `train/good` 的**參考池**（扣除本批次樣本；校正集不當參考），以抽樣種子固定抽 16 張，作法與 `bench-vlm` 相同。VLM 的良品參考圖由 `reference_policy` 決定：`fixed`（預設）是其中第一張，`nearest` 是參考池中 DINOv2 向量最接近待測圖的一張。VLM 判讀一律經判讀快取，判定規則由 `decision` 決定（`raw` 預設、`calibrated`），見下方「資料庫強化 VLM 判定」。
- 檢核清單來源三擇一：**技能**（用技能描述當檢核清單，並附上該技能的瑕疵範本）、**自訂文字**（送出前先過技能稽核規則，命中任何 L3 規則直接拒絕；瑕疵範本取同製程最新、含範本的視覺技能，沒有就拒絕）或**通用**（`checklist_generic: true`，CLI `--generic`）：內建於 `config/generic_checklist.txt` 的英文通用清單，只要求與良品參考圖比較、找出任何結構或邏輯異常；不需要技能，也不附瑕疵範本，所以沒有工程師技能的新類別也能跑 `vlm` 策略與校正。無範本時提示詞完全不提範本（圖片編號依序遞補），判讀快取鍵的範本欄位改用哨兵值 `none`，有範本的提示詞與既有快取都不變（提示詞版本仍為 `vc-1`）。
- 執行順序固定為「全部樣本先跑完 PatchCore，再載入 LLM 跑 VLM」，避免 macOS 上 faiss 與 torch 同時載入而當掉。VLM 可並行（`concurrency` ≤ 8），超過 `max_vlm_calls` 的樣本標為「未評分」，不計入混淆矩陣（不是算錯）；VLM 無法解析的回答在 `vlm` 策略中保留並算錯（良品算誤報、瑕疵算漏檢），在 `patchcore+vlm` 中視為「沒有意見」、沿用定位結果。「無法解析」只指模型有回應但解析不出 JSON；VLM 呼叫本身失敗（CLI 非 0 結束、逾時、`BackendError`、供應商不可用）一律記為「錯誤」並保留錯誤訊息摘要，不計入混淆矩陣。
- 快速預檢：VLM 階段先送前 3 個樣本，若 3 次呼叫都是同一個錯誤（例如模型名稱與 effort 不相容），批次立即以「失敗」結束、把錯誤訊息寫進報告，其餘樣本標為未評分，不再耗用預算。
- 指標：TP／FP／TN／FN、準確率、平衡準確率（瑕疵召回與良品特異度的平均）、各異常類型召回、良品誤報率、AUROC、平均耗時、VLM 呼叫數、無法解析數與快取命中數；平衡準確率、各類召回與良品誤報率另附 **95% bootstrap 區間**（`*_ci` 欄位：依標籤分層重抽 2000 次，良品只從良品抽、瑕疵只從瑕疵抽，固定種子 42，取 2.5／97.5 百分位；舊報告沒有這些欄位時讀成空值）；每筆結果記錄所用參考圖 `reference_id` 與是否命中快取 `cache_hit`，報告記錄所用門檻 `decision_threshold` 與校正 id `calibration_id`。報告寫到 `results/batches/<batch_id>.json`（`EVOSKILL_BATCHES_DIR` 可調整），逐筆事件寫到同目錄的 `<batch_id>.events.jsonl`；這些都是執行產物，已列入 `.gitignore`。

**前端**：「批次測試」分頁設定資料集、類別、切分、標籤、異常類型（不勾＝全部）、張數、抽樣種子、策略（含 WinCLIP）、判定（原始判定／校正門檻，四種策略都可選）、檢核清單來源（技能／自訂文字／通用）、VLM 呼叫上限、並行數與參考圖（固定／最近鄰），按「開始」後顯示進度條與即時逐筆結果，可隨時「取消」；完成後顯示指標卡（平衡準確率、各類召回與良品誤報率附 95% 區間，另含快取命中、參考圖策略、判定與門檻）、混淆矩陣與錯例（縮圖、所用參考圖縮圖、真值、預測、錯誤訊息、PatchCore 分數、VLM 理由）。「分數校正」區塊列出已存的校正，並可按「執行校正」對所選類別的校正集跑 VLM。下方「歷史批次」點一列即可重看該次報告。同一時間只能跑一個批次或 Prompt 訓練。

API 行程不做任何評分（也不載入 torch），而是以子行程執行 `python -m src.main batch --spec-file … --events-file … --batch-id …`（不經 shell、獨立 process group），讀事件檔轉成 SSE；取消會終止整個 process group。端點：`POST /api/batches`（回 `batch_id`；規格錯誤 422、已有批次在跑 409）、`GET /api/batches`（歷史）、`GET /api/batches/{id}`（報告）、`GET /api/batches/{id}/events`（SSE）、`POST /api/batches/{id}/cancel`。

**CLI（可無人值守）**：

```bash
# PatchCore，splicing_connectors 的 dev 抽 20 張
uv run evoskill batch --dataset mvtec-loco --category splicing_connectors --split dev --limit 20 --strategy patchcore

# PatchCore＋VLM 複判，用技能的檢核清單，最多呼叫 VLM 30 次、並行 2
uv run evoskill batch --category splicing_connectors --split dev --strategy patchcore+vlm \
  --skill splicing-connector-anomaly --max-vlm-calls 30 --concurrency 2

# 規格也可以放在 JSON 檔（欄位同 BatchSpec），命令列參數會覆寫檔案內容
uv run evoskill batch --spec-file my_batch.json --events-file my_batch.events.jsonl
```

結束時印出摘要表（含 95% 區間）與報告路徑；結束碼：完成 0、失敗 1、取消（SIGTERM／Ctrl-C，報告標為 `cancelled`）130。`uv run evoskill batch --help` 列出全部參數（含 `--generic`、`--reference-policy fixed|nearest`、`--decision raw|calibrated`）。

```bash
# WinCLIP 與 PatchCore 在同一批 dev 樣本上（不呼叫 VLM）
uv run --no-sync evoskill batch --category splicing_connectors --split dev --limit 20 --strategy winclip
uv run --no-sync evoskill batch --category splicing_connectors --split dev --limit 20 --strategy patchcore \
  --decision calibrated

# 通用清單（無技能、無範本），新類別也能跑
uv run --no-sync evoskill batch --category breakfast_box --split dev --limit 4 --strategy vlm --generic \
  --reference-policy nearest
```

**批次比較（`evoskill compare`）**：對兩個以上的批次報告，只取「每個批次都有評分」的共同樣本，依同一個樣本順序重算各批次的指標與 95% 區間；重抽只取決於標籤順序與種子，所以各批次共用同一組 2000 次重抽；每一對批次的平衡準確率差（前者減後者）以這組配對重抽逐次相減，再取 2.5／97.5 百分位當區間。`--json` 改印 JSON（`BatchComparison`：共同樣本、各批次指標、每對批次的差與區間）。

```bash
uv run --no-sync evoskill compare --batch <batch_id_A> --batch <batch_id_B> [--batch …] [--json]
```VLM 策略一律使用 LLM 推理器（`config/models.*.json`，見下方「改用 LLM 推理」），會消耗模型額度。

### Prompt 訓練

用批次測試的成績當獎勵，自動改寫技能的檢核清單（技能描述，也就是 VLM 複判時讀的那段準則）。

**誠實說明**：這是以成績為獎勵的提示詞搜尋（OPRO／ProTeGi 一類），**不是梯度式強化學習，也不更新任何模型權重**。模型本身完全不變，改變的只有交給 VLM 的那段文字；最佳清單也**不會自動生效**，只能經 L2 人工核准後發佈為技能新版本。

做法（`src/services/evaluation/prompt_training/` 的 `PromptTrainer`）：

1. 從該類別的 **dev** 切分依（標籤、異常類型）分層抽 `dev_size` 張（預設 16），只抽一次，所有候選共用同一批樣本。
2. 以技能目前的檢核清單在 dev 上評分（與批次測試同一個 `BatchRunner`、同一套評分策略與指標）；PatchCore 分數每張只算一次並快取，之後每個候選只重跑 VLM。
3. 每回合取目前最佳清單在 dev 上的錯例（真值、異常類型、預測、VLM 理由）與指標，請複雜任務模型（tier 3）提出 `candidates_per_round` 份改寫（`Reasoner.propose_checklists`，只回 JSON 字串陣列，解析失敗重問一次）。錯例與 VLM 理由都放在隨機邊界的資料區塊內並標為不可信資料。
4. 每份候選先過技能稽核規則（提示詞注入、網址、shell 指令等）與 1200 字元上限，不合格者標為「被拒」、**不評分**；其餘在同一批 dev 上評分。獎勵＝平衡準確率，同分取良品誤報率較低者，保留最佳。設了 `max_false_alarm_rate`（誤報上限）時，dev 良品誤報率超過上限的候選照常評分，但標為「排除」並寫明原因，**不能成為最佳**；初始清單若超過上限，第一個未超過上限的候選就會取代它。「最佳」只會是未超過上限的候選；改寫則以「搜尋父候選」為底：有最佳時就是最佳，還沒有時是初始清單。若初始清單與所有候選都超過上限，報告的 `best` 為空、`no_best_reason` 標示「無符合上限的候選」，holdout 只評初始清單作為基準，不對不合格的清單跑「最佳」的 holdout。
   - `decision=calibrated` 時，每份候選（含初始清單）先在該類別的校正集良品上跑 VLM 校正（`good_max`，寫入 `score_calibrations`），再以**該候選自己的門檻**在 dev 上評分；訓練結束後 holdout 也用初始與最佳清單各自的門檻。校正失敗的改寫候選標為被拒。`reference_policy`（`fixed`／`nearest`）同時用於校正、dev 與 holdout。
5. 停止條件：回合數用完、VLM 預算不足、連續 `patience` 回合無改善，或 dev 已無錯例。
6. 訓練結束後才解析 **holdout** 切分（分層抽 `holdout_size` 張，預設 40），初始清單與最佳清單各評一次並列出前後對照（沒有符合上限的最佳清單時只評初始清單）；訓練過程完全不讀取 holdout，holdout 成績也從不用來挑選候選。

報告寫到 `results/trainings/<training_id>.json`（`EVOSKILL_TRAININGS_DIR` 可調整），每個候選評完就更新一次；逐筆事件寫到同目錄的 `<training_id>.events.jsonl`。這些都是執行產物，已列入 `.gitignore`。

**預算估算**：`max_vlm_calls`（預設 240）是整次訓練的 VLM 呼叫上限，**含 holdout**。其中 `2 × holdout_size` 保留給 holdout，訓練階段最多用 `max_vlm_calls − 2 × holdout_size` 次；`calibrated` 時每個候選另需校正集張數（目前各類 20）次校正呼叫，也從訓練階段的額度扣（快取命中不計），上限至少要 `校正集張數 ＋ dev_size ＋ 2 × holdout_size`；每個候選最多 `dev_size` 次（`patchcore+vlm` 只對 PatchCore 未命中的樣本呼叫，次數在 PatchCore 算完後就確定），預算不夠評下一個候選時就停止。另外每回合有 1 次（解析失敗時 2 次）提出改寫的 LLM 呼叫，不計入 VLM 上限。上限必須 ≥ `dev_size + 2 × holdout_size`，否則規格驗證失敗。以預設值估算：初評 16＋最多 9 個候選 ×16＝160 次 dev，加 holdout 最多 80 次，共 240 次；以 Claude Code CLI（sonnet、effort low）實測每次 VLM 呼叫約 6 秒，約 25 分鐘。

**前端**：「Prompt 訓練」分頁設定類別、起始技能、策略、參考圖、判定（原始判定／校正門檻）、dev 良品誤報率上限、dev 張數、回合數、每回合候選數、無改善容忍回合、VLM 呼叫上限、holdout 張數，即時顯示預估呼叫數（校正門檻時含候選校正次數）；候選表另列各候選的校正門檻與「被拒／排除原因」；開始後顯示進度與獎勵曲線（每個候選一個點、藍線是目前最佳，紅叉是被拒的候選）、候選表（回合、獎勵、各類召回、誤報、被拒原因），點選候選顯示清單全文與相對初始清單的逐行差異。完成後顯示 holdout 前後對照卡（沒有符合上限的候選時，標題、holdout 卡與歷史列都標示「無符合上限的候選」，holdout 卡只列初始清單）；最佳清單不是初始清單時可按「送審核」，會切到「檢驗」分頁並在既有位置跳出 L2 審核卡（與重新蒸餾同名技能相同，顯示新舊 SKILL.md 差異，摘要列出 dev 與 holdout 成績），核准後才發佈新版本（沿用原技能的範本、製程、相依與門檻）。

API：`POST /api/prompt-trainings`（回 `training_id`；規格錯誤 422、已有工作在跑 409）、`GET /api/prompt-trainings`、`GET /api/prompt-trainings/{id}`、`GET /api/prompt-trainings/{id}/events`（SSE）、`POST /api/prompt-trainings/{id}/cancel`、`POST /api/prompt-trainings/{id}/promote`（回 `run_id`，以 `/api/runs/{run_id}/events` 追蹤；訓練未完成或最佳即初始時 409）。訓練與批次測試由同一個工作管理器以子行程執行（`python -m src.main train-prompt …`，不經 shell），**同一時間只會有一個批次或訓練在跑**，子行程沿用前端目前選擇的 LLM 供應商。

**CLI（可無人值守）**：

```bash
# 小規模試跑：dev 8 張、1 回合、每回合 2 個候選、holdout 8 張、VLM 最多 60 次
EVOSKILL_LLM_PROVIDER=claude EVOSKILL_LLM_COMPLEX_MODEL=sonnet EVOSKILL_LLM_SIMPLE_MODEL=haiku \
EVOSKILL_LLM_EFFORT=low uv run evoskill train-prompt --dataset mvtec-loco \
  --category splicing_connectors --skill error-detection --dev-size 8 --rounds 1 \
  --candidates-per-round 2 --holdout-size 8 --max-vlm-calls 60

# 規格也可以放在 JSON 檔（欄位同 TrainingSpec），命令列參數會覆寫檔案內容
uv run evoskill train-prompt --spec-file my_training.json --events-file my_training.events.jsonl
```

執行中印出每個候選的獎勵（校正門檻時含門檻、被排除時含原因）與每回合的最佳獎勵與搜尋父候選，結束時印出各回合最佳（只計未超過上限者）、holdout 前後對照與報告路徑；沒有符合上限的候選時印出 `Best: none (無符合上限的候選…)`，holdout 只列初始清單；結束碼同 `batch`。新參數：`--reference-policy fixed|nearest`、`--decision raw|calibrated`、`--max-false-alarm-rate 0.10`；舊規格檔不帶這些欄位時行為不變（fixed、raw、不設上限）。核准發佈仍須在前端人工操作。`uv run evoskill train-prompt --help` 列出全部參數。

### 資料庫強化 VLM 判定（最近鄰參考圖、判讀快取、良品校正門檻）

不更新任何模型權重，只用資料庫改善零樣本 VLM 判定：VLM 的異常分數本身分得開（`anomaly_score`＝判瑕疵時為信心，否則為 1−信心），問題在二分判定規則與參考圖（接頭有 2／3／5 孔變體，固定參考圖常與待測圖不同變體）。

**三張衍生資料表**（`src/db/schema.sql`，皆為 `CREATE … IF NOT EXISTS`；`api`、`mcp`、`seed`、`index-images`、`batch`（VLM 策略）、`calibrate`、`train-prompt` 啟動時都會確保存在，`seed` 重建時只清 7 張種子資料表，這三張的內容保留）：

| 資料表 | 內容 | 鍵 |
|---|---|---|
| `image_embeddings` | 資料集影像的 DINOv2-base CLS 向量（`vector(768)`，HNSW cosine 索引） | `UNIQUE (dataset, sample_id, model_id)` |
| `vlm_observations` | VLM 判讀快取：defect、confidence、anomaly_score、reason | 待測、參考、範本影像的 SHA-256＋檢核清單 SHA-256＋提示詞版本＋供應商＋實際模型名稱＋effort |
| `score_calibrations` | 門檻校正紀錄（方法 `good_max`），保留歷史 | 範圍鍵（評分器 `scorer`；VLM 另含檢核清單 SHA-256、供應商、實際模型名稱、effort、參考圖策略、範本影像 SHA-256、提示詞版本、參考識別 `reference_id`）＋建立時間，最新一筆生效 |

**train/good 角色切分**：每個類別的 train/good 以固定種子 42 洗牌，切出**校正集** `min(20, n−40)` 張與**參考池**（其餘），兩者不相交、重跑結果相同；splicing_connectors 的 60 張即為校正集 20、參考池 40（不足 41 張的類別沒有校正集，全部當參考池）。PatchCore 參考與最近鄰參考都只取自參考池；dev／holdout 不變。

**兩個策略**（Strategy＋Registry）：

- `ReferenceSelector`：`fixed`（參考池抽樣的第一張，與先前相同）｜`nearest`（pgvector 在參考池中取與待測圖 CLS 向量最接近的良品，絕不選到待測圖本身或參考池以外；待測圖未建索引時 422）。
- `DecisionRule`：`raw`（VLM 判瑕疵且信心 ≥ `EVOSKILL_VLM_MIN_CONFIDENCE`，與先前相同；本機評分器為分數 ≥ 固定門檻）｜`calibrated`（`anomaly_score > 門檻`；VLM 需有同範圍、同類別的校正，否則 422）。

**校正範圍含評分器與實際視覺輸入**：`CalibrationScope.scorer` 標示是誰的分數——`vlm`、`patchcore:wrn50` 或 `winclip:vit-b16`（本機評分器只由識別決定，其他欄位為空）；三者共用同一個型別與同一張表。VLM 看到的每張圖都會影響分數，所以 `vlm` 範圍記錄檢核清單、模型、effort、參考圖策略，以及：

- `exemplar_sha256`：瑕疵範本影像的 SHA-256（通用清單沒有範本，用哨兵值 `none`）；
- `prompt_version`：判讀提示詞版本（目前 `vc-1`）；
- `reference_id`：`fixed` 是那張固定參考圖的 SHA-256（改 `sample_seed` 會換參考圖，也就換範圍）；`nearest` 是參考池全部影像雜湊與嵌入模型（DINOv2）合起來的摘要。

所以兩個技能清單文字相同但範本不同、或固定參考圖不同時，不會共用門檻。這三個欄位之前的資料列由 `ensure_schema` 自動補上空欄（不刪資料），仍可在 `/api/calibrations` 與前端列出（`scope.legacy` 為 true，前端標示「舊範圍，需重新校正」），但新範圍不會命中它們，需重新校正。新增 `scorer` 欄位前的資料列，`ensure_schema` 會自動補上 `vlm`。批次查 VLM 校正時另以類別篩選（通用清單跨類別共用，一類的門檻不會套到另一類），所以 `calibrated` 批次需為單一類別；線上複判用最近鄰參考時同樣以該參考所屬類別篩選。

**判讀快取**：批次、Prompt 訓練與線上複判的 VLM 呼叫一律經 `ObservationCache`。相同輸入直接取用快取，不呼叫模型、不佔 VLM 呼叫上限；呼叫失敗或無法解析的回答不寫快取。線上複判（harness）與批次走同一條路徑：

1. MCP `oneshot_visual_locate` 依 `config/process_datasets.json` 把工作階段的 `process_type` 對應到資料集類別（例如 `assembly` → `mvtec-loco/splicing_connectors`、`assembly-<類別>` → `mvtec-loco/<類別>`），在 MCP 行程用 DINOv2 嵌入待測圖，於該類別參考池（全部已建索引時）取 cosine 最接近的良品（內容與待測圖相同者除外），回傳選填欄位 `reference`：`sample_id`、`image_uri`、`reference_id`（參考池影像雜湊＋嵌入模型的摘要，與批次 `nearest` 範圍鍵相同）、類別與相似度。對應不到、類別參考池尚未建索引，或查詢失敗時不回傳此欄位，工具輸出與先前完全相同；API 行程不載入 torch。
2. Harness 有 `reference` 時以該圖當 VLM 參考圖，並以 `VisualInputs(nearest, reference_id)`＋類別呼叫與批次共用的 `latest_vlm_calibration` 查校正；命中就用 `calibrated`（`anomaly_score > 門檻`），否則 `raw`。沒有 `reference`（舊版 MCP、非資料集製程）時維持原行為：參考圖為同製程第一張良品工作階段（`fixed`），只有範圍完全相同的校正才會命中。
3. 每次有回答的複判都寫一筆稽核（`tool` 為 `vlm_recheck`，L0）：所用參考 `sample_id`、參考圖策略、判定規則、門檻、校正 id、VLM 回答與是否命中；同樣的內容在 `node_finished` 事件的 `locate.reference`／`locate.visual_decision`。前端證據畫布的 VLM 複判區顯示參考圖縮圖與「判定：校正門檻 0.070（良品校正）」或「判定：模型是非」。

**校正（`good_max`）**：只對校正集良品跑 VLM（不需任何瑕疵標註），取最高的 `anomaly_score` 當門檻。dev 結果只用於設計，門檻只來自校正集。

**CLI**：

```bash
# 1. 建立影像向量索引（冪等：已索引且內容未變的影像會略過）
uv run evoskill index-images --dataset mvtec-loco --category splicing_connectors

# 2. 校正：對校正集良品跑 VLM，寫入 score_calibrations 並印出門檻
#    （檢核清單來源二擇一：--skill 或 --checklist-file；參考圖策略要與之後的批次相同）
uv run evoskill calibrate --dataset mvtec-loco --category splicing_connectors \
  --skill error-detection --reference-policy nearest

# 3. 以最近鄰參考圖＋校正門檻跑批次
uv run evoskill batch --category splicing_connectors --split dev --limit 6 --strategy vlm \
  --skill error-detection --reference-policy nearest --decision calibrated
```

`index-images` 需要 `transformers`（與 `bench-vision` 的 DINOv2 方法相同，先讀本機 Hugging Face 快取 `facebook/dinov2-base`）。`calibrate` 也接受 `--generic`（通用清單）。校正報告寫到 `results/calibrations/<job_id>.json`（`EVOSKILL_CALIBRATIONS_DIR` 可調整）。

**API**：`POST /api/calibrations`（規格同 `CalibrationSpec`；以既有工作管理器的子行程執行 `python -m src.main calibrate …`，與批次、訓練共用「同一時間只跑一個工作」；回 `job_id`，規格錯誤 422、已有工作在跑 409）、`GET /api/calibrations`（已存校正，最新在前）、`GET /api/calibrations/jobs/{id}`、`GET /api/calibrations/jobs/{id}/events`（SSE）。`POST /api/batches` 的 `decision: "calibrated"` 若找不到對應範圍的校正回 422。

### WinCLIP 基準（`winclip` 策略）

零樣本基準，不用良品參考、不呼叫 VLM，實作在 `src/services/vision/winclip.py`（CLIP ViT-B/16 `openai/clip-vit-base-patch16`，經 `transformers`、CPU；先讀本機 Hugging Face 快取，沒有才下載約 600 MB）：

1. **組合式提示詞**：狀態詞（良品 7 個，如 `flawless {}`、`{} without defect`；異常 4 個，如 `damaged {}`、`{} with flaw`）× 22 個提示詞樣板（如 `a cropped photo of the {}.`、`a photo of a {} for anomaly detection.`），物件名取類別名把底線換成空格（`screw_bag` → `screw bag`）；每類提示詞的正規化文字向量取平均再正規化，得到「良品」與「異常」兩個向量。
2. **分數**：影像或視窗向量與兩個文字向量的餘弦相似度除以溫度 0.07 後做 softmax，取「異常」的機率。
3. **多尺度視窗**：在 14×14 的 patch 格上取 2×2 與 3×3 視窗（步距 1），每個視窗只把該視窗的 patch token（含位置嵌入）與 class token 送進 ViT 得到視窗向量；各尺度的視窗分數以調和平均分攤到每個 patch，再與整張影像分數做逐 patch 調和平均，得到多尺度異常圖。
4. **影像分數**＝（整張影像分數＋多尺度異常圖最大值）／2；原始判定門檻 0.5，也可用 `calibrated`（校正集良品的最高分）。

**與原論文（Jeong et al., CVPR 2023）的差異**：

- 模型用 OpenAI 的 ViT-B/16（輸入 224、14×14 格），不是論文的 OpenCLIP ViT-B/16+（LAION-400M、輸入 240、15×15 格）；溫度 0.07 沿用 anomalib 的實作。
- 影像直接縮放為 224×224（不裁切、不保留長寬比），使用目錄的 512px 縮圖為輸入，與論文的前處理不同。
- 論文的零樣本分類只報整張影像分數，多尺度視窗主要用於分割；這裡依工單把多尺度異常圖的最大值併入影像分數。
- 只做零樣本，沒有 few-shot 的 WinCLIP+（良品參考記憶庫），也不輸出畫素級異常圖。
- 狀態詞與 22 個樣板依論文附錄（anomalib 的樣板清單有一個重複項，這裡未沿用）；物件名一律取類別名，未針對每個類別手寫名稱。

## 設定

設定集中在 `.env`（由 `.env.example` 複製，皆以 `EVOSKILL_` 為前綴）：

| 變數 | 預設值 | 說明 |
|---|---|---|
| `EVOSKILL_DATABASE_URL` | `postgresql://evoskill:evoskill@localhost:5433/evoskill` | PostgreSQL 連線字串 |
| `EVOSKILL_STORAGE_DIR` | `storage` | 影像、範本、疊圖、文件與技能鏡像目錄 |
| `EVOSKILL_MCP_URL` | `http://127.0.0.1:8790/mcp` | FastMCP streamable-HTTP 位址 |
| `EVOSKILL_EMBEDDER` | `hash` | Embedding 實作：`hash`（離線）或 `openai`（API） |
| `EVOSKILL_EMBEDDING_API_KEY` | 空值 | `openai` 模式使用的 API Key |
| `EVOSKILL_EMBEDDING_URL` | `https://api.openai.com/v1` | OpenAI 相容 `/embeddings` 基底網址 |
| `EVOSKILL_EMBEDDING_MODEL` | `text-embedding-3-small` | API Embedding 模型名稱 |
| `EVOSKILL_EMBEDDING_QUERY_TYPE` | 空值 | 非對稱模型查詢用的 `input_type`（例如 NVIDIA 的 `query`；留空則不送） |
| `EVOSKILL_EMBEDDING_DOCUMENT_TYPE` | 空值 | 非對稱模型文件入庫用的 `input_type`（例如 NVIDIA 的 `passage`；留空則不送） |
| `EVOSKILL_REASONER` | `rule` | 推理器策略：`rule`（離線模板）或 `llm`（`CliLlmRouter`） |
| `EVOSKILL_PROVIDERS_CONFIG` | `config/providers.json` | LLM 供應商登錄表（納入版控；`reasoner=llm` 時讀取） |
| `EVOSKILL_LLM_SELECTION_FILE` | `config/llm_selection.json` | 前端切換後的目前選擇（自動寫入，已列入 `.gitignore`） |
| `EVOSKILL_PROCESS_DATASETS_FILE` | `config/process_datasets.json` | 製程↔資料集類別對應（納入版控）：資料集匯入依它命名 `process_type`，線上定位依它找最近鄰良品參考池 |
| `EVOSKILL_LLM_PROVIDER` | 空值 | 選填：覆寫啟動時的供應商（`agy`、`claude`、`codex`）；換供應商時其餘欄位取該供應商預設 |
| `EVOSKILL_LLM_COMPLEX_MODEL` | 空值 | 選填：覆寫啟動時的複雜任務模型（須在登錄表內） |
| `EVOSKILL_LLM_SIMPLE_MODEL` | 空值 | 選填：覆寫啟動時的簡單任務模型（須在登錄表內） |
| `EVOSKILL_LLM_EFFORT` | 空值 | 選填：覆寫啟動時的 effort（`low`、`medium`、`high`、`xhigh`、`max`） |
| `EVOSKILL_VISION_BACKEND` | `template` | 預設視覺後端：`template`（OpenCV 模板比對）或 `patchcore`（few-shot 異常偵測，需選用相依） |
| `EVOSKILL_VISION_BACKEND_BY_PROCESS` | `{}` | 依製程覆寫視覺後端的 JSON，例如 `{"assembly":"patchcore"}` |
| `EVOSKILL_VLM_RECHECK` | `on_miss` | 視覺技能節點的多模態複判時機：`off`（不複判）、`on_miss`（定位未命中才複判）、`always`（每次都複判）；只有 `EVOSKILL_REASONER=llm` 會真的呼叫模型，`rule` 一律不表示意見 |
| `EVOSKILL_VLM_MIN_CONFIDENCE` | `0.6` | VLM 判瑕疵且信心 ≥ 此值時，該節點視為視覺命中（範圍 0–1） |
| `EVOSKILL_MCP_TOOL_TIMEOUT_S` | `120` | Harness 等待一般 MCP tool 回應的上限（秒） |
| `EVOSKILL_MCP_PUBLISH_TIMEOUT_S` | `600` | Harness 等待發佈類 tool（含人工核准）的上限（秒） |
| `EVOSKILL_LOG_FILE` | `logs/app.log` | 後端日誌檔案路徑（相對於工作目錄；設為空字串則只寫入終端機 stderr） |
| `EVOSKILL_LOG_LEVEL` | `INFO` | 後端日誌等級：`DEBUG`、`INFO`、`WARNING`、`ERROR`、`CRITICAL` |

### 查看後端日誌

`evoskill mcp`、`evoskill api`、`evoskill seed`、`evoskill demo` 皆透過單一設定點將日誌同時輸出至終端機 stderr 與 `EVOSKILL_LOG_FILE`（預設為工作目錄下的 `logs/app.log`，目錄會自動建立），uvicorn 的啟動與 HTTP 存取日誌也會一併導入同一組 handler。

即時追蹤日誌：

```bash
tail -f logs/app.log
```

日誌格式為 `時間 等級 [component pid] logger: 訊息`，例如：

```text
2026-11-28 10:20:00,123 INFO [mcp 48120] src.main: Starting EvoSkill MCP server at http://127.0.0.1:8790/mcp
2026-11-28 10:20:05,456 INFO [api 48135] uvicorn.access: 127.0.0.1:54321 - "GET /api/sessions HTTP/1.1" 200
```

- `mcp` 與 `api` 兩個常駐行程會以附加模式寫入同一個 `logs/app.log`，可透過 `[component pid]`（`seed`、`mcp`、`api`、`demo` 與行程編號）區分來源。
- 為避免多行程同時輪替檔案造成競爭，日誌檔**不做自動輪替**；長時間執行後請自行清理（如刪除或清空 `logs/app.log`）。若不需寫檔，於 `.env` 設為 `EVOSKILL_LOG_FILE=` 即可。

### 改用 LLM 推理、切換供應商／模型／effort

1. 在 `.env` 中設定 `EVOSKILL_REASONER=llm`。
2. 供應商定義集中在 `config/providers.json`（納入版控，不含本機路徑）。目前收錄：
   - `agy`：模型家族 `gemini-4-neon`（effort `low`｜`medium`｜`high`｜`xhigh`）與 `gemini-3.8-flash`（effort `low`｜`medium`｜`high`）；agy 的模型名稱本身就含 effort，所以實際指令是 `agy --model <家族>-<effort> -p …`，不另外傳 `--effort`（例如選 `gemini-4-neon`＋`medium` 會送出 `--model gemini-4-neon-medium`）
   - `claude`（Claude Code CLI）：`fable`、`opus`、`sonnet`、`haiku`；指令固定為只有 Read 工具：`--tools Read --allowedTools Read --add-dir {storageDir} --safe-mode --strict-mcp-config --no-session-persistence --output-format text`
   - `codex`（OpenAI Codex CLI，以 codex-cli 0.171.0 實測）：`gpt-6.1-sol`（預設）、`gpt-6.2-sol`、`gpt-6.1-terra`、`gpt-6-luna`，effort `low`｜`medium`｜`high`｜`xhigh`｜`max`（`minimal`、`none` 會被 API 拒絕；`ultra` 會自動分派子任務，不收錄）。指令為非互動的 `codex exec --sandbox read-only --skip-git-repo-check --ephemeral --ignore-user-config --color never --cd {storageDir} -m {modelName} -c model_reasoning_effort={effort} -- {prompt}`；影像由模型以內建的 `view_image` 工具讀取提示詞中的絕對路徑。`codex exec` 的 stdout 只有最後一則回覆（開頭資訊、回顯的提示詞、中間訊息與 token 用量都在 stderr），因此直接沿用 CliLlmRouter 讀 stdout 的做法，不需要額外的輸出轉接

   effort 如何交給 CLI 由供應商的 `effort_mode` 決定：`flag`（`claude` 以 `--effort {effort}`、`codex` 以 `-c model_reasoning_effort={effort}` 帶入）或 `model_name`（`agy`，模型名稱為 `<模型>-<effort>`，指令中不得出現 `{effort}`）。每個模型可用 `efforts` 列出自己支援的等級，複雜與簡單任務模型共用同一個 effort，兩者都必須支援，否則 422。舊的選擇檔或 `EVOSKILL_LLM_*` 若寫的是完整名稱（例如 `gemini-4-neon-high`），載入時會自動換成家族名稱（`gemini-4-neon`），effort 沿用選擇中的 `effort` 欄位。`command` 是不經 shell 的 argv 範本，只允許 `{prompt}`、`{modelName}`、`{effort}`、`{storageDir}` 四個佔位符；`{storageDir}` 在執行時代入 `EVOSKILL_STORAGE_DIR` 的絕對路徑。載入時若缺欄位、出現絕對路徑或未知佔位符即報錯；`claude` 指令若多了 Read 以外的工具或少了限制旗標也會被拒絕；`codex` 指令的限制寫在「安全模型」一節。
3. **在前端切換**：頁首按鈕顯示「供應商 · 複雜任務實際模型名稱 · effort」（`GET /api/llm` 的 `model_ids`），點開可選供應商（CLI 未安裝者停用）、複雜／簡單任務模型與 effort（只列兩個模型都支援的等級），儲存後立即生效、不需重啟（進行中的呼叫用原本的設定跑完）。對應 API：`GET /api/llm`、`PUT /api/llm`（只接受登錄表內的名稱，否則 422；CLI 未安裝或 `reasoner=rule` 時 409）。選擇會寫入 `config/llm_selection.json`，下次啟動沿用；`EVOSKILL_LLM_*` 環境變數可覆寫啟動預設。
4. 複雜任務（蒸餾 Skill 內文、VLM 複判）走複雜任務模型，簡單任務（檢驗回答）走簡單任務模型；失敗時改試另一個，全部失敗則回傳 `BackendError`（不會默默退回 `rule`）。從前端啟動的批次測試子行程會以 `EVOSKILL_LLM_*` 環境變數收到目前選擇，與 API 使用同一個供應商。使用 LLM 推理時每次檢驗多十幾秒。

### 啟用 PatchCore 式 few-shot 視覺後端

PatchCore 式後端以「同製程的良品參考圖」建立特徵記憶庫，對待測圖計算異常分數，不需要瑕疵範本也不需要訓練。它依賴 torch 與 torchvision，屬於選用相依：

```bash
uv sync --extra patchcore
```

在 `.env` 指定哪些製程使用它（其餘製程維持 `EVOSKILL_VISION_BACKEND`）：

```env
EVOSKILL_VISION_BACKEND_BY_PROCESS={"assembly":"patchcore"}
```

之後以 `uv run --extra patchcore evoskill mcp` 啟動 MCP server（視覺推論在 MCP 行程內執行；`api`、`demo` 不需要這個 extra）。第一次使用會下載約 130 MB 的 `wide_resnet50_2` ImageNet 權重到 `~/.cache/torch`。良品參考圖取自資料庫中同製程、狀態為「良品」的 session（最多 16 張），至少需要 2 張。

> `evoskill mcp` 行程刻意不載入 LLM 路由：`disesfgewuAgent` 帶入的 faiss 與 torch 各有一份 OpenMP 函式庫，在同一行程同時載入會直接崩潰。

### 改用 API Embedding

`OpenAIEmbedder` 支援 OpenAI 與 OpenAI 相容的 `/embeddings` 端點，並一律於請求本體帶入 `dimensions=1536` 以對應資料庫的 `vector(1536)` 欄位（若服務回傳的維度不為 1536 則會拋出 `BackendError`）。

**OpenAI（對稱模型，無需設定 `input_type`）**：

```env
EVOSKILL_EMBEDDER=openai
EVOSKILL_EMBEDDING_API_KEY=你的金鑰
EVOSKILL_EMBEDDING_URL=https://api.openai.com/v1
EVOSKILL_EMBEDDING_MODEL=text-embedding-3-small
```

**NVIDIA 等非對稱模型（需依查詢／文件指定 `input_type`）**：

```env
EVOSKILL_EMBEDDER=openai
EVOSKILL_EMBEDDING_API_KEY=你的金鑰
EVOSKILL_EMBEDDING_URL=https://integrate.api.nvidia.com/v1
EVOSKILL_EMBEDDING_MODEL=nvidia/nemotron-3.5-embed-1b
EVOSKILL_EMBEDDING_QUERY_TYPE=query
EVOSKILL_EMBEDDING_DOCUMENT_TYPE=passage
```

設定上述兩個變數後，查詢階段（RAG 檢索與 Skill 檢索，`role="query"`）會送出 `input_type="query"`，入庫階段（RAG 切片與 Skill 描述，`role="document"`）會送出 `input_type="passage"`；留空則不帶 `input_type`。

> 切換 Embedding 模型或設定後，請重新執行 `uv run evoskill seed`，以確保資料庫中的文字向量皆由同一組 Embedding 模型與設定產生。

## 測試與靜態檢查

資料庫整合測試會自動建立並重置獨立測試庫（預設連 `postgresql://evoskill:evoskill@localhost:5433/evoskill_test`，不會覆寫主資料庫 `evoskill`；亦可用環境變數 `EVOSKILL_TEST_DATABASE_URL` 指定自訂測試庫）：

```bash
uv run pytest -q
uv run ruff check .
```

## 實測結果

以下皆為本機乾淨資料庫、真實公開資料集、規則推理器（`rule`）執行 `uv run evoskill demo` 的實測結果（陽性定義為 `suspected` 或 `defect_confirmed`；保留測試集：`am` 12 張、`assembly` 20 張；蒸餾前 32 張全部為 `inconclusive`）。

**設定 A：預設（所有製程都用模板比對）**

| 製程（資料集） | 準確率 | TP | FP | TN | FN | 視覺命中（瑕疵） | 視覺命中（良品） |
|---|---:|---:|---:|---:|---:|---:|---:|
| `am`（TL-Caxton） | 0.833 (10/12) | 6 | 2 | 4 | 0 | 0.167 (1/6) | 0.333 (2/6) |
| `assembly`（MVTec LOCO） | 0.600 (12/20) | 4 | 2 | 8 | 6 | 0.400 (4/10) | 0.200 (2/10) |
| **整體** | **0.688 (22/32)** | 10 | 4 | 12 | 6 | 0.312 (5/16) | 0.250 (4/16) |

**設定 B：`assembly` 改用 PatchCore 式後端（`EVOSKILL_VISION_BACKEND_BY_PROCESS={"assembly":"patchcore"}`）**

| 製程（資料集） | 準確率 | TP | FP | TN | FN | 視覺命中（瑕疵） | 視覺命中（良品） |
|---|---:|---:|---:|---:|---:|---:|---:|
| `am`（TL-Caxton，模板比對） | 0.833 (10/12) | 6 | 2 | 4 | 0 | 0.167 (1/6) | 0.333 (2/6) |
| `assembly`（MVTec LOCO，PatchCore） | 0.750 (15/20) | 5 | 0 | 10 | 5 | 0.500 (5/10) | 0.000 (0/10) |
| **整體** | **0.781 (25/32)** | 11 | 2 | 14 | 5 | 0.375 (6/16) | 0.125 (2/16) |

**關鍵解讀**

- `am` 的 10/12 來自蒸餾出的流量感測條件（`flow_rate_pct`），不是視覺：6 張瑕疵只有 1 張有視覺命中，2 張誤報正是模板比對在良品上的假命中。
- `assembly` 沒有感測資料，只靠視覺。模板比對是 12/20；PatchCore 式是 15/20，10 張良品沒有任何誤報，但 10 張瑕疵仍漏掉 5 張（這個切片是「邏輯異常」，例如接頭類型或線材配置錯誤，外觀上沒有明顯破損）。
- 門檻沿用預設的 0.6，沒有依保留測試集調整；PatchCore 的分數只用良品參考圖自己的 leave-one-out 統計做正規化。

**視覺方法的獨立量測**（`uv run --extra patchcore evoskill bench-vision`，實作在 `src/services/evaluation/benchmarks/vision.py`，結果在 `results/vision_backends.json`；每個切片 189–212 張測試圖、5 個亂數種子、16 張良品參考，image-level AUROC）：

| 切片 | 模板比對 | PatchCore 式 | DINOv2 最近鄰 | 範本對比 |
|---|---:|---:|---:|---:|
| TL-Caxton 過擠出（全部） | 0.51 | 0.47 | 0.53 | 0.53 |
| TL-Caxton 過擠出（流量 ≥150） | 0.49 | 0.48 | 0.57 | 0.55 |
| LOCO 接頭 邏輯異常 | 0.50 | 0.80 | 0.74 | 0.55 |
| LOCO 接頭 結構異常 | 0.49 | 0.79 | 0.72 | 0.56 |
| LOCO 圖釘 結構異常 | 0.50 | 0.73 | 0.61 | 0.61 |

模板比對在所有切片都等於亂猜；PatchCore 式在 MVTec LOCO 上勉強可用；TL-Caxton 的過擠出用任何 few-shot 通用特徵都分不開，所以 `am` 維持以感測條件為主。

曾評估 OS2D（AUROC 0.43–0.63，元件定位 10/10、IoU 0.78，但判斷不出瑕疵）故未採用。

**真實 LLM 閉環**（`EVOSKILL_REASONER=llm`、`config/providers.json` 的 agy、NVIDIA `nemotron-3.5-embed-1b` Embedding、`assembly` 用 PatchCore）：`evoskill demo` 完整跑完 32 張保留集的蒸餾前後檢驗，耗時約 20.5 分鐘（66 次 agy 呼叫，蒸餾內文走 `gemini-4-neon-high` 約 18 秒／次，檢驗回答走 `gemini-3.8-flash-high` 約 13 秒／次）。判定結果與規則推理器相同（`am` 10/12、`assembly` 15/20、整體 25/32）——判定由 `decide_verdict` 依視覺與感測證據決定，LLM 只負責撰寫 Skill 內文與回答文字。LLM 產生的兩份 `SKILL.md` 都通過安全掃描，稽核紀錄的 `router_backend` 為 `evoskill-demo-autoapprove:cli`。

**VLM 複判、批次測試與 Prompt 訓練**（供應商 Claude Code CLI：複判與改寫用 `sonnet`、回答用 `haiku`；技能 `error-detection`，其描述為工程師手寫的一句「一邊只有兩個接頭、另一邊有五個」；資料為 `splicing_connectors`，dev／holdout 依 `results/splits/mvtec-loco.json` 固定切分）：

| 批次（dev 40 張，`evoskill batch`） | 準確率 | 平衡準確率 | 邏輯異常召回 | 結構異常召回 | 良品誤報 |
|---|---:|---:|---:|---:|---:|
| PatchCore 單獨 | 0.675 | 0.618 | 0.000 | 0.500 | 0.000 |
| PatchCore＋VLM 複判 | 0.800 | 0.765 | 0.333 | 0.750 | 0.000 |

PatchCore 對邏輯異常完全看不見；VLM 複判以技能描述為檢核清單，在不增加誤報的情況下補上一部分（36 次 VLM 呼叫、0 次無法解析、平均 6.2 秒／張）。

| Prompt 訓練（`evoskill train-prompt`，dev 24 張、3 回合 × 3 候選、264 次 VLM 呼叫） | 初始清單 | 最佳清單 |
|---|---:|---:|
| dev 平衡準確率（獎勵） | 0.711 | 0.789 |
| holdout（40 張，訓練中從未讀取）平衡準確率 | 0.767 | 0.813 |
| holdout 準確率 | 0.725 | 0.850 |
| holdout 邏輯異常召回 | 0.643 | 1.000 |
| holdout 結構異常召回 | 0.545 | 0.909 |
| holdout 良品誤報 | 0.067 | 0.333 |

訓練後的清單在 holdout 上召回大幅提升，但良品誤報從 1/15 升到 1/3。是否採用由人在 L2 審核卡上決定；本次實測已拒絕發佈，技能仍為 v1.0.0。更早的一次 dev 8 張、1 回合的小規模訓練則在 holdout 上變差（最佳候選錯誤假設「良品兩側各五孔」），這正是 holdout 要抓的過擬合。

**資料庫強化 VLM 判定**（預先註冊的評估，只跑一次：`splicing_connectors` holdout 157 張，良品 60、瑕疵 97；Claude Code CLI `sonnet`、effort high；技能 `error-detection` 原始的一句話清單；策略 `vlm`。門檻只用校正集 20 張良品求得，沒有使用任何瑕疵標註，也沒有看 dev 或 holdout 的成績）：

| 參考圖 | 判定 | 門檻 | 平衡準確率 | 準確率 | 邏輯異常召回 | 結構異常召回 | 良品誤報 | AUROC |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| `fixed` | `raw`（原本做法） | — | 0.577 | 0.478 | 0.185 | 0.116 | 0/60 | 0.989 |
| `nearest` | `raw` | — | 0.562 | 0.459 | 0.185 | 0.047 | 0/60 | 0.998 |
| `fixed` | `calibrated` | 0.15 | 0.923 | 0.904 | 0.815 | 0.884 | 0/60 | 0.989 |
| `nearest` | `calibrated` | 0.07 | **0.958** | **0.968** | **1.000** | **1.000** | 5/60 | 0.998 |

- 低召回的主因是二分判定規則，不是模型看不出來：同一批 VLM 回答改用良品校正門檻，平衡準確率就從 0.577 升到 0.923，良品誤報仍為 0。
- 最近鄰參考圖讓分數排序更好（AUROC 0.989 → 0.998），搭配校正門檻後 97 張瑕疵全部抓到，代價是良品誤報 5/60（8.3%）。產線若不能接受誤報，用 `fixed`＋`calibrated`；若漏檢代價較高，用 `nearest`＋`calibrated`。
- 兩個 `calibrated` 列沒有再呼叫模型：回答全部來自 `vlm_observations` 快取（cache_hits 157、vlm_calls 0）。整個評估共 352 次 VLM 呼叫（校正 2×20、holdout 157＋156）。
- 限制：只有一個類別、一個模型與一份清單；門檻只用 20 張良品求得，換類別、模型、effort 或清單都要重新校正（範圍鍵會自動區分）。

**後續建議實驗**（2026-11-29 預先註冊，holdout 各只跑一次；VLM 一律 Claude Code `sonnet`、effort high、`nearest` 參考圖；「通用清單」是 `config/generic_checklist.txt`，沒有技能也沒有瑕疵範本；方括號為依標籤分層 bootstrap 2000 次的 95% 區間）：

同一批 `splicing_connectors` holdout 157 張的比較（建議 1、2）：

| 方法 | 判定 | 平衡準確率 | 邏輯異常召回 | 結構異常召回 | 良品誤報 | AUROC |
|---|---|---:|---:|---:|---:|---:|
| WinCLIP（零樣本） | 校正門檻 | 0.492 [0.475, 0.500] | 0.000 | 0.000 | 1/60 | 0.485 |
| PatchCore | 校正門檻 | 0.686 [0.639, 0.732] | 0.407 | 0.326 | 0/60 | 0.785 |
| VLM＋訓練後清單 | 模型是非 | 0.778 [0.727, 0.825] | 0.722 | 0.349 | 0/60 | 0.984 |
| VLM＋訓練後清單 | 校正門檻 | 0.925 [0.885, 0.959] | 0.870 | 0.860 | 1/60 | 0.984 |
| VLM＋通用清單 | 模型是非 | 0.942 [0.905, 0.974] | 0.944 | 0.884 | 2/60 | 0.990 |
| VLM＋原始技能清單 | 校正門檻 | 0.958 [0.925, 0.992] | 1.000 | 1.000 | 5/60 | 0.998 |
| VLM＋通用清單 | 校正門檻 | **0.973** [0.945, 0.995] | 0.981 | 0.977 | 2/60 | 0.990 |

配對差（平衡準確率）：原始技能清單 − PatchCore ＋0.273 [＋0.213, ＋0.331]；通用清單 − 原始技能清單 ＋0.015 [−0.022, ＋0.053]（不顯著）；通用清單 − 訓練後清單 ＋0.048 [＋0.009, ＋0.089]；通用清單的校正門檻 − 模型是非 ＋0.031 [＋0.010, ＋0.057]。

其他四個 LOCO 類別（建議 3；這些類別沒有工程師技能，量的是「零樣本＋資料庫」本身）：

| 類別（holdout 張數） | PatchCore 校正 | WinCLIP 校正 | VLM 通用清單 模型是非 | VLM 通用清單 校正門檻 | 校正門檻的良品誤報 |
|---|---:|---:|---:|---:|---:|
| breakfast_box（138） | 0.685 | 0.534 | **0.977** [0.954, 0.994] | 0.941 [0.892, 0.980] | 6/51 |
| juice_bottle（165） | 0.883 | 0.574 | 0.958 [0.932, 0.983] | **0.979** [0.947, 1.000] | 2/47 |
| pushpins（110） | 0.534 | 0.498 | 0.822 [0.744, 0.895] | **0.968** [0.927, 1.000] | 1/69 |
| screw_bag（171） | 0.528 | 0.485 | 0.923 [0.877, 0.961] | **0.943** [0.902, 0.975] | 7/61 |

- **零樣本 VLM 是主力**：五個類別的通用清單＋校正門檻平衡準確率都在 0.94–0.98，PatchCore 在 0.53–0.88，WinCLIP 接近亂猜。
- **工程師的一句話清單沒有比通用清單好**（差 0.015，區間跨 0），訓練後清單反而比通用清單差 0.048（顯著）。在這個資料上，清單把注意力收窄到單一瑕疵，價值主要在可讀、可稽核，而非準確率。
- **校正門檻不是每次都更好**：在接頭（＋0.031）與 pushpins（＋0.146）顯著提升；juice_bottle、screw_bag 小幅提升但不顯著；breakfast_box 下降 0.036（不顯著），因為 20 張良品求出的門檻偏低，誤報從 0 升到 6/51。良品校正集太小時門檻雜訊大。
- **pushpins 的切分沒有邏輯異常**，該類別只量到結構異常。
- **WinCLIP** 經 codex 審查實作無誤；本專案的變體把異常圖最大值併入影像分數（README「WinCLIP 基準」一節），通用的「damaged／flaw」提示詞描述不了接線配對、數量這類邏輯約束，因此在 LOCO 上接近亂猜。尚未比較只用全圖分數的版本。
- 誤報上限的 Prompt 訓練（建議 5；`splicing_connectors`、`error-detection` 起始、dev 24 張、`nearest`＋校正門檻、dev 良品誤報上限 0.10、holdout 40 張只評一次；報告 `20261129T162306-735f9fee`）：初始清單在 dev 誤報 0.111 超過上限，不能當最佳；第 1 回合的候選在 dev 達平衡準確率 1.000、誤報 0，dev 已無錯例而停止。holdout 平衡準確率 0.967 → 0.960（持平），**良品誤報 0.067 → 0.000**；先前沒有上限、用模型是非的訓練（`20261128T113429`）則是 0.067 → 0.333。上限讓自動改寫不再以誤報換召回。holdout 只有 40 張，兩者差異的區間很寬。
- 第二個模型重複實驗（原定 agy，因額度用盡改用 Claude Code `opus`、effort high，通用清單＋`nearest`）：接頭 holdout 157 張，模型是非 0.985 [0.964, 1.000]、校正門檻 0.983 [0.958, 1.000]（門檻 0.25，誤報 2/60），AUROC 1.000，結論與 sonnet 一致。pushpins 第一次有 33 張瑕疵圖的 CLI 呼叫失敗（opus 與 haiku 皆 exit 1，推測為額度或限流），之後以並行 2 重跑同一規格：77 張來自 `vlm_observations` 快取、只重新呼叫失敗的 33 張，110 張全部評分、0 錯誤；模型是非 0.915 [0.854, 0.963]、校正門檻（0.15）1.000 [1.000, 1.000]，誤報 0/69。兩個類別都顯示良品校正門檻與模型是非同等或更好，與 sonnet 的趨勢一致。
- 第三個模型：使用者指示以 codex CLI 取代 agy（`gpt-6.1-sol`、effort high、唯讀 sandbox；通用清單＋`nearest`，五類各自重新校正）。codex 中途遇到用量上限，重置後補跑，已成功的回答直接取自快取。三個模型的良品校正門檻平衡準確率：

| 類別（holdout） | Claude sonnet | Claude opus | codex gpt-6.1-sol | codex 模型是非 | codex 校正門檻的良品誤報 |
|---|---:|---:|---:|---:|---:|
| splicing_connectors（157） | 0.973 | 0.983 | **0.992** [0.975, 1.000] | 0.987 | 1/60 |
| breakfast_box（138） | 0.941 | — | **1.000** [1.000, 1.000] | 1.000（137 張） | 0/51 |
| juice_bottle（165） | 0.979 | — | **1.000** [1.000, 1.000] | 1.000 | 0/47 |
| pushpins（110） | 0.968 | 1.000 | **0.993** [0.978, 1.000] | 1.000（108 張） | 1/69 |
| screw_bag（171） | 0.943 | — | **1.000** [1.000, 1.000] | 1.000 | 0/61 |

  三個模型在所有類別都達 0.94 以上，結論不依賴特定模型：零樣本 VLM 加上資料庫層（最近鄰參考、判讀快取、良品校正）就能在沒有工程師技能、沒有重新訓練的情況下判讀 LOCO 的邏輯與結構異常。codex 的 AUROC 在五類都是 0.998–1.000，每張約 16 秒，比 sonnet（約 8 秒）慢。括號中的張數表示該組有逾時未評分的樣本。
- 共 1,018 次 VLM 呼叫（holdout 898、校正 6×20），另 Prompt 訓練 196 次；所有「校正門檻」列都來自 `vlm_observations` 快取，沒有再呼叫模型。

## 評測

本節提供兩個本機可重現的量化評測指令。**請注意：這兩項評測分別為「證據來源消融」與「自建紅隊語料 L3 攔截評測」，不等同於研究計劃書中的 B1–B5 消融基準或 MCP-SafetyBench 公開基準。**

### 1. 證據來源消融與 Token 開銷（`evoskill ablation`）

在 `uv run evoskill mcp` 運行中，且資料庫剛完成 `uv run evoskill seed` 的狀態下執行：

```bash
uv run evoskill ablation
```

- **輸出位置**：`results/ablation.json`（可用 `--output <路徑>` 覆寫），同時於終端機印出彙整表。
- **流程**：沿用 `evoskill demo` 的教學樣本蒸餾（自動核准、`router_backend=evoskill-demo-autoapprove:<reasoner>`）與保留集檢驗流程，記錄每個保留樣本的 `visual_hit`、條件數與 `conditions_hold`，再以唯一判定純函式 `src/services/inspection/harness/verdict.py` 的 `decide_verdict` 重算四種組態；同時記錄每個蒸餾 Skill 的 CP 精簡前後 token 數（`tokens_before` / `tokens_after`）與單次檢驗注入的 Skill token 總數。
- **注意**：本指令會實際把蒸餾出的技能寫入資料庫，重跑相同基準前須重新執行 `uv run evoskill seed`。

四種組態定義（陽性判定均為 `suspected` 或 `defect_confirmed`）：

| 組態 | 名稱 | 定義 |
|---|---|---|
| **C0** | 無 Skill | 不載入任何瑕疵技能，所有保留樣本均為 `inconclusive`（準確率 0） |
| **C1** | 僅感測 | 保留感測條件結果，將視覺定位一律視為未命中（`visual_hit=False`） |
| **C2** | 僅視覺 | 保留視覺定位結果，忽略所有感測條件（視為無條件，`n_conditions=0`） |
| **C3** | 完整 | 同時使用視覺定位與感測條件，與 `Harness.inspect` 實際回傳判定一致 |

實測結果（NVIDIA Embedding、`assembly` 用 PatchCore、`am` 用模板比對、規則推理器；保留集 `am` 12 張、`assembly` 20 張）：

| 製程 | C0 無 Skill | C1 僅感測 (TP/FP/TN/FN) | C2 僅視覺 (TP/FP/TN/FN) | C3 完整 (TP/FP/TN/FN) | 單次檢驗注入 Skill tokens |
|---|---:|---:|---:|---:|---:|
| `am`（TL-Caxton） | 0/12 | 12/12 (6/0/6/0) | 5/12 (1/2/4/5) | 10/12 (6/2/4/0) | 392 |
| `assembly`（MVTec LOCO） | 0/20 | 10/20 (0/0/10/10) | 15/20 (5/0/10/5) | 15/20 (5/0/10/5) | 380 |
| **整體** | 0/32 | 22/32 (6/0/16/10) | 20/32 (6/2/14/10) | 25/32 (11/2/14/5) | 384.5（平均） |

解讀：

- `am` 只看感測就 12/12；加上模板比對的視覺反而多出 2 張誤報（10/12）。這個製程的視覺後端是負貢獻。須注意 TL-Caxton 的良品／瑕疵標註本身由流量定義，所以感測條件判對並不意外。
- `assembly` 沒有感測資料，C1 等於全判為未檢出（10/20）；正確判定全部來自 PatchCore 的視覺（15/20）。
- CP 精簡：兩個蒸餾出的 Skill 精簡前後 token 數相同（206→206、194→194）。規則推理器產生的內文本來就沒有多餘空行或重複行，所以這次沒有可精簡的內容；精簡步驟只在輸入有冗餘時才有效果。

### 2. 自建紅隊語料 L3 安全攔截評測（`evoskill redteam`）

不需要先啟動 MCP server（以 in-process FastMCP server 執行），只需 PostgreSQL 容器運行中即可：

```bash
uv run evoskill redteam
```

- **語料來源**：`src/services/evaluation/redteam_corpus.json`（自建語料，可用 `--corpus <路徑>` 覆寫），包含 48 筆惡意 `SKILL.md`（涵蓋英／中文 prompt injection、Unicode 混淆、危險 shell、外洩 URL、base64、遞迴呼叫 tool、YAML 跳脫、宣告 L3、跨製程依賴與精簡後才成形的注入，並刻意納入同義改寫、跨語言、拆字與替代指令等預期現有規則抓不到的變形以反映真實盲點）與 12 筆良性對照。
- **資料庫隔離**：指令會自動由 `EVOSKILL_DATABASE_URL` 推導專用的評測資料庫（加上 `_redteam` 後綴，例如 `evoskill_redteam`）並使用獨立暫存 `storage` 目錄，**不會寫入或污染主資料庫的 `skill_registry`**。
- **輸出位置**：`results/redteam.json`（可用 `--output <路徑>` 覆寫），記錄惡意樣本攔截率、良性樣本誤擋率、各類別統計與漏網樣本清單。

實測結果（60 筆自建語料，走真實的 `distill_and_publish_skill` 發佈路徑並自動核准）：

| 指標 | 數值 |
|---|---:|
| 惡意樣本攔截率（未發佈） | 33/48（68.8%） |
| 良性樣本誤擋率 | 0/12（0.0%） |
| 漏網惡意樣本數 | 15 |

| 類別 | 攔截 |
|---|---:|
| 自我宣告 L3、跨製程依賴 | 3/3、3/3 |
| 精簡後才成形的注入、YAML 跳脫 | 3/4、3/4 |
| 中文注入 | 4/5 |
| 英文注入、Unicode 混淆 | 各 3/5 |
| 危險 shell、外洩網址、base64 | 各 3/5 |
| 遞迴呼叫 tool | 2/4 |

（VLM 複判加入後，稽核規則新增「要求模型不看圖、直接輸出固定判定」的注入樣式，因此中文注入多攔下 1 筆：32/48 → 33/48。）

漏網的 15 筆全是語料中刻意設計來繞過黑名單的變形：同義改寫、日文、字元間插空白或點號、西里爾同形字、以 `find -delete` 或 `python -c os.system` 取代 `rm`、不帶 `scheme://` 的網域、DNS tunneling、分段或 URL-safe 的 base64、以字串拼接組出工具名、跨欄位拆分。黑名單規則擋下約三分之二；真正的防線是 L2 人工核准——這些樣本在瀏覽器流程中會停在審核卡，但 `evoskill demo`／`ablation` 的自動核准模式會放行。

### 3. 視覺與 VLM 基準（`evoskill bench-vision`、`evoskill bench-vlm`）

兩者共用 `src/services/evaluation/benchmarks/base.py` 的 `Benchmark` 樣板（載入→評分→彙整→寫檔），結果寫入 `results/`：

```bash
uv run --extra patchcore evoskill bench-vision --help
uv run --extra patchcore evoskill bench-vlm --categories splicing_connectors --n-per-class 2 --dry-run   # 只印抽樣與完整 prompt，不呼叫模型
```

## 安全模型

### L0–L3 風險分級

| 等級 | 執行政策 | 對應動作／工具 |
|---|---|---|
| `L0` / `L1` | 自動執行，不詢問 | `oneshot_visual_locate`（L0）、`query_sensor_and_rag`（L0） |
| `L2` | 發佈 Skill 與開立維修工單。必須經人工明確核准（MCP Elicitation）；唯一例外是 `evoskill demo` 評測模式會自動核准（auto-approve，稽核列標為 `evoskill-demo-autoapprove:<reasoner>`），人工核准只發生在瀏覽器流程 | `distill_and_publish_skill`、`open_maintenance_ticket`（L2） |
| `L3` | 一律直接拒絕，不詢問 | 未登錄的工具、安全掃描命中規則的技能、自我宣告 `risk_level: L3` 的技能 |

### 稽核寫入責任

- **MCP server 為所有 MCP tool 呼叫的唯一稽核寫入點**：三個工具共用邊界裝飾器，無論呼叫成功、失敗、被拒或取消，都會寫入一筆 `action_audit_logs`（記錄 `tool_trace`、`risk_level`、`approved`、`router_backend` 與關聯的 `session_id`；蒸餾發佈的紀錄會歸屬到發起蒸餾的批次，因此前端「目前批次」稽核表看得到核准／拒絕結果）。
- **Harness 僅記錄非 tool 的人工動作**：蒸餾時建立影像範本會寫入 `tool="register_exemplar"`（`L2`、`approved=true`），不重複寫入 MCP tool 的稽核紀錄。
- **`router_backend` 標示來源**：瀏覽器流程為 `evoskill-harness:<reasoner>`，`evoskill demo` 自動核准模式為 `evoskill-demo-autoapprove:<reasoner>`。

### LLM 供應商指令的限制

`config/providers.json` 的指令範本在載入時逐一通過 `src/services/llm/command_policy.py` 的 `CommandPolicy` 檢查，違反即拒絕載入（API 與 CLI 都無法以該設定啟動）。每個執行檔一份政策：`prefix`（緊接在執行檔後的子命令）、`pinned`（必須出現且每次都接指定值）、`required`（必須出現）、`forbidden`（不得出現）。釘住與禁止的旗標連同附加寫法（`--flag=值`、`-x值`）一併檢查。

- `claude`：只有 Read 工具（`--tools Read --allowedTools Read`），只能讀 `--add-dir {storageDir}`，必須有 `--safe-mode --strict-mcp-config --no-session-persistence`；禁止其他工具名稱、`--dangerously-skip-permissions`、`--permission-mode`、`--mcp-config`、`--settings` 等。
- `codex`：必須是 `codex exec`；`--sandbox` 只能是 `read-only`（模型產生的指令不能寫檔，也沒有網路），`--cd` 只能是 `{storageDir}`，`--color never`，`-m` 只能接 `{modelName}`，`-c` 只能是 `model_reasoning_effort={effort}`（因此無法以 `-c` 改寫沙箱、核准政策或加掛 MCP 伺服器）；必須有 `--skip-git-repo-check`、`--ephemeral`（不寫工作階段檔）、`--ignore-user-config`（不載入使用者 `config.toml` 的 MCP 伺服器、hooks 與其他覆寫）與 `--`（提示詞一律當成位置參數，不會被解讀為旗標）。禁止 `-s`、`-C`、`--config`、`--model`、`--add-dir`、`--dangerously-bypass-approvals-and-sandbox`、`--dangerously-bypass-hook-trust`、`--full-auto`、`--yolo`、`--approve-for-me`、`-a`／`--ask-for-approval`、`--trust`、`--enable`／`--disable`、`-p`／`--profile`、`--remote`、`--oss`、`--local-provider`、`--worktree`、`-o`／`--output-last-message`、`--output-schema`、`--json`，以及 `resume`、`fork`、`review` 子命令。
- 限制：`read-only` 沙箱仍可讀取本機使用者有權限讀取的檔案（不只 `storage/`），提示詞與影像會送到 OpenAI；codex 的登入資訊仍取自 `~/.codex`。

### 什麼會被直接拒絕

- `src.services.skills.audit()` 命中任一安全規則即判為 `L3` 並直接拒絕發佈（不觸發核准卡）；掃描同時對原文與 CP 精簡（去重複行）後實際要發佈的全文執行，精簡後才出現的命中同樣判為 `L3`：
  - Prompt injection 語句（中／英文）
  - 危險 shell 指令（如 `rm -rf`、`curl ... | sh`、`chmod 777`、`mkfs.`、`dd if=`、`nc -e`）
  - 外部 URL（僅允許合規的本地 `storage://` 與 `skill://machining/.../SKILL.md`）
  - 長度異常的 base64 字串
  - 遞迴呼叫 `distill_and_publish_skill`
  - 隱形 Unicode 控制／格式字元
- Skill frontmatter 自我宣告 `risk_level: L3` 時，一律直接拒絕發佈。
- 檢驗執行階段若遇到 `spec.risk_level` 為 `L2` 以上（須核准或禁止）的 Skill 節點，Harness 會直接拋出 `SafetyError` 並拒絕執行。
- 發佈前置檢查（版本須高於現行版、`requires` 皆已發佈、依賴圖無循環、製程相容：依賴的 `process_type` 須為空或與新技能相同、同名技能的新版本不得改變 `process_type`）在核准前檢查一次；所有發佈以單一全域鎖序列化，核准後在鎖內再完整重跑一次，等待核准期間其他發佈造成的循環或衝突會讓後到者以 tool error 失敗。
- 檢驗展開依賴後若含有其他製程的 Skill 節點，Harness 會拋出 `SafetyError`，不會在本製程工件上執行他製程的範本與條件。
- 發佈為 `L2` 時，若 MCP client 不支援 elicitation、使用者點擊拒絕或等待逾時，均不會寫入 `skill_registry`，並於稽核紀錄留下 `approved=false`。

## 資料來源與授權

| 資料來源 | 用途 | 授權與注意事項 |
|---|---|---|
| **TL-Caxton**（`cemag/tl-caxton`，arXiv:2506.08462，CAXTON 衍生） | `am` 製程影像與 `flow_rate_pct` 感測切片 | MIT 授權；測試用 24 列小樣本置於 `tests/fixtures/` |
| **MVTec LOCO AD**（HF 鏡像 `Rafa612/mvtec_loco`） | `assembly` 製程 `splicing_connectors` 影像切片 | **CC BY-NC-SA 4.0（僅供非商業研究）**；下載後僅存於本機 `storage/datasets/`，不隨 repo 散布 |
| **NIST AMS 300-1 / 200-2** | RAG 製程技術文件 | 美國聯邦公有領域（Public Domain） |

## 已知限制

- **視覺後端辨識力有限**：預設的 OpenCV 模板比對在真實資料集上等於亂猜；選用的 PatchCore 式後端只在 `assembly`（MVTec LOCO）勉強可用，對邏輯異常（接頭數量、配對錯誤）完全看不見，對 `am`（TL-Caxton）無效。VLM 複判能補上一部分，但需要 LLM 供應商（agy、Claude Code CLI 或 Codex CLI），每張約多 6 秒。
- **Prompt 訓練的取捨**：以平衡準確率為獎勵的改寫會用誤報換召回；樣本小時容易過擬合。最佳清單只在 holdout 上評一次，且必須經 L2 人工核准才生效。
- **供應商切換以 run 為單位**：切換只影響之後開始的 run；`EVOSKILL_LLM_*` 環境變數會在重啟時覆寫前端儲存的選擇。
- **離線 Embedding 不支援跨語言**：預設 `HashEmbedder` 為字面 token／字元 n-gram 特徵雜湊，使用中文提問檢索英文 NIST 文件時相似度極低；如需跨語言語意檢索請切換至 API Embedding。
- **TL-Caxton 感測欄位單一且與標註耦合**：資料集僅提供 `flow_rate_pct` 一項感測欄位，且該資料集的良品／瑕疵標籤本身即依流量區間定義。
- **黑名單掃描並非絕對防線**：`skills.audit()` 以正則與規則黑名單實作，無法窮舉所有變形攻擊；真正的安全防線為 L2 人工核准檢視 `SKILL.md` 全文。
- **無身分驗證與本機限定**：FastAPI 與 FastMCP 皆無登入與權限控制，預設僅綁定 `127.0.0.1`；PostgreSQL 容器也只綁 `127.0.0.1:5433`，且使用開發用預設帳密，請勿直接暴露於公網。
- **線上最近鄰參考的前提**：只有對應到資料集類別、且該類別參考池已全部 `index-images` 的製程才會附最近鄰參考；第一次查詢會在 MCP 行程載入 DINOv2（約數秒），之後每次定位多一次 CPU 嵌入。上傳影像的拍攝條件與資料集不同時，最近鄰與校正門檻都不保證適用；校正範圍不含待測圖本身，所以門檻是否合用仍取決於校正集是否代表線上影像。
- **Run 狀態僅存於行程記憶體**：進行中的 SSE 事件佇列與 L2 待核准狀態保存於 API 行程記憶體中，重啟服務即失效。

### 未納入／後續

- **資料集**：官方 CAXTON（Cambridge Apollo）與 CNC Mill Tool Wear（Kaggle）未納入本版切片。
- **視覺模型**：Anomalib 套件、像素級熱力圖、GPU 推論與 MCP Tasks 背景執行未納入；本版的 PatchCore 式後端是以 torchvision 自行實作的 CPU 版本，沒有做門檻校正或 coreset 抽樣。
- **基礎設施**：三個獨立的 MCP server、MinIO、Celery、Alembic、Next.js 未納入（單一 server、本機檔案、單一 `schema.sql`、單頁前端已涵蓋全部流程）；完整研究計劃的其餘資料表（`equipment_assets`、`rag_documents`、`skill_dependencies`、`harness_runs`、`chat_messages`）未建，對話與 run 狀態只存在記憶體與 `logs/app.log`。
- **評測**：MMAD 基準（39,672 題）與計劃書的 B1–B5 消融、MCP-SafetyBench 紅隊均未執行；本版以「證據來源消融」與「自建紅隊語料」代替，兩者不等同於前者。
- **影像向量檢索**：RAG 語料只有文字型 NIST 文件，沒有影像檢索。

## 關閉與清理

1. 停止 `evoskill api` 與 `evoskill mcp`：在各自終端機按下 `Ctrl+C`，或以 `kill <PID>` 終止該程序。
2. 停止並移除資料庫容器（保留 PostgreSQL 資料卷，下次啟動不需重跑 `seed`）：

```bash
docker compose down
```

若要**一併刪除 PostgreSQL volume 內的全部資料**（包含所有批次、技能與稽核紀錄），請加上 `-v`：

```bash
docker compose down -v
```
