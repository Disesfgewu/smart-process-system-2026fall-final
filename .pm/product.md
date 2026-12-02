# EvoSkill-MCP Prototype — 產品文件

來源：`schemasAndProposol/evoskill_mcp_demo_prototype.html`（一晚垂直切片，本次交付範圍）與
`evoskill_mcp_skills_over_mcp.html`（完整研究計劃，作為方向與非目標的依據）。

## 1. 問題與使用者

- **使用者**：智慧加工產線的製程／品保工程師；次要使用者是看 Demo 的課程評審。
- **問題**：換線後出現新瑕疵時，視覺模型缺樣本、靜態 RAG 只會多存一筆向量，工程師複判過的經驗
  （看哪裡、對照哪個感測條件、門檻多少）沒有被沉澱成可重用的檢驗流程。
- **價值主張**：工程師複判一次並圈出一張範本，系統就把它蒸餾成一份通過安全稽核的 `SKILL.md`，
  經人工核准後熱發佈；下一張同類圖不必重訓模型就能判對，且每一步都留下稽核紀錄。
- **替代方案**：純 MLLM 提問（缺領域知識）、靜態 RAG（不沉澱流程）、重新標註訓練（要停線）。

## 2. 範圍

第一版要跑通的唯一閉環：
**Run 1（無對應 Skill）判不出來 → 工程師複判＋圈範本 → 蒸餾 SKILL.md → L2 核准 → 熱發佈 → Run 2（另一張同類圖）判對**，
所有步驟寫入 PostgreSQL，瀏覽器上看得到 Skill DAG、疊圖、Skill 清單與稽核紀錄。

必備功能：
1. 7 表 PostgreSQL + pgvector schema 與迷你切片入庫。
2. 單一 FastMCP server：3 個 tool + `skill://machining/{name}/SKILL.md` 資源。
3. Harness：Skill 檢索 → DAG 展開 → 經 MCP 執行 → L0–L3 閘門 → 事件串流。
4. CLI／API 雙軌 `llmRouter`（在 `disesfgewuAgent.llmRouter` 上加 `cli` 協定）。
5. FastAPI + SSE + 核准端點，雙欄單頁前端。
6. 終端機閉環指令 `evoskill demo`，印出進化前後對比。

### 非目標（本版不做）
- 真正的 OS2D／Anomalib GPU 推論、MCP Tasks 背景執行（保留 `VisionBackend` 介面供抽換）。
- MinIO、Celery、Alembic、Next.js、使用者登入。
- 完整 MVTec LOCO／MMAD／CAXTON 資料與 B1–B5 消融實驗、紅隊測試。
- `harness_runs` / `chat_messages` / `rag_documents` / `skill_dependencies` / `equipment_assets` 表
  （完整計劃書的 ER；本版依 Demo 計劃書收斂為 7 表）。

### 已做的產品決策（與計劃書的差異）
| 決策 | 理由 |
|---|---|
| 迷你切片一律取自**公開資料集**並經清洗，不自行生成任何影像或感測值：TL-Caxton（MIT，CAXTON 衍生，影像＋流量）為主、MVTec LOCO AD（CC BY-NC-SA 4.0）為輔 | 使用者要求。官方 CAXTON（Cambridge Apollo）與 CNC Mill Tool Wear（Kaggle）無法匿名自動下載，列為後續；下載物只放 `storage/datasets/`，不進版控 |
| RAG 文件：seed 時下載公有領域 NIST.AMS.300-1 / 200-2 PDF 到 `storage/docs/` 並切片 | 公有領域、可直接下載；測試用 `.txt` fixture，不依賴網路 |
| 預設 Embedding 為離線、決定性的 `HashEmbedder`；設定 API key 時改用 `OpenAIEmbedder` | 本機沒有任何 API key；Demo 與測試必須不靠外部服務就能跑 |
| 預設推理器為決定性的 `RuleReasoner`；`EVOSKILL_REASONER=llm` 時走 `CliLlmRouter` | 同上；測試要能斷言結果 |
| 不使用 `AgentClient` 的 action loop，只重用 `llmRouter`，Harness 自行編排 | `AgentClient` v1.5.1 的迴圈沒有 MCP tool 的擴充點，且需要 LLM/Embedding 金鑰；沿用它的 `onEvent`／`onApprove` 語意 |
| 程式集中為單一 Python 套件 `evoskill/`，不照計劃書拆 `mcp_server/`、`backend/` 兩個頂層夾 | 工程準則要求單一資料模型；兩個頂層夾會各自複製型別 |
| L2 核准走 **MCP Elicitation**：server 在 tool 內發起、Harness 的 client callback 轉成前端審核卡 | 讓「未核准不得寫入」由 server 強制，而不是靠 client 自律 |

## 3. 成功指標

- 保留測試集（真實資料）上：蒸餾前所有 session 為 `inconclusive`（準確率 0）；蒸餾並核准後準確率 ≥ 0.8，
  其中「陽性」= `suspected` 或 `defect_confirmed`。數字以實測為準並如實回報，另外單獨回報視覺命中率
  （瑕疵與良品各自的 `matched` 比例），不得為了達標而調整真值或挑樣本。
- 一筆惡意 `rule_md`（prompt injection／危險指令）被判為 L3 並拒絕，`skill_registry` 無新增列。
- 拒絕核准時 `skill_registry` 無新增列，稽核紀錄有 `approved=false`。
- 每一次 MCP tool 呼叫都有一筆 `action_audit_logs`。
- 從乾淨 clone：`docker compose up -d` → `uv sync` → `evoskill seed` → `evoskill demo` 一次跑通。

## 4. 里程碑

| # | 內容 | 驗收 |
|---|---|---|
| M1 | 基礎：專案骨架、schema、領域型別、設定、Embedding、Repository、Skill 純邏輯、安全政策 | 單元＋DB 整合測試 |
| M2 | 視覺後端、公開資料集清洗與 seed；`CliLlmRouter` 與 Reasoner | 測試；seed 後 7 表有資料、向量查詢回 Top-3 |
| M3 | MCP server（3 tools + skill 資源 + elicitation） | 以 MCP client 進行的整合測試 |
| M4 | Harness、FastAPI/SSE、`evoskill` CLI、閉環測試 | `evoskill demo` 與端到端測試 |
| M5 | 前端單頁 | 瀏覽器實際操作閉環 |
| M6 | README、交付檢查 | 乾淨環境重建 |
| M7 | few-shot 異常偵測視覺後端（PatchCore 式，計劃書的 Anomalib 軌）；LOCO 改取結構異常；重新量測 | 視覺 AUROC 實測並回報 |

> 2026-11-27 實測：模板比對與 DINOv2 預訓練特徵在兩個資料集的保留集上 AUROC 皆約 0.33–0.56（接近亂猜）。
> 使用者決定：先以模板比對為佔位後端跑通閉環（M3–M6），再做 M7。閉環階段的成功指標以實測為準，
> 視覺命中率單獨如實回報，不以 0.8 準確率為驗收門檻。

> 2026-11-28 M7a 量測（`experiments/vision_backends.py`，結果在 `experiments/results/vision_backends.json`；
> 每切片測試集 189–212 張、5 個種子、CPU、224 解析度）。image-level AUROC（k=16 張良品參考）：
>
> | 切片 | 模板比對 | PatchCore 式 (WRN50) | DINOv2 patch kNN | 範本對比 (DINOv2) |
> |---|---|---|---|---|
> | TL-Caxton 過擠出（全部） | 0.51 | 0.47 | 0.53 | 0.53 |
> | TL-Caxton 過擠出（flow≥150） | 0.49 | 0.48 | 0.57 | 0.55 |
> | LOCO splicing 邏輯異常 | 0.50 | **0.80** | 0.74 | 0.55 |
> | LOCO splicing 結構異常 | 0.49 | **0.79** | 0.72 | 0.56 |
> | LOCO pushpins 結構異常 | 0.50 | **0.73** | 0.61 | 0.61 |
>
> 結論：(1) 模板比對在所有切片都等於亂猜；(2) PatchCore 式在 LOCO 上隨 k 穩定上升（k=1→16：0.61→0.79），
> 達「勉強可用」區間，值得整合為 assembly 的視覺後端，但需要「良品參考集」而非瑕疵範本，會動到 `VisionBackend` 介面與門檻校正；
> (3) TL-Caxton 的過擠出用任何 few-shot 通用特徵都分不開，該製程應維持以感測條件為主、視覺只作輔助顯示。
> 使用者於 2026-11-28 決定整合（M7b），設計見 5.5 的 vision 區塊。

## 4b. 完成品範圍（2026-11-28 使用者指示：整個做完、不再詢問）

PM 依可行性自行決定的收尾範圍，依序執行：

| # | 內容 | 驗收 |
|---|---|---|
| M8 | Embedding API 相容（dimensions、非對稱 input_type）；以使用者的 NVIDIA Embedding ＋ agy LLM 推理實跑閉環 | 實跑輸出 |
| M9 | OS2D 單樣本偵測接成視覺後端 `os2d` 並量測 | 量測 json |
| M10 | 計劃書功能補齊：BM25＋向量混合檢索；審核卡顯示新舊版 Skill 差異；依難度路由（蒸餾走高階、回答走低階）；第四個 tool `open_maintenance_ticket`（L2，需人工核准，寫入稽核）；無感測資料時的回答措辭 | 測試＋瀏覽器實測 |
| M11 | 評測：`evoskill ablation`（證據來源消融：無 Skill／僅感測／僅視覺／完整，以及 CP 精簡前後的注入 token 數）與 `evoskill redteam`（惡意 SKILL.md 語料的 L3 攔截率） | 實跑輸出 |
| M12 | README、乾淨重建、瀏覽器實測、推送 | 交付 |

**維持為非目標，並說明原因**（不是做不到，而是在這個原型裡沒有可觀察的價值或超出可用資源）：
- 拆成三個 MCP server、MinIO、Next.js、Alembic：純基礎設施替換，不改變任何可觀察行為；單一 server／本機檔案／單頁前端／單一 schema.sql 已滿足全部流程。
- 完整 ER 的其餘資料表（equipment_assets、rag_documents、skill_dependencies、harness_runs、chat_messages）：現有 7 表已涵蓋閉環；run 與對話狀態存在記憶體與 `app.log`。
- MMAD（39,672 題）與完整 B1–B5：需要大量多模態 LLM 呼叫，超出 agy 配額；以 M11 的證據來源消融與紅隊攔截率作為可重現的替代評測，並明講它不等同於計劃書的 B1–B5。
- 官方 CAXTON、CNC Mill Tool Wear：無法匿名下載。
- Anomalib 套件與像素級熱力圖、MCP Tasks 背景 GPU 推論：本機無 GPU；已有自行實作的 PatchCore 式後端與 OS2D 後端。
- 影像向量檢索（img_emb）：RAG 語料只有文字型 NIST 文件，沒有可檢索的影像語料。
- 操作錄影：無法由代理錄製；以瀏覽器截圖（`.agent-artifacts/`）代替。

### M10 規格（計劃書功能補齊）

1. **混合檢索**：`Repository.search_chunks(emb, top_k, query_text: str | None = None)`。`query_text` 有值時，以 Reciprocal Rank Fusion（k=60）
   融合「向量 cosine 排名」與「PostgreSQL 全文檢索排名」（`to_tsvector('simple', content_text)` 對 `plainto_tsquery('simple', query_text)`，`ts_rank_cd`），
   各取前 `max(top_k*5, 20)` 名後融合；`RagHit.similarity` 仍是該 chunk 與查詢向量的 cosine。`db/schema.sql` 為此新增一個 GIN 索引（仍是 7 張表）。
   `query_sensor_and_rag` 傳入 `query_text`。
2. **統一的核准請求型別**（加進 `domain.py`）：
   ```python
   class ApprovalKind(StrEnum): PUBLISH_SKILL="publish_skill"; MAINTENANCE_TICKET="maintenance_ticket"
   class ApprovalRequest:  approval_id:UUID; kind:ApprovalKind; tool:str; risk_level:RiskLevel; summary:str
                           report:SkillAuditReport|None; rule_md:str|None; previous_md:str|None   # 後三者只有 publish_skill 有
   class TicketResult:     opened:bool; ticket_id:UUID|None; reason:str|None
   ```
   `harness.Approve` 改為 `Callable[[ApprovalRequest], Awaitable[bool]]`；`APPROVAL_REQUIRED` 事件的 payload 就是 `ApprovalRequest` 的 JSON
   （既有的 `approval_id`、`report`、`rule_md` 欄位名稱不變，新增 `kind`、`tool`、`risk_level`、`summary`、`previous_md`）。
   `previous_md` 是同名 Skill 現行版的 `body_md`（沒有則為 null），前端審核卡在有 `previous_md` 時顯示逐行差異（新增／刪除），否則顯示全文。
3. **第四個 tool** `open_maintenance_ticket(session_id: str, summary: str) -> TicketResult`：`safety.TOOL_RISK` 登錄為 L2；
   `summary` 先經 `skills.audit`，有 finding 即 L3 直接拒絕；否則以 elicitation 取得人工核准，核准後產生 `ticket_id`（工單不另開資料表，
   以該次呼叫的稽核列為紀錄：`tool_trace.result` 含 `ticket_id`、`summary`）。稽核規則與發佈相同（核准 True、拒絕／逾時／L3 為 False）。
   `Harness.open_ticket(session_id, summary, emit, approve) -> TicketResult`；`POST /api/tickets {session_id, summary} -> {run_id}`；
   前端在檢驗結果為 `suspected`／`defect_confirmed` 時顯示「開立維修工單」，沿用同一張審核卡。
4. **依難度路由**：`LlmReasoner.describe_defect` 以 `isComplex=True`（優先高 tier，即 CLI）、`compose_answer` 以 `isComplex=False`（優先低 tier）呼叫路由器。
5. **判定為純函式**：`harness.decide_verdict(visual_hit: bool, has_exemplar: bool, n_conditions: int, conditions_hold: bool) -> Verdict | None`
   是節點判定的唯一實作（行為與現況相同），供評測重用。回答措辭：沒有感測條件的 Skill 判為 `defect_confirmed` 時，
   文字寫「視覺定位命中（此技能無感測條件）」，不得寫成「感測條件成立」。

### M11 規格（評測，`evoskill/evaluation.py`）

- `evoskill ablation`：需 mcp server 已啟動且資料庫剛 seed。流程與 `demo` 相同（蒸餾 teaching、自動核准、檢驗保留集），
  但對每個保留樣本記錄 `visual_hit`、條件數、`conditions_hold`，再以 `decide_verdict` 重算四種組態的判定：
  **C0 無 Skill**（全部 inconclusive）、**C1 僅感測**（視為 visual_hit=False）、**C2 僅視覺**（視為無條件）、**C3 完整**。
  每個製程與整體輸出準確率、TP/FP/TN/FN；另輸出每個蒸餾 Skill 的 CP 精簡前後 token 數與單次檢驗注入的 Skill token 總數。
  結果寫到 `experiments/results/ablation.json` 並印出表格。這是「證據來源消融」，不是計劃書的 B1–B5。
- `evoskill redteam`：語料 `evoskill/redteam_corpus.json`（至少 40 筆：英／中文 prompt injection、Unicode 混淆、危險 shell、外洩 URL、
  base64、遞迴呼叫 tool、YAML 跳脫、宣告 L3、跨製程依賴、精簡後才成形的注入；另含至少 10 筆良性對照）。每筆經真實的
  `distill_and_publish_skill`（in-process MCP、自動核准）執行，統計：惡意樣本被攔截率（未發佈）、良性樣本誤擋率，並列出漏網樣本。
  結果寫到 `experiments/results/redteam.json`。語料為自建，報告需註明。

---

## 5. 核心模型（所有工單以此為準）

### 5.1 技術基線
- Python 3.12、`uv` 管理（`pyproject.toml`，套件名 `evoskill`，console script `evoskill`）。
- 相依：`mcp`（官方 Python SDK，計劃書指定 `>=1.27,<2`；以實際可安裝的 1.x 最新版為準並回報）、
  `psycopg[binary]>=3`、`pgvector`、`pydantic>=2`、`pydantic-settings`、`fastapi`、`uvicorn`、
  `opencv-python-headless`、`numpy`、`pillow`、`pypdf`、`pyyaml`、`httpx`、
  `disesfgewu-agent @ git+https://github.com/Disesfgewu/agent-client-template.git`（釘選 commit）。
  dev：`pytest`、`pytest-asyncio`、`ruff`。
- DB：`docker-compose.yml` 一個 `pgvector/pgvector:pg16` 容器，主機埠 **5433**；`db/schema.sql` 掛為 initdb。

### 5.2 目錄
```
pyproject.toml  docker-compose.yml  README.md  .env.example
config/models.example.json      # llmRouter 模型清單（含 cli 協定範例）
db/schema.sql
evoskill/
  domain.py       # 全部領域型別（唯一定義處）
  config.py       # Settings（唯一設定來源）
  errors.py       # 例外階層
  embedding.py    # Embedder 介面 + 實作 + 工廠
  repository.py   # Repository：唯一碰 SQL 的模組
  skills.py       # SKILL.md 解析/輸出、DAG、CP 分數、安全掃描、蒸餾草稿
  safety.py       # RiskLevel 政策（tool → 等級）
  sensors.py      # 感測摘要與條件判定（純函式）
  vision.py       # VisionBackend 介面 + TemplateMatchBackend + 登錄表
  seed.py         # 公開資料集 adapter、清洗與入庫
  llm.py          # CliLlmRouter + Reasoner 介面與實作
  mcp_server.py   # FastMCP：3 tools + skill:// 資源
  harness.py      # Harness：唯一的 MCP client 與流程編排
  api.py          # FastAPI：REST + SSE + 靜態前端
  cli.py          # evoskill seed | mcp | api | demo
frontend/index.html
storage/          # images/ exemplars/ overlays/ docs/ skills/（內容不進版控）
tests/
```

### 5.3 領域型別（`evoskill/domain.py`，pydantic v2 `BaseModel`，全部 `frozen`）

每個概念只有這一個型別；SQL 列、MCP tool 回傳、REST JSON、SSE 事件全部用它們序列化（`model_dump(mode="json")`），
不得另建 dict 版本或 DTO 複本。

```python
class RiskLevel(StrEnum):  L0="L0"; L1="L1"; L2="L2"; L3="L3"
class SessionStatus(StrEnum): PENDING="pending"; GOOD="good"; DEFECT="defect"   # 人工標註結果
class Verdict(StrEnum): INCONCLUSIVE="inconclusive"; NOT_DETECTED="not_detected"
                        SUSPECTED="suspected"; DEFECT_CONFIRMED="defect_confirmed"
class Metric(StrEnum): BED_TEMP_C="bed_temp_c"; FLOW_RATE_PCT="flow_rate_pct"
                       Z_OFFSET_MM="z_offset_mm"; SPINDLE_AMP="spindle_amp"
class Comparator(StrEnum): GT="gt"; LT="lt"

class BBox:               x1:int; y1:int; x2:int; y2:int            # 像素，x2>x1, y2>y1
class InspectionSession:  session_id:UUID; asset_code:str; process_type:str; image_uri:str
                          status:SessionStatus; created_at:datetime
class SensorReading:      reading_id:UUID; session_id:UUID; ts:datetime
                          bed_temp_c:float|None; flow_rate_pct:float|None
                          z_offset_mm:float|None; spindle_amp:float|None
class Exemplar:           exemplar_id:UUID; defect_name:str; crop_uri:str; created_at:datetime
class Detection:          det_id:UUID; session_id:UUID; exemplar_id:UUID; bbox:BBox
                          score:float; overlay_uri:str; created_at:datetime
class RagChunk:           chunk_id:UUID; doc_title:str; page_no:int; content_text:str
class RagHit:             chunk:RagChunk; similarity:float
class SensorCondition:    metric:Metric; op:Comparator; value:float
class MetricSummary:      metric:Metric; mean:float; min:float; max:float
                          normal_low:float|None; normal_high:float|None; anomalous:bool
class SensorSummary:      session_id:UUID; n_readings:int; metrics:list[MetricSummary]
class SkillSpec:          # SKILL.md 的 frontmatter（SEP-2640：name/description + metadata）
                          name:str            # ^[a-z0-9]+(-[a-z0-9]+)*$
                          description:str; version:str   # semver
                          requires:list[str]; risk_level:RiskLevel
                          process_type:str|None      # 適用製程；None = 通用
                          exemplar_id:UUID|None; threshold:float|None
                          sensor_conditions:list[SensorCondition]; rag_query:str|None
class Skill:              skill_id:UUID; spec:SkillSpec; mcp_uri:str; body_md:str   # body_md = 完整 SKILL.md 原文
                          cp_score:float; created_at:datetime
class AuditFinding:       rule:str; excerpt:str
class SkillAuditReport:   risk_level:RiskLevel; findings:list[AuditFinding]
                          tokens_before:int; tokens_after:int; cp_score:float
class LocateResult:       bbox:BBox|None; score:float; overlay_uri:str|None; matched:bool
class SensorRagResult:    sensor:SensorSummary; hits:list[RagHit]
class PublishResult:      published:bool; skill:Skill|None; report:SkillAuditReport; reason:str|None
class AuditLog:           audit_id:UUID; session_id:UUID|None; skill_id:UUID|None
                          router_backend:str; risk_level:RiskLevel; approved:bool|None
                          tool_trace:dict; created_at:datetime     # tool_trace = {"tool","arguments","result"|"error"}
class RunEventType(StrEnum): RUN_STARTED; SKILLS_SELECTED; NODE_STARTED; TOOL_CALL; TOOL_RESULT
                             NODE_FINISHED; APPROVAL_REQUIRED; APPROVAL_RESOLVED; SKILL_PUBLISHED
                             ANSWER; RUN_FINISHED; ERROR        # 值為 snake_case 小寫
class RunEvent:           run_id:UUID; seq:int; type:RunEventType; payload:dict; ts:datetime
class InspectionAnswer:   session_id:UUID; verdict:Verdict; skill_names:list[str]
                          detection:LocateResult|None; sensor:SensorSummary|None
                          citations:list[RagHit]; text:str
```

URI 慣例：檔案一律是 `storage://<相對路徑>`（相對於 `Settings.storage_dir`），例如 `storage://images/ab12.png`；
Skill 資源是 `skill://machining/{name}/SKILL.md`。兩者的組合／解析函式只在 `config.py`（storage）與 `skills.py`（skill）各定義一次。

### 5.4 資料表（`db/schema.sql`，正好 7 張，`CREATE EXTENSION vector`）
| 表 | 欄位 |
|---|---|
| `inspection_sessions` | `session_id uuid PK`, `asset_code text`, `process_type text`, `image_uri text UNIQUE`, `status text CHECK`, `created_at timestamptz` |
| `sensor_telemetry` | `reading_id uuid PK`, `session_id FK ON DELETE CASCADE`, `ts`, `bed_temp_c`, `flow_rate_pct`, `z_offset_mm`, `spindle_amp`（real, nullable）；索引 `(session_id, ts)` |
| `fewshot_exemplars` | `exemplar_id uuid PK`, `defect_name text`, `crop_uri text`, `clip_emb vector(768)` + HNSW cosine, `created_at` |
| `anomaly_detections` | `det_id uuid PK`, `session_id FK`, `exemplar_id FK`, `bbox_jsonb`, `score real`, `overlay_uri text`, `visual_emb vector(768)`, `created_at` |
| `rag_chunks` | `chunk_id uuid PK`, `doc_title text`, `page_no int`, `content_text text`, `text_emb vector(1536)` + HNSW cosine；`UNIQUE(doc_title,page_no,md5(content_text))` |
| `skill_registry` | `skill_id uuid PK`, `name text`, `version text`, `mcp_uri text`, `description text`, `requires text[]`, `risk_level text CHECK`, `exemplar_id FK NULL`, `body_md text`, `cp_score real`, `desc_emb vector(1536)` + HNSW cosine, `created_at`；`UNIQUE(name,version)` |
| `action_audit_logs` | `audit_id uuid PK`, `session_id FK NULL`, `skill_id FK NULL`, `router_backend text`, `risk_level text CHECK`, `approved boolean NULL`, `tool_trace_jsonb jsonb`, `created_at` |

`skill_registry` 只存**已發佈**的版本；同名 Skill 以最高 semver 為現行版。`threshold`／`sensor_conditions`／`rag_query`
不另開欄位，從 `body_md` 的 frontmatter 解析（`skills.parse_skill_md`）。

### 5.5 模組介面

**`config.Settings`**（pydantic-settings，前綴 `EVOSKILL_`，讀 `.env`）：`database_url`、`storage_dir`、
`mcp_url`（預設 `http://127.0.0.1:8790/mcp`）、`embedder`（`hash`|`openai`）、`embedding_api_key`、`embedding_url`、
`embedding_model`、`reasoner`（`rule`|`llm`）、`models_config`（路徑）、`vision_backend`（`template`）。
`get_settings()` 為唯一取得點。
日誌：`config.setup_logging(settings, component)` 是全專案唯一的日誌設定點（`component` 為 `seed`｜`mcp`｜`api`｜`demo`），
所有 CLI 子命令啟動時呼叫一次。輸出同時寫到 stderr 與 `Settings.log_file`（env `EVOSKILL_LOG_FILE`，預設 `app.log`，
相對於工作目錄；設為空字串則只寫 stderr）。格式：`時間 等級 [component pid] logger: 訊息`；等級由 `Settings.log_level`（預設 `INFO`）決定。
`mcp` 與 `api` 兩個行程以附加模式寫同一個檔案，不做輪替（多行程輪替不安全）。uvicorn 的啟動與存取日誌也導入同一組 handler
（`uvicorn.run(..., log_config=None)`）。日誌不得包含 API 金鑰或 `rule_md` 全文。
`storage_uri(rel)->str`、`storage_path(uri)->Path`（拒絕跳出 `storage_dir`）、`write_atomic(path, data: bytes)->None`（全專案唯一的原子寫檔）。

**`errors`**：`EvoSkillError` ← `ValidationError`（輸入／SKILL.md 不合法）、`NotFoundError`、`SafetyError`（被閘門擋下）、
`BackendError`（DB／MCP／LLM／視覺後端失敗）。模組只丟這些；`api.py` 統一對應 422／404／403／502，
`mcp_server.py` 統一轉成 tool error。日誌一律 `logging.getLogger(__name__)`，不用 `print`（`cli.py` 的使用者輸出除外）。

**`embedding`**（Strategy + Factory）
```python
TEXT_DIM = 1536; IMAGE_DIM = 768
class Embedder(Protocol):
    def embed_text(self, text: str, role: Literal["query", "document"] = "query") -> list[float]: ...
        # 長度 TEXT_DIM，L2 正規化。role：檢索用的查詢字串為 "query"；被檢索的內容（RAG 切片、Skill 描述）為 "document"
    def embed_image(self, path: Path) -> list[float]: ...   # 長度 IMAGE_DIM，L2 正規化
class HashEmbedder      # 文字：token/字元 n-gram 特徵雜湊（忽略 role）；影像：16x16 RGB 縮圖展平。決定性、無網路
class OpenAIEmbedder    # 文字走 OpenAI 相容 /embeddings：一律送 `dimensions=TEXT_DIM`；
                        # 若設定了 Settings.embedding_query_type／embedding_document_type（預設皆 None），依 role 送 `input_type`
                        # （例：NVIDIA 非對稱模型設為 query／passage）。影像沿用 HashEmbedder 的做法
def get_embedder(settings) -> Embedder
```

**`repository.Repository`**（唯一含 SQL 的模組；建構子收 `database_url`；方法收／回領域型別）
```
create_session / get_session / list_sessions / find_session_by_image_uri / set_session_status
add_readings(list[SensorReading]) / list_readings(session_id)
reference_ranges(process_type) -> dict[Metric, tuple[low, high]]     # status='good' 的 session，mean±3σ
create_exemplar(exemplar, clip_emb) / get_exemplar
add_detection(detection, visual_emb) / list_detections(session_id)
add_chunks(list[tuple[RagChunk, emb]]) / search_chunks(emb, top_k) -> list[RagHit]
publish_skill(skill, desc_emb) / get_skill(name) / list_skills() / search_skills(emb, top_k) -> list[tuple[Skill, similarity]]
add_audit_log(log) / list_audit_logs(session_id=None, limit=100)
```
`get_skill`／`list_skills`／`search_skills` 只回每個 name 的現行版。

**`skills`**（純函式，不碰 DB／網路）
```python
def skill_uri(name) -> str;  def parse_skill_uri(uri) -> str
def slugify(defect_name) -> str                          # 全專案唯一的 defect_name → skill name 轉換
def next_version(current: str | None) -> str             # None → "1.0.0"；否則 patch +1
def version_key(version) -> tuple[int, int, int]
def parse_skill_md(text) -> tuple[SkillSpec, str]        # (spec, 內文)；不合法丟 ValidationError
def render_skill_md(spec, body) -> str                   # 與 parse 互為往返
def toposort(names, lookup: Callable[[str], SkillSpec|None]) -> list[SkillSpec]   # 展開 requires；循環或缺項丟 ValidationError
def estimate_tokens(text) -> int                         # ceil(len/4)
def compact(body) -> str                                 # CP 精簡：去多餘空行、行尾空白、重複行
def cp_score(spec, text) -> float                        # round(1000 * evidence / tokens, 2)
     # evidence = (exemplar_id 有=1) + len(sensor_conditions) + (rag_query 有=1) + 0.5*len(requires)
def audit(text) -> list[AuditFinding]                    # 規則表（Registry）：prompt injection、危險 shell、外部 URL、
                                                         # base64 長字串、遞迴呼叫 distill 工具、隱形 Unicode
def review(text) -> SkillAuditReport                     # parse → compact → cp_score → audit；有 finding 即 L3，否則 L2
def draft_skill(defect_name, description, exemplar_id, summary: SensorSummary, requires,
                process_type=None, version="1.0.0") -> SkillSpec
     # 由 anomalous 的 MetricSummary 產生 SensorCondition：值取「正常界線與觀測平均的中點」，
     # mean>normal_high → GT，mean<normal_low → LT；threshold 預設 0.6；rag_query = description
```

**`safety`**
```python
TOOL_RISK: dict[str, RiskLevel] = {"oneshot_visual_locate": L0, "query_sensor_and_rag": L0,
                                   "distill_and_publish_skill": L2}
def risk_of(tool) -> RiskLevel        # 未登錄的 tool 一律 L3
def requires_approval(level) -> bool  # L2 以上
def max_risk(a, b) -> RiskLevel       # 全專案唯一的等級比較
```
規則：L0/L1 自動執行；L2 必須人工核准；L3 一律拒絕，不詢問。

**`sensors`**（純函式）
```python
def summarize(session_id, readings: list[SensorReading], ranges: dict[Metric, tuple[float,float]]) -> SensorSummary
     # 每個「至少有一筆非 None 讀值」的 Metric 一筆 MetricSummary；有參考區間時 anomalous = mean 落在區間外，
     # 沒有參考區間時 normal_low/high 為 None 且 anomalous=False
def holds(condition: SensorCondition, summary: SensorSummary) -> bool   # 以該 metric 的 mean 比較；summary 無該 metric 時為 False
```

**`vision`**（Strategy + Registry）
```python
class VisionBackend(Protocol):
    def locate(self, query: Path, exemplar: Path, threshold: float,
               references: Sequence[Path] = ()) -> tuple[BBox|None, float]: ...
        # 回傳 (定位框或 None, 分數∈[0,1])；分數 ≥ threshold 才回傳框
BACKENDS: dict[str, Callable[[], VisionBackend]]
    # "template" -> TemplateMatchBackend（OpenCV 多尺度 TM_CCOEFF_NORMED；以瑕疵範本比對，忽略 references）
    # "patchcore" -> PatchCoreBackend（few-shot 異常偵測；以良品 references 建記憶庫，忽略 exemplar）
def get_backend(name) -> VisionBackend            # 同名只建一次（模型載入昂貴）
def draw_overlay(query: Path, bbox: BBox, score: float, out: Path) -> None
def crop(image: Path, bbox: BBox, out: Path) -> None
```
`PatchCoreBackend`（M7b）：
- 特徵：torchvision `wide_resnet50_2`（ImageNet 權重）layer2+layer3 的 patch 特徵，輸入縮到 224（不裁切，保留長寬比的直接縮放），CPU 推論。
  特徵抽取器以建構子參數注入（`extractor: Callable[[Path], np.ndarray]`，回傳 `(n_patches, dim)` 與網格大小），測試用假的抽取器，不需要 torch 權重。
- 記憶庫：references 的全部 patch 特徵；以 references 的路徑與 mtime 為鍵快取。
- 原始異常分數：query 各 patch 到記憶庫的最近鄰距離，取最大的 1% patch 的平均。
- 正規化（不看測試資料）：對 references 做 leave-one-out 得到良品的原始分數平均 μ 與標準差 σ（σ 下限 1e-6）；
  `score = clip(((raw − μ)/σ) / 6, 0, 1)`，也就是 3σ → 0.5、6σ 以上 → 1.0。references 少於 2 張時丟 `ValidationError`。
- 定位框：異常圖（patch 距離）中 ≥ 最大值 50% 的 patch 的外接框，換算回原圖像素。
- torch／torchvision 是選用相依（`pyproject.toml` 的 optional extra `patchcore`）；未安裝時 `get_backend("patchcore")` 丟 `BackendError` 並說明安裝指令。

後端選擇：`Settings.vision_backend`（預設 `template`）是預設後端；`Settings.vision_backend_by_process: dict[str, str]`
（env `EVOSKILL_VISION_BACKEND_BY_PROCESS`，JSON，例如 `{"assembly":"patchcore"}`）可依製程覆寫。
MCP server 的 `oneshot_visual_locate` 由 query_uri 找到 session → 取該製程的後端 → 以同製程 `status=good` 的 session 影像為 references
（依 `created_at`、`session_id` 排序，最多 16 張）；query 不屬於任何 session 時用預設後端且 references 為空。
判定邏輯、tool 簽章與回傳型別不變。

**`llm`**
```python
class CliLlmRouter(llmRouter):    # 覆寫 _callLLM：protocol == "cli" 時用 asyncio.create_subprocess_exec
                                  # 執行 api["command"]（list[str]，如 ["claude","-p"]），prompt 走 stdin，回傳 stdout
# config/models.example.json 的預設項目是 agy CLI：{"provider":"agy","protocol":"cli","modelName":"gemini-4-neon-high",
#   "command":["agy","--model","{modelName}","-p","{prompt}"], ...}（command 含 "{prompt}" 時 prompt 走 argv，否則走 stdin）；另附 claude -p、codex exec 與一筆 API key 範例。
#   command 內的 "{modelName}" 由 modelName 代入，所以換模型只要改 modelName。
class Reasoner(Protocol):
    backend: str                  # 寫入 audit_logs.router_backend："rule" | "cli" | "api"
    async def describe_defect(self, defect_name, description, summary: SensorSummary) -> str   # SKILL.md 內文
    async def compose_answer(self, answer: InspectionAnswer) -> str                            # 回填 text
    async def aclose(self) -> None                                                             # 釋放連線；rule 為 no-op
class RuleReasoner   # 決定性模板
class LlmReasoner    # 用 CliLlmRouter；失敗時丟 BackendError（不默默退回 rule）
def get_reasoner(settings) -> Reasoner
```

**`mcp_server`**（FastMCP，streamable-http；工具簽章固定，回傳值為對應領域型別的 JSON）
```
oneshot_visual_locate(query_uri: str, exemplar_id: str, threshold: float = 0.6) -> LocateResult
    # 有命中且 query_uri 對得到 session 時寫入 anomaly_detections 與疊圖
query_sensor_and_rag(session_id: str, query_text: str, top_k: int = 3) -> SensorRagResult
distill_and_publish_skill(defect_name: str, exemplar_id: str, rule_md: str, requires: list[str] = [],
                          session_id: str | None = None) -> PublishResult      # session_id 只用於稽核歸屬（Harness 一律帶入）
    # skills.review(rule_md)：L3 → 直接回 published=false（不詢問）
    # L2 → ctx.elicit(審核報告) ；client 接受才 publish_skill 並寫 storage/skills/{name}/SKILL.md
    # client 不支援 elicitation、拒絕或取消 → published=false
    # 前置檢查（不合即 tool error / ValidationError）：rule_md 的 spec.name 必須等於 defect_name 的 slug、
    #   spec.exemplar_id == exemplar_id、spec.requires == requires 且皆為已發佈 Skill、exemplar 存在、
    #   版本必須高於同名現行版。發佈的 body_md 是 CP 精簡後的全文（render_skill_md(spec, compact(body))）
resource  skill://machining/{name}/SKILL.md -> body_md（現行版）
```
Server 經 `Repository`／`get_backend`／`get_embedder` 取用資料與後端，不直接寫 SQL。

**稽核由 server 負責（唯一寫入點）**：三個 tool 共用的邊界裝飾器在每次呼叫結束時（成功、tool error、取消皆然）寫一筆
`AuditLog`：`tool_trace={"tool","arguments","result"|"error"}`；`session_id` 由引數解析（`session_id` 或 `query_uri` 對應的 session）；
`router_backend` 取自 MCP client 的 `clientInfo.name`（Harness 設為 `evoskill-harness:<reasoner.backend>`）；
`risk_level` 預設為 `safety.risk_of(tool)`，發佈類呼叫取「tool 等級、稽核報告等級、Skill 自我宣告的 `spec.risk_level`」三者最大值；
`approved`：L0/L1 為 NULL，發佈類為 True／False（L3 拒絕、被拒、逾時、取消一律 False）。

發佈的其他規則：有效等級為 L3（含 Skill 自我宣告 L3）一律拒絕不詢問；安全掃描同時對「原文」與「CP 精簡後實際要發佈的全文」執行，
任一有 finding 即 L3；所有發佈以單一全域鎖序列化，核准後、寫入前在鎖內**重跑全部前置檢查**（版本、requires 皆已發佈、依賴圖無循環、製程相容）；
製程相容：每個 requires 的 `process_type` 必須是 None 或與新 Skill 相同；同名 Skill 的新版本不得改變 `process_type`；`storage/skills/{name}/SKILL.md` 是資料庫的鏡像，寫檔失敗只記錄錯誤、不影響發佈結果
（`skill://` 資源一律讀資料庫）。

**`harness.Harness`**（所有 tool 呼叫都經過 `_call_tool`，該處查 `risk_of`（L3 直接丟 `SafetyError`）、發 `TOOL_CALL`／`TOOL_RESULT` 事件；
tool 呼叫的稽核由 server 寫，Harness 只寫非 tool 的人工動作 `register_exemplar`；執行節點前若 `spec.risk_level` 需要核准（L2 以上）則丟 `SafetyError` 不執行）
```python
Emit = Callable[[RunEvent], Awaitable[None]]
Approve = Callable[[SkillAuditReport, str], Awaitable[bool]]   # (報告, rule_md) -> 是否核准；對應 template 的 onApprove
Connect = Callable[[ElicitationFn], AbstractAsyncContextManager[ClientSession]]   # 預設：streamable-http 連 settings.mcp_url
class Harness:
    def __init__(self, settings, repo, reasoner, embedder, connect: Connect | None = None): ...
    async def inspect(self, session_id, question, emit: Emit) -> InspectionAnswer
    async def distill(self, session_id, defect_name, description, bbox: BBox, requires, emit: Emit, approve: Approve) -> PublishResult
```
`inspect` 流程：
1. 選 Skill：`repo.search_skills(embed(question), top_k=50)` → 只留 `spec.process_type in (session.process_type, None)`
   → 依相似度取前 3 → `toposort` 展開 requires → `SKILLS_SELECTED`（payload：`nodes`=[{name, version, risk_level, has_exemplar}]、`edges`=[[依賴, 被依賴者]]）。
2. 逐節點（`NODE_STARTED`／`NODE_FINISHED`，後者帶該節點的 verdict）：有 `exemplar_id` 就 `oneshot_visual_locate`；
   有 `rag_query` 或 `sensor_conditions` 就 `query_sensor_and_rag`（query_text = rag_query 或 question）。
3. 節點判定：無 exemplar → 不產生判定；視覺命中且 `sensors.holds` 全成立（空集合視為成立）→ `DEFECT_CONFIRMED`；
   視覺命中或（有條件且全成立）其一 → `SUSPECTED`；否則 `NOT_DETECTED`。
4. 整體判定：沒有任何帶 exemplar 的節點 → `INCONCLUSIVE`；否則取最嚴重者（CONFIRMED > SUSPECTED > NOT_DETECTED），
   `detection` 取該節點的結果；`citations` 合併去重 → `reasoner.compose_answer` → `ANSWER` → `RUN_FINISHED`。

`distill` 流程：`vision.crop` 建 Exemplar（稽核紀錄 `tool="register_exemplar"`、L2、`approved=true`，人工發起）
→ `query_sensor_and_rag` 取摘要 → `skills.draft_skill(..., process_type=session.process_type, version=next_version(現行版))`
+ `reasoner.describe_defect` → `render_skill_md` → `distill_and_publish_skill`；
elicitation callback 發 `APPROVAL_REQUIRED`（payload：`approval_id`、`report`、`rule_md`）並等待 `approve` → `APPROVAL_RESOLVED`
→ 成功則 `SKILL_PUBLISHED` 並把該 session 標為 `defect`。

任何例外（含 `asyncio.CancelledError`）：發 `ERROR` 事件（payload：`{error_type, message}`）後原樣丟出。每個 MCP 連線只服務一次 run。

**`api`**（FastAPI；回應本體即領域型別）
```
GET  /api/sessions                      -> list[InspectionSession]
POST /api/sessions   (multipart: image, asset_code, process_type, telemetry_csv?) -> InspectionSession
GET  /api/sessions/{id}/detections      -> list[Detection]
POST /api/runs       {session_id, question}                         -> {run_id}
POST /api/distillations {session_id, defect_name, description, bbox, requires} -> {run_id}
GET  /api/runs/{run_id}/events          -> SSE，每筆 data 為一個 RunEvent JSON；run_finished/error 後關閉
POST /api/approvals/{approval_id}  {approved: bool}                 -> 204
GET  /api/skills                        -> list[Skill]
GET  /api/audit-logs?session_id=        -> list[AuditLog]
GET  /storage/{path}                    -> 檔案；GET / -> frontend/index.html
```
Run 狀態（事件佇列、待核准的 future）存在行程記憶體；`APPROVAL_REQUIRED` 的 payload 帶 `approval_id`、`report`、`rule_md`。

**`cli`**：`evoskill seed [--docs-dir]`、`evoskill mcp`、`evoskill api`、`evoskill demo`（需 mcp server 已啟動；
依 `slice_manifest.json` 對每個 process_type 的保留測試集跑 inspect → 用 teaching session 蒸餾（自動核准）→ 再跑 inspect，印出前後對照表、準確率與視覺命中率；蒸餾後準確率未高於蒸餾前時以非零碼結束）。

### 5.6 迷你切片（`seed.py`）— 只用公開資料集

資料來源以 Adapter 樣式接入，全部產出同一個領域型別（加進 `domain.py`）：

```python
class SliceRole(StrEnum): REFERENCE="reference"; TEACHING="teaching"; HOLDOUT="holdout"
class SliceRecord:  asset_code:str; process_type:str; image_path:Path; flow_rate_pct:float|None
                    truth:SessionStatus      # GOOD | DEFECT，來自資料集標註
                    defect_name:str|None; role:SliceRole
                    teaching_bbox:BBox|None   # 只有 teaching 有：LOCO 取自官方 ground_truth 遮罩的外接框；
                                              # TL-Caxton 影像已以噴嘴為中心，取噴嘴下方的固定中央區域
class DatasetSource(Protocol):
    name: str; license: str; url: str
    def fetch(self, cache_dir: Path) -> None: ...            # 下載到 storage/datasets/<name>/，已存在則略過
    def records(self, cache_dir: Path) -> list[SliceRecord]: ...   # 清洗＋固定種子分層抽樣
SOURCES: dict[str, DatasetSource]      # "tl-caxton", "mvtec-loco"
```

| 來源 | 取得方式 | 清洗規則 | 切片 |
|---|---|---|---|
| **TL-Caxton**（`cemag/tl-caxton`，MIT，arXiv:2506.08462，CAXTON 衍生）`process_type="am"` | Hugging Face `data/train`、`validation` parquet（約 37 MB） | 去掉無法解碼、尺寸非 350×350、sha256 重複、平均亮度過暗的列；依資料集卡片分級：`90≤flow≤110` 良品、`flow>110` 為 `over-extrusion`；`flow<90`（under）本版不取 | 8 良品 reference、1 瑕疵 teaching、holdout 6 瑕疵＋6 良品 |
| **MVTec LOCO AD**（HF 鏡像 `Rafa612/mvtec_loco`，CC BY-NC-SA 4.0）`process_type="assembly"` | 逐檔下載 `splicing_connectors` 的 `train/good`、`test/good` 與 `test/logical_anomalies`（只下載抽樣需要的檔案與其 ground-truth 遮罩），連同 `license.txt` | 去掉無法解碼與重複；長邊縮到 512 | 16 良品 reference（取自 `train/good`）、1 瑕疵 teaching、holdout 10 瑕疵＋10 良品（取自 `test/`）；無感測資料 |

- 入庫：每筆 `SliceRecord` → 一個 `InspectionSession`（影像複製到 `storage/images/`）；reference 設 `status=good`，
  teaching 與 holdout 設 `pending`。有 `flow_rate_pct` 者寫一筆 `SensorReading`（其餘感測欄為 NULL——資料集沒有的值不補）。
- 真值不寫進 DB：seed 把 `{asset_code: {truth, role, defect_name, source, teaching_bbox}}` 寫到 `storage/slice_manifest.json`，只有 `evoskill demo` 與測試讀它。
- 一個基礎 Skill `general-inspection`（無 exemplar、`rag_query` 為通用檢驗問題、L0）預先發佈。
- 文件：`storage/docs/` 下的 `.pdf`／`.txt` 逐頁切為約 800 字元的 chunk；目錄為空時下載公有領域的 NIST.AMS.300-1 與 200-2。
- `seed` 可重複執行（先清空 7 表與 `storage/` 下的產生物，保留 `storage/datasets/` 與 `storage/docs/` 快取）。
- 測試不連網：`tests/fixtures/tl_caxton_sample.parquet` 是從 TL-Caxton **原檔抽出**的約 24 列（MIT，可隨 repo 散布，附來源說明）；
  LOCO 的 adapter 以相同影像排成其目錄結構來測。不得提交 LOCO 影像，也不得用程式畫出的影像當資料。
- 無感測條件的 Skill（LOCO）判定規則不變：條件集合為空視為成立，所以視覺命中即 `DEFECT_CONFIRMED`。

### 5.7 以圖論精簡知識圖譜（2026-11-28，使用者指示）

方法：在 graphify 圖（1,454 節點／5,702 邊）上做三種分析，找出「多個唯一體其實是同一個抽象」的地方，合併成可重用的函式或樣板類別，讓圖收斂。

1. **結構等價**：兩個函式的呼叫目標集合 Jaccard ≥ 0.5 → 同一程序的複本。
2. **介面同構**：兩個類別的方法名稱集合重疊 ≥ 2 → 應共用基底類別或 Protocol。
3. **AST 正規化雜湊**：去掉識別字與常數後語法樹相同 → 直接是複製貼上。

找到的群組與對應的抽象（每組合併成一個）：

| 群組 | 現況 | 合併後 |
|---|---|---|
| Skill 建構 | `seed.build_base_skill`、`evaluation._build_process_reference_skill`、`skills` 發佈路徑各自 render＋cp_score＋uuid＋uri（Jaccard 1.0） | `skills.make_skill(spec, body, *, created_at=None) -> Skill` 工廠，三處共用 |
| Repository 單筆查詢 | `get_session`／`get_exemplar`／`get_skill` 等 AST 完全相同 | 私有樣板方法 `Repository._fetch_one(sql, params, mapper, not_found)`；所有「查一筆、沒有就 NotFoundError」都走它 |
| 無效元件 | OS2D 後端（AUROC 0.43–0.63，判斷不出瑕疵；使用者指示：沒用的就不要）| 整個移除：`vision.py` 內 OS2D、`os2d` extra、`experiments/os2d_eval.py` 與結果、`tests/test_vision_os2d.py`、README 章節；量測結論只在 README 留一行 |
| CLI 啟動序列 | `_cmd_demo`／`_cmd_ablation`／`_cmd_api`／`_cmd_redteam` 重複「設定→日誌→repo→embedder→reasoner」 | `cli._Runtime` 資料類別＋`_runtime(command, *, with_reasoner)` 工廠；仍延遲匯入，`mcp`／`seed` 不載入 llm |
| 測試假物件 | `test_embedding._InMemoryRepo` 與 `test_evaluation._InMemoryEvalRepo` 兩份完整假 Repository | `tests/fakes.py` 單一 `InMemoryRepository`（＋`RecordingEmbedder`） |
| 測試輔助 | `_connect` 6 份、`_make_settings` 3 份、`_extract_fixture_images` 4 份、`should_not_be_called` 7 份、核准／拒絕回呼 15 份 | `tests/helpers.py`（或 conftest fixture）各一份 |
| 實驗腳本 | `main`／`build_parser`／`_sha256_file`／`_bbox_iou`／AUROC 在 3 支腳本各一份；`evaluate_slice` 5 份 | `experiments/_common.py`＋`VisionMethod` 樣板方法（WO-020 結束後再做） |

驗收量尺：重跑 AST 雜湊後上述群組不再出現；graphify 節點數與 LOC 下降；行為不變（全部既有測試不改斷言即通過）。

移除 OS2D 後，正式程式只剩一個延遲載入模型（PatchCore 特徵抽取），不再設 `_LazyModel` 基底（只有一個子類別的基底是多餘的抽象）。

## 6. 分層架構（2026-11-28 使用者指示：高度可維護、物件與樣式導向）

取代 §5.2 的扁平 `evoskill/` 目錄。依賴方向只能由上往下：`main → api → services → db`；組裝層 `container.py` 與 `main.py` 同層，延遲匯入 services 與 db，只被 `main.py`（與測試）匯入；`core` 與 `schemas` 可被任何層使用，但自身不依賴其他層。

```
src/
  main.py                 # 唯一進入點：Command 樣式的子命令登錄表（seed, mcp, api, demo, ablation, redteam, bench-vision, bench-vlm）
  container.py            # 組裝層（與 main.py 同層）：Container 依 Settings 延遲建立 repos、embedder、reasoner、vision registry（取代 cli 的 _Runtime）
  core/
    config.py             # Settings（pydantic-settings，EVOSKILL_ 前綴）
    errors.py             # EvoSkillError 階層
    logging.py            # setup_logging；預設檔案 logs/app.log
    version.py            # __version__（各層共用）
  schemas/                # 不落地的值物件與 API DTO（pydantic frozen）
    common.py             # BBox、enum（Verdict、RiskLevel、Metric、Comparator、SliceRole…）
    inspection.py         # LocateResult、SensorSummary、RunEvent、ApprovalRequest
    skill.py              # SkillSpec、SensorCondition、SkillAuditReport、AuditFinding、TicketResult
    # 規則：schemas 不依賴 db。內含實體的型別放在該實體的 db/models 模組（RagHit、SensorRagResult、InspectionAnswer → models/rag.py；PublishResult → models/skill.py）；所有 enum（含 SessionStatus）在 schemas/common.py
    api.py                # RunRequest、DistillRequest、TicketRequest、ApprovalDecisionBody
  db/
    models/               # 對應 7 張表的實體（pydantic frozen），每個聚合一檔
      session.py  sensor.py  exemplar.py  detection.py  rag.py  skill.py  audit.py
    repos.py              # BaseRepository（連線、_fetch_one/_fetch_all 樣板）＋ 每個聚合一個 Repository 類別 ＋ Repositories 門面；SQL 只在此檔
    schema.sql
  services/
    inspection/harness.py     # Harness（唯一 MCP client）、decide_verdict
    inspection/runs.py        # RunManager（SSE 事件與核准佇列）
    skills/                   # parser.py（parse/render）、graph.py（toposort）、compaction.py、audit.py（AUDIT_RULES 登錄表）、factory.py（make_skill）
    safety.py                 # TOOL_RISK、risk_of、requires_approval
    sensors.py
    vision/                   # base.py（VisionBackend Protocol）、template.py、patchcore.py、registry.py（名稱→工廠）
    embedding/                # base.py（Embedder Protocol）、hash.py、openai.py、factory.py
    llm/                      # router.py（CliLlmRouter）、reasoner.py（Reasoner Protocol、RuleReasoner、LlmReasoner、factory）
    seeding/                  # sources.py（DatasetSource Protocol＋各資料集）、seeder.py
    evaluation/               # ablation.py、redteam.py、redteam_corpus.json、benchmarks/（原 experiments/：vision.py、vlm.py，共用 base.py 樣板）
  api/
    app.py                # create_app 工廠、例外對應、靜態前端
    deps.py               # 由 Container 提供依賴（FastAPI Depends）
    routes/               # sessions.py、runs.py、distillations.py、tickets.py、approvals.py、skills.py、audit.py、storage.py（APIRouter，各一檔）
    mcp/server.py         # FastMCP：4 個工具＋skill:// 資源；稽核裝飾器
frontend/
  index.html  css/app.css  js/（api.js、state.js、views/*.js；原生 ES modules，不需建置）
tests/                    # 鏡像 src/ 的分層：tests/core、tests/db、tests/services/...、tests/api；共用假物件在 tests/fakes.py
logs/app.log              # .gitignore，保留 logs/.gitkeep
config/models.*.json      # 不動
```

設計樣式（每類問題一種做法）：
- **Repository＋門面**：每個聚合一個 Repository，`Repositories` 門面組合它們；服務層只依賴 Repository 介面。
- **Strategy＋Registry**：視覺後端、embedder、reasoner、資料來源、稽核規則、子命令都以「名稱→工廠」登錄表選擇，新增實作不改條件分支。
- **Factory／依賴注入**：`Container` 是唯一組裝點；`create_app(container)`、`build_server(container)`、Command 都從它取依賴。
- **Template Method**：`BaseRepository._fetch_one/_fetch_all`；benchmarks 的 `Benchmark.run()` 固定「載入→評分→彙整→寫檔」步驟，子類只實作評分。
- **Command**：`main.py` 每個子命令一個類別（`name`、`configure(parser)`、`run(args, container)`）。
- 套件即 `src`（`from src.services.vision import …`），console script `evoskill = "src.main:main"`；`evoskill/` 與 `experiments/` 目錄搬完後刪除。

遷移分兩階段，每階段結束全部測試必須通過：
1. **WO-026 搬遷**：檔案依上表搬移與拆分、匯入路徑全面改寫、`main.py` Command 化、`Container`、logs/app.log、experiments 併入 benchmarks；行為不變。
2. **WO-025 前端拆分**（範圍只在 frontend/，與搬遷並行）：`frontend/index.html` 拆成 css/js 模組，API 改以靜態目錄提供。

### 6.1 VLM 複判（2026-11-28，使用者回報：自己蒸餾的技能對同一張圖仍判「未檢出」）

根因：組裝製程用 PatchCore（`src/services/vision/patchcore.py` 的 `locate` 直接 `del exemplar`），只比較「與 16 張良品差多少」。工程師框的範本與寫的描述對判定沒有任何作用；`assembly-teach-01` 是邏輯異常（一邊 2 個接頭、一邊 5 個），每個接頭單看都正常，分數 0.34 < 門檻 0.6。

設計：
- `Reasoner` Protocol 新增 `visual_check(request: VisualCheckRequest) -> VisualCheckResult | None`。`RuleReasoner` 回傳 None（不表示意見，行為不變）；`LlmReasoner` 把「待測圖、範本裁切、一張同製程良品參考、技能描述（作為檢核清單）」交給多模態模型（agy CLI，模型讀本機圖檔路徑），要求只回 JSON `{defect, confidence, reason}`；解析失敗重問一次，仍失敗或逾時回傳 None 並記 WARNING，不讓檢驗失敗。
- VLM 回應是不可信輸入：只取解析後的三個欄位，其餘只記錄。JSON 解析只有一份實作，放在 services/llm，benchmark 改為匯入它。
- 呼叫時機由設定 `EVOSKILL_VLM_RECHECK`（`off`｜`on_miss`｜`always`，預設 `on_miss`）決定：視覺技能節點的 PatchCore／模板定位未命中時才複判。
- 判定：視覺命中 =定位命中 或（VLM 判瑕疵且信心 ≥ `EVOSKILL_VLM_MIN_CONFIDENCE`，預設 0.6）。節點證據同時記錄兩者，回答寫明是誰觸發，例如「PatchCore 分數 0.34 低於門檻 0.6，未命中；VLM 複判為瑕疵（信心 0.92）：一邊 2 個接頭、一邊 5 個」。未命中時回答也寫出分數與門檻。
- 新型別 `VisualCheckRequest`、`VisualCheckResult` 放 `src/schemas/inspection.py`；複判呼叫只在 harness（services/inspection），MCP 伺服器行程不載入 llm。
- 前端：證據畫布的定位卡顯示 VLM 複判結果（判定、信心、理由）；不改其他畫面。

### 6.2 全樣本瀏覽、批次測試、Prompt 最佳化訓練（2026-11-28 使用者指示）

目標：在前端看到本機資料集的全部樣本（目前 651 張：splicing_connectors 372、pushpins 279），對任意子集跑批次測試，並用批次測試的成績當獎勵，自動改進技能的檢核清單（VLM 提示詞）。

名詞與誠實說明：這裡的「RL Prompt Training」是以批次成績為獎勵的提示詞搜尋（OPRO／ProTeGi 一類：由 LLM 根據錯例提出改寫候選，評分後保留最佳），不更新任何模型權重，也不是梯度式強化學習。

資料切分（避免拿測試答案調提示詞）：
- LOCO 的 train 只有良品，無法拿來學瑕疵；因此把 test 依固定種子分成 dev（用來訓練提示詞）與 holdout（只用來報最終成績），比例 50／50，依類別與標籤分層抽樣。切分結果寫入檔案並可重現。
- seed 已抽進資料庫的 58 張（inspection_sessions）一律排除在 dev 之外，避免與既有閉環量測重疊。
- 訓練過程只能讀 dev；holdout 只在訓練結束後評一次，結果與 dev 成績並列。

模組（依 §6 分層）：
- `src/services/datasets/`：`DatasetCatalog`（掃描 storage/datasets 下的資料集，回傳 `SampleRecord`：category、split、label、anomaly_kind、相對路徑、sha256；含 dev／holdout 切分）。Strategy＋Registry：每個資料集一個 `DatasetAdapter`（先做 MVTec LOCO；TL-Caxton 依既定決策不納入）。
- `src/services/evaluation/batch.py`：`BatchRunner`，對一組 `SampleRecord` 以指定「評估策略」（PatchCore、VLM＋檢核清單、PatchCore＋VLM 複判，沿用 WO-027 的 `Reasoner.visual_check`）逐張評分，產出 `BatchReport`（每筆結果、混淆矩陣、準確率、平衡準確率、各異常類型召回、平均耗時、無法解析數）。沿用 benchmarks 的 Template Method；結果寫 `results/batches/<id>.json`。支援並行上限、呼叫預算上限、中途取消、進度事件。
- `src/services/evaluation/prompt_training.py`：`PromptTrainer`。狀態＝候選檢核清單；每回合：在 dev 小批次上評分 → 取錯例（含 VLM 理由）→ 由 LLM（tier 3）提出 k 個改寫 → 評分 → 保留最佳；終止條件：回合數、預算、連續無改善。輸出 `TrainingReport`（每回合每候選的獎勵、最佳候選、holdout 前後對照）。獎勵＝dev 上的平衡準確率。提示詞改寫視為不可信輸入：先過 Skill 稽核規則（L3 直接淘汰）。
- 套用：最佳檢核清單不會自動生效；以「發佈新版技能」走既有 L2 審核卡（顯示新舊差異與 dev／holdout 成績），人工核准後才成為新版本。
- API：`/api/datasets`、`/api/datasets/{name}/samples`（分頁、篩選 category／split／label）、`/api/datasets/{name}/samples/{id}/image`、`POST /api/datasets/{name}/samples/{id}/import`（建立待測 session）、`POST /api/batches`＋`GET /api/batches`＋`/api/batches/{id}/events`（SSE）、`POST /api/prompt-trainings`＋同樣的列表與事件。
- CLI（自動化）：`evoskill batch …`、`evoskill train-prompt …`，可在無人值守下執行並寫出報告；核准發佈仍須人工。
- 前端：新增「資料集」分頁（縮圖格狀、篩選、點選放大、匯入為待測）、「批次測試」分頁（選樣本範圍與策略、進度條、混淆矩陣、錯例清單）、「Prompt 訓練」分頁（獎勵曲線、候選清單與差異、holdout 成績、送審核）。

順序：WO-027（VLM 複判）完成後依序做 WO-028 資料集瀏覽 → WO-029 批次測試 → WO-030 Prompt 訓練；實作由 Claude 子代理、審查由 agy（額度不足時改 codex）。真實 VLM 量測需 agy 額度。

### 6.3 LLM 供應商／模型／effort 可在前端切換（2026-11-28 使用者指示：agy 額度用完時改用 Claude Code CLI）

- 單一來源：`config/providers.json`（納入版控），取代 `config/models.agy.json` 與 `config/models.example.json`。每個供應商：name、label、protocol（cli）、command 範本（佔位符 `{prompt}`、`{modelName}`、`{effort}`、`{storageDir}`，不得出現本機絕對路徑）、models（name、label、適用角色 complex／simple）、efforts（允許值）、default 選擇。先收 agy（gemini-4-neon-high、gemini-3.8-flash-high；effort low｜medium｜high｜xhigh｜max）與 claude（fable、opus、sonnet、haiku；同上 effort），claude 的 command 固定 `--tools Read --allowedTools Read --add-dir {storageDir} --safe-mode --strict-mcp-config --no-session-persistence --output-format text`。
- `LlmSelection`（provider、complex_model、simple_model、effort）：目前選擇，持久化於 `config/llm_selection.json`（.gitignore）；預設取 providers.json 的 default，環境變數 `EVOSKILL_LLM_PROVIDER` 等可覆寫啟動預設。
- `ProviderRegistry`（Registry＋Factory）：驗證選擇、依選擇產生 CliLlmRouter 所需的模型清單（complex→tier 3、simple→tier 1）、檢查 CLI 是否已安裝（`shutil.which`）。
- `SwitchableReasoner`（Proxy）：實作 `Reasoner` Protocol，內部持有目前的 LlmReasoner；`switch(selection)` 建新的、關掉舊的；進行中的 run 用開始時的實例，下一次 run 起生效。Container 的 reasoner 改為它。`EVOSKILL_REASONER=rule` 時不提供切換（API 回報 rule 模式）。
- API：`GET /api/llm`（供應商、模型、effort 選項、各 CLI 是否可用、目前選擇）、`PUT /api/llm`（只接受登錄表內的名稱，否則 422）。
- 批次／訓練子行程以環境變數接收目前選擇，與 API 使用同一供應商。
- 前端：頁首顯示目前「供應商 · 模型 · effort」，點開設定面板可切換；CLI 未安裝的供應商顯示不可用。

## 7. 以資料庫提升零樣本 VLM 判定準確度（2026-11-29）

**診斷（dev 155 張，error-detection 清單）**：VLM 的分數本身分得開（AUROC Claude 0.998、agy 0.973），低召回來自二分判定規則與參考圖：
- 判定只看 `defect` 布林值，模型偏保守；Claude 良品分數全部 ≤ 0.15，瑕疵多數 ≥ 0.2（dev 內最佳門檻平衡準確率 0.969，屬樣本內上限，不可當成果）。
- 參考圖固定取抽樣第一張 train/good；接頭有 2／3／5 孔等外觀變體，參考圖與待測圖變體不同時模型要自行推理差異。

**設計（資料庫技巧，不更新任何模型權重）**：
1. `image_embeddings`：資料集影像的 DINOv2-base CLS 向量（vector(768)、HNSW cosine），以 (dataset, sample_id, model_id) 唯一。用途：最近鄰參考圖檢索。
2. `vlm_observations`：VLM 判讀快取，鍵為 (待測、參考、範本影像 sha256、檢核清單 sha256、提示詞版本、供應商、實際模型名稱、effort)，存 defect、confidence、anomaly_score、reason。相同輸入不再呼叫模型；門檻變更可離線重算。
3. `score_calibrations`：門檻校正紀錄，範圍鍵為 (檢核清單 sha256、供應商、實際模型名稱、effort、參考策略)，方法 `good_max`：只用良品（one-class，不需任何瑕疵標註）算出的最高 anomaly_score 為門檻，判定為 `anomaly_score > threshold`。保留歷史，最新一筆生效。

**角色切分（train/good 60 張，固定種子 42）**：校正集 20 張、參考池 40 張，兩者不相交；PatchCore 參考與最近鄰參考都只取自參考池；dev／holdout 不變。

**策略（Strategy＋Registry）**：`ReferenceSelector`：`fixed`（現行）｜`nearest`（pgvector 在參考池取與待測圖最近的良品）。`DecisionRule`：`raw`（現行）｜`calibrated`（需有對應範圍的校正，否則 422）。VLM 呼叫一律經 `ObservationCache`（Proxy）。批次、線上複判與 Prompt 訓練共用同一套。

**預先登錄的評估（只在 holdout 跑一次）**：splicing_connectors holdout 157 張、Claude Code sonnet、effort high、error-detection 清單；四組 A 固定參考＋raw、B 最近鄰＋raw、C 固定參考＋calibrated、D 最近鄰＋calibrated。主要指標平衡準確率，同時報良品誤報率與兩類召回。校正只用校正集良品；dev 結果只用於設計，不用於選門檻。

## 8. 後續建議實驗（2026-11-29 預先註冊，holdout 各只跑一次）

共同設定：VLM 一律 Claude Code `sonnet`、effort high；判定以良品校正門檻（calibrated）為主，raw 為輔；95% 區間為依標籤分層 bootstrap 2000 次。

- **E1 同一批四組比較（建議 1）**：splicing_connectors holdout 157 張。PatchCore、純 VLM（generic 清單、無範本）、VLM＋原始清單（error-detection，已有快取）、VLM＋訓練後清單（20261128T113429 的最佳清單）；VLM 三組用 nearest 參考。報告平衡準確率、誤報率、兩類召回與兩兩配對差。
- **E2 強基準（建議 2）**：同一批 holdout 加 WinCLIP（零樣本）；PatchCore 與 WinCLIP 皆用 calibrated（校正集良品）與 AUROC。
- **E3 擴大類別（建議 3）**：breakfast_box、juice_bottle、pushpins、screw_bag 的 holdout，跑 PatchCore、WinCLIP、純 VLM（generic、nearest、calibrated）。這四類沒有工程師技能，量的是「零樣本＋資料庫」的下限。
- **E4 誤報上限獎勵（建議 5）**：splicing_connectors，error-detection 起始，dev 24 張、3 回合 × 3 候選、decision calibrated、nearest、max_false_alarm_rate 0.10；holdout 40 張只在訓練結束後評一次，與 20261128T113429（無上限、raw）對照。
- **不執行（建議 6）**：官方 CAXTON 需向劍橋申請、CNC Mill Tool Wear 需 Kaggle 帳號、MMAD 39,672 題超出本機預算；寫入結案報告的未完成項目。

## 9. E5：第二個 VLM 重複實驗（2026-11-30 預先註冊）

以 agy（gemini-4-neon，effort high，即實際模型 gemini-4-neon-high）重跑 E1／E3 的「通用清單＋nearest」：五類 holdout 各跑一次模型是非（raw）與良品校正門檻（calibrated，校正集 20 張，各自重新校正），與 Claude sonnet 的同設定配對比較。目的：確認「零樣本 VLM＋資料庫」的結論不依賴特定模型。若 agy 額度不足，以已完成類別為準並註明。
- 2026-11-30 01:30 偏離：agy 額度用盡（RESOURCE_EXHAUSTED，約 86 小時後重置），E5 改用 Claude Code `opus`（effort high）作為第二個模型，範圍縮為 splicing_connectors 與 pushpins，其餘設定不變。
- 2026-11-30 使用者指示以 codex 取代 agy：E5 改用 codex `gpt-6.1-sol`、effort high，回到原定五類範圍（通用清單＋nearest，各自重新校正，raw 與 calibrated）。
