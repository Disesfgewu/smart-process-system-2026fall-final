# EvoSkill-MCP

EvoSkill-MCP 是一個面向智慧加工產線的異常檢驗與技能蒸餾原型系統。當產線換線後出現系統尚未見過的新瑕疵時，初始檢驗只會回傳無法判定，避免盲猜。工程師複判一次並框出瑕疵影像範本後，系統會結合視覺範本、異常感測條件與製程文件檢索語句，將經驗蒸餾為一份 `SKILL.md` 文件。該技能須通過自動化安全掃描與 L2 人工核准（MCP Elicitation；終端機 `evoskill demo` 例外，為自動核准的評測模式）才能熱發佈至 PostgreSQL；後續遇到同類工件時，系統即可動態展開技能依賴圖（Skill DAG）並經由 MCP 工具完成檢驗與全程稽核。

## 架構一覽

整個系統收斂為單一 Python 套件 `evoskill/`、一份單頁前端 `frontend/index.html` 與一個 PostgreSQL（pgvector）容器：

```text
瀏覽器 (frontend/index.html)
   │  REST + SSE (http://127.0.0.1:8791)
   ▼
FastAPI (evoskill/api.py)
   │  呼叫 inspect / distill
   ▼
Harness (evoskill/harness.py) ──► Reasoner (evoskill/llm.py：RuleReasoner / CliLlmRouter)
   │  MCP streamable-HTTP (http://127.0.0.1:8790/mcp)
   │  含 L2 Elicitation 人工核准回呼
   ▼
FastMCP Server (evoskill/mcp_server.py)
   ├── tools: oneshot_visual_locate / query_sensor_and_rag / distill_and_publish_skill
   ├── resource: skill://machining/{name}/SKILL.md
   ├── VisionBackend (evoskill/vision.py：OpenCV 模板比對)
   ├── Embedder (evoskill/embedding.py：HashEmbedder / OpenAIEmbedder)
   └── Skills & Safety (evoskill/skills.py, evoskill/safety.py, evoskill/sensors.py)
   │
   ▼
Repository (evoskill/repository.py) ──► PostgreSQL 16 + pgvector (localhost:5433，7 張資料表)
```

主要模組職責：

- `evoskill/domain.py`：全專案唯一的領域型別定義（Pydantic v2 `frozen` 模型），供 DB、MCP、REST 與 SSE 共用。
- `evoskill/config.py`：設定載入（`EVOSKILL_*`）、統一日誌設定（`setup_logging`）、`storage://` URI 解析與原子寫檔。
- `evoskill/seed.py`：公開資料集下載、清洗、切片入庫與 NIST 製程文件切片。
- `evoskill/cli.py`：`evoskill {seed,mcp,api,demo}` 命令列入口。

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

此步驟會下載公開資料集至 `storage/datasets/`、下載 NIST PDF 至 `storage/docs/`，清空並重建 7 張資料表，並預先發佈基礎技能 `general-inspection`（重跑具冪等性，會保留 `storage/datasets/` 與 `storage/docs/` 快取）。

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
| `EVOSKILL_REASONER` | `rule` | 推理器策略：`rule`（離線模板）或 `llm`（`CliLlmRouter`） |
| `EVOSKILL_MODELS_CONFIG` | `config/models.example.json` | LLM 模型設定檔路徑（`reasoner=llm` 時讀取） |
| `EVOSKILL_VISION_BACKEND` | `template` | 預設視覺後端：`template`（OpenCV 模板比對）或 `patchcore`（few-shot 異常偵測，需選用相依） |
| `EVOSKILL_VISION_BACKEND_BY_PROCESS` | `{}` | 依製程覆寫視覺後端的 JSON，例如 `{"assembly":"patchcore"}` |
| `EVOSKILL_MCP_TOOL_TIMEOUT_S` | `120` | Harness 等待一般 MCP tool 回應的上限（秒） |
| `EVOSKILL_MCP_PUBLISH_TIMEOUT_S` | `600` | Harness 等待發佈類 tool（含人工核准）的上限（秒） |
| `EVOSKILL_LOG_FILE` | `app.log` | 後端日誌檔案路徑（相對於工作目錄；設為空字串則只寫入終端機 stderr） |
| `EVOSKILL_LOG_LEVEL` | `INFO` | 後端日誌等級：`DEBUG`、`INFO`、`WARNING`、`ERROR`、`CRITICAL` |

### 查看後端日誌

`evoskill mcp`、`evoskill api`、`evoskill seed`、`evoskill demo` 皆透過單一設定點將日誌同時輸出至終端機 stderr 與 `EVOSKILL_LOG_FILE`（預設為工作目錄下的 `app.log`），uvicorn 的啟動與 HTTP 存取日誌也會一併導入同一組 handler。

即時追蹤日誌：

```bash
tail -f app.log
```

日誌格式為 `時間 等級 [component pid] logger: 訊息`，例如：

```text
2026-11-28 10:20:00,123 INFO [mcp 48120] evoskill.mcp_server: Starting EvoSkill MCP server at http://127.0.0.1:8790/mcp
2026-11-28 10:20:05,456 INFO [api 48135] uvicorn.access: 127.0.0.1:54321 - "GET /api/sessions HTTP/1.1" 200
```

- `mcp` 與 `api` 兩個常駐行程會以附加模式寫入同一個 `app.log`，可透過 `[component pid]`（`seed`、`mcp`、`api`、`demo` 與行程編號）區分來源。
- 為避免多行程同時輪替檔案造成競爭，日誌檔**不做自動輪替**；長時間執行後請自行清理（如刪除或清空 `app.log`）。若不需寫檔，於 `.env` 設為 `EVOSKILL_LOG_FILE=` 即可。

### 改用 LLM 推理與更換 `agy` 模型

1. 在 `.env` 中設定：
   ```env
   EVOSKILL_REASONER=llm
   EVOSKILL_MODELS_CONFIG=config/models.example.json
   ```
2. `config/models.example.json` 支援 CLI（`agy`、`claude`、`codex`）與 OpenAI 相容 API 雙軌路由（`CliLlmRouter`），會依 `tier` 順序嘗試，若全部失敗則回傳 `BackendError`（不會默默退回 `rule`）。
3. **更換 `agy` 模型**：編輯設定檔中 `"provider": "agy"` 項目的 `"modelName"` 即可；`command` 中的 `"{modelName}"` 佔位符會自動代入該欄位值，不必改動 `command` 陣列：
   ```json
   {
     "provider": "agy",
     "protocol": "cli",
     "modelName": "gemini-4-neon-high",
     "command": ["agy", "--model", "{modelName}", "-p", "{prompt}"],
     "tier": 3
   }
   ```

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

在 `.env` 中設定：

```env
EVOSKILL_EMBEDDER=openai
EVOSKILL_EMBEDDING_API_KEY=你的金鑰
EVOSKILL_EMBEDDING_URL=https://api.openai.com/v1
EVOSKILL_EMBEDDING_MODEL=text-embedding-3-small
```

> 切換 Embedding 後，請重新執行 `uv run evoskill seed`，以確保資料庫中的文字向量皆由同一組 Embedding 模型產生。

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

**視覺方法的獨立量測**（`experiments/vision_backends.py`，結果在 `experiments/results/vision_backends.json`；每個切片 189–212 張測試圖、5 個亂數種子、16 張良品參考，image-level AUROC）：

| 切片 | 模板比對 | PatchCore 式 | DINOv2 最近鄰 | 範本對比 |
|---|---:|---:|---:|---:|
| TL-Caxton 過擠出（全部） | 0.51 | 0.47 | 0.53 | 0.53 |
| TL-Caxton 過擠出（流量 ≥150） | 0.49 | 0.48 | 0.57 | 0.55 |
| LOCO 接頭 邏輯異常 | 0.50 | 0.80 | 0.74 | 0.55 |
| LOCO 接頭 結構異常 | 0.49 | 0.79 | 0.72 | 0.56 |
| LOCO 圖釘 結構異常 | 0.50 | 0.73 | 0.61 | 0.61 |

模板比對在所有切片都等於亂猜；PatchCore 式在 MVTec LOCO 上勉強可用；TL-Caxton 的過擠出用任何 few-shot 通用特徵都分不開，所以 `am` 維持以感測條件為主。

## 安全模型

### L0–L3 風險分級

| 等級 | 執行政策 | 對應動作／工具 |
|---|---|---|
| `L0` / `L1` | 自動執行，不詢問 | `oneshot_visual_locate`（L0）、`query_sensor_and_rag`（L0） |
| `L2` | 必須經人工明確核准（MCP Elicitation）；唯一例外是 `evoskill demo` 評測模式會自動核准（auto-approve，稽核列標為 `evoskill-demo-autoapprove:<reasoner>`），人工核准只發生在瀏覽器流程 | `distill_and_publish_skill`（L2） |
| `L3` | 一律直接拒絕，不詢問 | 未登錄的工具、安全掃描命中規則的技能、自我宣告 `risk_level: L3` 的技能 |

### 稽核寫入責任

- **MCP server 為所有 MCP tool 呼叫的唯一稽核寫入點**：三個工具共用邊界裝飾器，無論呼叫成功、失敗、被拒或取消，都會寫入一筆 `action_audit_logs`（記錄 `tool_trace`、`risk_level`、`approved`、`router_backend` 與關聯的 `session_id`；蒸餾發佈的紀錄會歸屬到發起蒸餾的批次，因此前端「目前批次」稽核表看得到核准／拒絕結果）。
- **Harness 僅記錄非 tool 的人工動作**：蒸餾時建立影像範本會寫入 `tool="register_exemplar"`（`L2`、`approved=true`），不重複寫入 MCP tool 的稽核紀錄。
- **`router_backend` 標示來源**：瀏覽器流程為 `evoskill-harness:<reasoner>`，`evoskill demo` 自動核准模式為 `evoskill-demo-autoapprove:<reasoner>`。

### 什麼會被直接拒絕

- `evoskill.skills.audit()` 命中任一安全規則即判為 `L3` 並直接拒絕發佈（不觸發核准卡）；掃描同時對原文與 CP 精簡（去重複行）後實際要發佈的全文執行，精簡後才出現的命中同樣判為 `L3`：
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

- **視覺後端辨識力有限**：預設的 OpenCV 模板比對在真實資料集上等於亂猜；選用的 PatchCore 式後端只在 `assembly`（MVTec LOCO）勉強可用（保留集 15/20，仍漏掉一半瑕疵），對 `am`（TL-Caxton）無效。
- **離線 Embedding 不支援跨語言**：預設 `HashEmbedder` 為字面 token／字元 n-gram 特徵雜湊，使用中文提問檢索英文 NIST 文件時相似度極低；如需跨語言語意檢索請切換至 API Embedding。
- **TL-Caxton 感測欄位單一且與標註耦合**：資料集僅提供 `flow_rate_pct` 一項感測欄位，且該資料集的良品／瑕疵標籤本身即依流量區間定義。
- **黑名單掃描並非絕對防線**：`skills.audit()` 以正則與規則黑名單實作，無法窮舉所有變形攻擊；真正的安全防線為 L2 人工核准檢視 `SKILL.md` 全文。
- **無身分驗證與本機限定**：FastAPI 與 FastMCP 皆無登入與權限控制，預設僅綁定 `127.0.0.1`；PostgreSQL 容器也只綁 `127.0.0.1:5433`，且使用開發用預設帳密，請勿直接暴露於公網。
- **Run 狀態僅存於行程記憶體**：進行中的 SSE 事件佇列與 L2 待核准狀態保存於 API 行程記憶體中，重啟服務即失效。

### 未納入／後續

- **資料集**：官方 CAXTON（Cambridge Apollo）與 CNC Mill Tool Wear（Kaggle）未納入本版切片。
- **視覺模型**：OS2D 單樣本定位與 Anomalib 套件（含 GPU 推論、MCP Tasks 背景執行）未納入；本版的 PatchCore 式後端是以 torchvision 自行實作的 CPU 版本，沒有做門檻校正或 coreset 抽樣。
- **基礎設施與評測**：MinIO、Celery、Alembic、Next.js、MMAD 基準評測與 B1–B5 消融實驗均未納入本版原型。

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
