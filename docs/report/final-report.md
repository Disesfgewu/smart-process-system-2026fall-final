# 零件檢驗助理：以免訓練開放集視覺管線與 MCP 工具治理實現工廠零件點交之人機協作系統

**期末專題報告書**

| 項目 | 內容 |
| --- | --- |
| 課程 | 智慧製程系統（2026 秋季）期末專題 |
| 學號／姓名 | P76154278　陳羿錦 |
| 對應文件 | 正式計畫書 `P76154278_陳羿錦_期末專題計畫書 (2).pdf`（表 7 六大量測目標） |
| 實作版本 | 分支 `redesign`；資料庫遷移版本 `0002_inspection_confirm` |
| 實測日期 | 2026-12-03（影像評測 `generated_at=2026-12-03T12:14:35Z`；助理評測 run 55–59，UTC+08:00 22:10–22:29） |
| 互動式附圖 | [`architecture.html`](architecture.html)、[`er-diagram.html`](er-diagram.html)、[`workflow.html`](workflow.html) |

---

## 摘要

工廠現場的零件點交長期仰賴人工目視，金屬或塑膠射出件多屬無紋理、外觀相近的工業零件，傳統以大量標註資料訓練的物件偵測模型在「類別經常新增、樣本極少」的情境下難以維護。本專題實作「零件檢驗助理」，以**純推論、免訓練**的開放集視覺管線（OWLv2 定位、MobileSAM 遮罩、DINOv2 特徵與 1-NN 逐樣本比對）結合 **Model Context Protocol（MCP）** 工具協定與多模型對話代理，讓現場人員以自然語言加照片完成零件辨識、工單比對、未見零件送審與人工確認。

系統於 T-LESS 資料集（24 個已知類別、576 張樣本、600 張單件測試圖、200 張場景圖）實測，計畫書表 7 六大目標全部達標：5 張樣本分類準確率 **95.63%**（高於 ResNet50 的 95.42%）、相似檢索 Top-1 **97.71%**、已知零件誤判為未見 **0.83%**、report 切分定位召回率 **63.10%**、每張影像平均 **1.285 秒**且三模型同時常駐僅 **727.88 MiB** 顯示記憶體、雲端助理 40 題工具選對 **95.0%**／任務完成 **90.0%**。面對密集遮擋場景工單比對正確率僅 40.67% 的限制，系統以「高召回定位＋現場人工確認與漏檢補登＋寫入強制核准＋跨工具停用阻斷」的人機協作設計補足，並於第陸章完整揭露評測集參與方法選型等方法學限制。

**關鍵詞**：免訓練視覺、開放集辨識、少樣本分類、DINOv2、OWLv2、Model Context Protocol、人機協作、工業零件點交

---

## 目錄

- 壹、專題背景、研究目的與整體系統設計
- 貳、資料庫設計：實體關聯模型與關聯式綱要
- 參、系統核心運作流程
- 肆、MCP 工具協定與安全治理設計
- 伍、系統實機展示
- 陸、實驗設計、最終實測結果與結論
- 柒、專題創新性、實務價值與評分項目對應分析
- 附錄：證據檔案索引與圖檔產生方式

---

## 壹、專題背景、研究目的與整體系統設計

### 一、工廠無紋理零件檢驗的痛點

1. **外觀相近、缺乏紋理**：工業零件多為單色金屬或塑膠件，彼此差異僅在孔位、凸緣或比例；T-LESS 資料集正是為此類「無紋理物件」設計的公開基準。
2. **類別持續新增、樣本稀少**：新料號上線時通常只拍得到少數幾張照片，若每次都需重新標註與訓練偵測模型，維運成本難以負擔。
3. **點交結果需要可追溯的人工責任**：工單是否短少、多出或混入未見零件，最終仍須由現場人員簽核；系統輸出若被直接當成點交結論，誤判將直接造成物料錯誤。
4. **對話式助理的安全風險**：若讓語言模型直接寫入類別資料或繞過停用功能，可能造成資料庫汙染；金鑰與內部工具名稱也不應暴露給使用者。

### 二、研究目的

1. 建立**免訓練（Training-free）**的少樣本與開放集零件辨識管線，新增類別只需加入樣本照片，不需反向傳播微調。
2. 以 **MCP 標準工具協定**將視覺能力封裝為 8 個工具，讓雲端或本機的多種對話模型可熱切換使用，並以守衛機制確保安全。
3. 設計**人工確認與人工核准**兩條回饋迴路：場景點交結果一律由現場人員確認或更正，新類別建立一律經人工核准。
4. 以計畫書表 7 六項量測目標進行可重現的實測，並如實揭露方法學限制。

### 三、設計哲學：純推論、免訓練

本系統所有視覺模型皆使用公開預訓練權重，執行期間**不進行任何訓練或微調**：

| 階段 | 模型／方法 | 主要參數（實際程式碼） |
| --- | --- | --- |
| 定位 | OWLv2（`google/owlv2-base-patch16-ensemble`），範例搜尋保留 OWL-ViT 路徑 | 提示詞 `an object`、`a part`、`a component`；門檻 `0.24`；停用低分包含抑制、啟用群組大框移除、濾除面積比 > 0.5 之框；長邊上限 2000 畫素 |
| 遮罩 | MobileSAM | 以定位框為提示；之後以 `tight_crop_foreground(thr=25, margin=0.05)` 前景緊密裁切 |
| 特徵 | DINOv2 ViT-S/14（384 維，預設）／ViT-B/14（768 維） | L2 正規化 |
| 分類 | 1-NN 逐樣本比對＋1-NN 留一法（LOO）自適應門檻 | 門檻＝類內留一最近鄰相似度第 5 百分位，上限 0.90；單樣本類別 0.75；寬限 0.05（落在寬限內判為「不確定」） |
| 未見候選 | 向量聚類 | 與待審候選相似度 ≥ 0.80 歸為同群；與既有類別相似度 ≥ 0.85 視為過於相似 |

### 四、三層分層架構與模組化設計

系統分為**前端操作介面層**（React 18／Vite／TypeScript，六個畫面）、**後端 API 與業務服務層**（FastAPI＋SQLAlchemy，服務層統一處理資料庫交易）、**對話代理與 MCP 工具協定層**，以及其下的**純推論視覺引擎層**與 **PostgreSQL 16＋pgvector 持久化層**，外接三家雲端服務（Anthropic、Google、NVIDIA）與本機 Ollama。

關鍵設計原則：

1. **嚴格隔離純視覺層**：`backend/app/vision/`（`locate.py`、`segment.py`、`embed.py`、`classify.py`、`cluster.py`、`foreground.py`、`registry.py`）只依賴設定、日誌與錯誤定義，**不匯入任何資料庫模型與 API 路由**；資料存取一律由 `services/vision_db.py` 與 `services/inspection.py` 串接。因此視覺管線可被評測程式獨立呼叫，E1–E8 評測與線上服務共用同一份程式碼。
2. **模組化系統提示動態組裝**：行為規則以外部檔案維護於 `prompts/01_role_and_rules.md`（角色與回答規則）、`02_handover_and_caveats.md`（點交與風險提醒）、`03_tool_policy.md`（工具執行與錯誤復原）。`agent/prompt.py` 的 `load_system_prompt()` 依檔名排序讀取，**缺檔或內容空白即拒絕執行**，避免以不完整規則運作；程式碼內只組裝結構化對話狀態（最近 6 則訊息、可用 `image_id`、最近 `inspection_id`、待審 `candidate_id`）。
3. **流程 Skills**：`backend/skills/scene-inspection.md` 與 `add-class.md` 各定義 5 步驟標準作業程序，以文字向量比對自動選用。
4. **程式碼紀律**：所有 Python 檔案維持在 300 行以內（由 `backend/scripts/verify_final_evidence.py` 唯讀檢核），共 302 項自動化測試。

### 五、系統架構圖

![系統整體架構圖](figures/architecture.png)

> **圖 1　系統整體架構圖。** 互動版請開啟 [`architecture.html`](architecture.html)，可切換深淺主題、縮放，點選任一元件即醒目標示其上下游資料流並顯示職責、核心模組與介面規格，亦可匯出 SVG。

```mermaid
flowchart TB
  subgraph FE["① 前端操作介面層（React 18／Vite／TypeScript）"]
    P1[問助理] --- P2[零件類別] --- P3[新類別核准] --- P4[檢驗紀錄] --- P5[助理能做的事] --- P6[模型設定]
  end
  subgraph BE["② 後端 API 與業務服務層（FastAPI）"]
    R[六組 API 路由＋main.py 中介層<br/>request_id、結構化日誌、健康檢查]
    S1[對話服務] & S2[檢驗與報表服務] & S3[候選與核准服務] & S4[工具稽核與管理] & S5[模型與金鑰服務<br/>Fernet 加密] & S6[助理評測服務]
  end
  subgraph AG["③ 對話代理與 MCP 工具協定層"]
    A1[代理執行器] --> A2[系統提示組裝<br/>prompts/*.md] 
    A1 --> A3[流程 Skills]
    A1 --> A4[MCP 橋接<br/>In-Process／stdio] --> A5[MCP 伺服器<br/>8 工具] --> A6[工具協調守衛] --> A7[人工核准閘門]
  end
  subgraph VI["④ 純推論視覺引擎層（app/vision，不存取資料庫）"]
    V1[OWLv2 定位] --> V2[MobileSAM 遮罩＋緊密裁切] --> V3[DINOv2 特徵] --> V4[1-NN＋LOO 門檻] --> V5[未見候選聚類]
  end
  subgraph DB["⑤ 持久化層"]
    D1[(PostgreSQL 16<br/>19 張業務表＋版本表)] --- D2[(pgvector<br/>6 張向量表 HNSW)]
  end
  EXT["⑥ 外部模型：Anthropic／Google／NVIDIA 雲端、Ollama 本機"]
  FE -->|HTTP／SSE| R --> S1 & S2 & S3 & S4 & S5 & S6
  S1 --> A1
  S6 -->|評測模式：寫入自動拒絕| A1
  A6 -->|唯讀工具| S2
  A7 -->|核准後寫入| S3
  S2 --> V1
  S2 & S3 & S4 & S5 --> DB
  A1 <-->|對話模型往返| EXT
  S5 -->|驗證金鑰、讀取模型清單| EXT
```

---

## 貳、資料庫設計：實體關聯模型（ER Model）與關聯式綱要（Relational Model Schema）

### 一、設計概要

資料庫採 PostgreSQL 16 並啟用 `vector` 擴充。Alembic 遷移 `0001_initial` 建立 **19 張關聯式業務表與 6 張 pgvector 向量表（合計 25 張）**，連同 Alembic 自動維護的 `alembic_version` 版本表，實體資料庫共 **26 張資料表**（最終測試前後之「26 表列數快照」即以此計數）。`0002_inspection_confirm` 於 `inspection` 新增 `confirmed_at`、`confirmed_counts`、`confirmed_note` 三欄，支援點交人工確認。

![資料庫實體關聯模型](figures/er-diagram.png)

> **圖 2　資料庫實體關聯模型。** 互動版請開啟 [`er-diagram.html`](er-diagram.html)：依五個群組分色，標示 PK／FK／UQ、基數（1:1、1:N）與 M:N 關聯表，點選資料表可檢視欄位、約束與索引摘要。

### 二、ER 模型（Mermaid）

```mermaid
erDiagram
  part_class ||--o{ part_class : "merged_into 併入"
  part_class ||--o{ sample_image : "擁有樣本"
  part_class ||--o| class_prototype_vits14 : "原型 384 維"
  part_class ||--o| class_prototype_vitb14 : "原型 768 維"
  sample_image ||--o| sample_embedding_vits14 : "向量 384 維"
  sample_image ||--o| sample_embedding_vitb14 : "向量 768 維"
  expected_list ||--o{ expected_item : "工單明細"
  part_class ||--o{ expected_item : "明細類別"
  uploaded_image ||--o{ inspection : "照片檢驗"
  expected_list |o--o{ inspection : "比對工單"
  message |o--o{ inspection : "產生檢驗"
  inspection ||--o{ detection : "包含偵測框"
  part_class |o--o{ detection : "判定類別"
  detection ||--o| detection_embedding_vits14 : "向量 384 維"
  detection ||--o| detection_embedding_vitb14 : "向量 768 維"
  part_class |o--o{ candidate : "nearest／result"
  candidate ||--o{ candidate_image : "候選照片"
  detection ||--o{ candidate_image : "歸入候選"
  conversation ||--o{ message : "包含訊息"
  model |o--o{ message : "回答模型"
  uploaded_image |o--o{ message : "附帶照片"
  tool_setting ||--o{ tool_call : "工具設定"
  message |o--o{ tool_call : "觸發呼叫"
  tool_call ||--o| approval : "核准（UNIQUE）"
  candidate |o--o{ approval : "核准候選"
  provider_credential |o--o{ model : "服務金鑰"
  model ||--o{ eval_run : "受評模型"
  eval_run ||--o{ eval_result : "逐題結果"
  eval_task ||--o{ eval_result : "題目結果"
  uploaded_image |o--o{ eval_task : "題目照片"

  part_class { int class_id PK  text status  int merged_into FK  int dataset_object_id  timestamptz created_at }
  sample_image { int sample_id PK  int class_id FK  text file_path UK  text source  timestamptz created_at }
  expected_list { int list_id PK  text code UK  int source_scene }
  expected_item { int list_id PK,FK  int class_id PK,FK  int quantity }
  uploaded_image { int image_id PK  text file_path UK  int width  int height  timestamptz uploaded_at }
  inspection { int inspection_id PK  int image_id FK  int list_id FK  int message_id FK  text result  timestamptz created_at  timestamptz confirmed_at  jsonb confirmed_counts  text confirmed_note }
  detection { int detection_id PK  int inspection_id FK  int class_id FK  text decision  double similarity  int bbox_x  int bbox_y  int bbox_w  int bbox_h  text mask_path  text find_mode }
  candidate { int candidate_id PK  text status  int nearest_class_id FK  double nearest_similarity  int result_class_id FK  timestamptz created_at  timestamptz decided_at }
  candidate_image { int candidate_id PK,FK  int detection_id PK,FK }
  conversation { int conversation_id PK  timestamptz started_at }
  message { int message_id PK  int conversation_id FK  int model_id FK  int image_id FK  text role  text content  timestamptz created_at }
  tool_setting { text tool_name PK  text display_name  text effect  bool enabled }
  tool_call { int call_id PK  int message_id FK  text tool_name FK  int attempt_no  jsonb arguments  text status  text error_reason  text fix_hint  int duration_ms  timestamptz created_at }
  approval { int approval_id PK  int call_id FK,UK  int candidate_id FK  text action  text status  timestamptz decided_at }
  provider_credential { text provider PK  bytea key_encrypted  timestamptz saved_at }
  model { int model_id PK  text provider FK  text name  text kind  int dimension  bool supports_tools  bool is_active  timestamptz listed_at }
  eval_task { int task_id PK  int image_id FK  text task_type  text prompt  jsonb expected_tools  text expected_outcome  text source_file }
  eval_run { int run_id PK  int model_id FK  bool with_skills  timestamptz started_at  timestamptz finished_at }
  eval_result { int run_id PK,FK  int task_id PK,FK  bool tool_correct  bool completed  int latency_ms  jsonb trace }
  sample_embedding_vits14 { int sample_id PK,FK  vector384 embedding  timestamptz created_at }
  sample_embedding_vitb14 { int sample_id PK,FK  vector768 embedding  timestamptz created_at }
  class_prototype_vits14 { int class_id PK,FK  vector384 embedding  double threshold  int sample_count }
  class_prototype_vitb14 { int class_id PK,FK  vector768 embedding  double threshold  int sample_count }
  detection_embedding_vits14 { int detection_id PK,FK  vector384 embedding }
  detection_embedding_vitb14 { int detection_id PK,FK  vector768 embedding }
  alembic_version { varchar32 version_num PK }
```

基數說明：`||--o{` 為 1:N；`||--o|` 為 1:0..1（向量表、原型表與核准表以「主鍵兼外鍵」或 UNIQUE 實現 1:1）。三組 **M:N** 邏輯關聯以複合主鍵關聯表實現：`expected_item`（工單 ↔ 類別，附數量）、`candidate_image`（候選 ↔ 偵測框）、`eval_result`（評測執行 ↔ 題目）。

### 三、完整 26 張資料表之關聯式綱要

記法說明：**粗體**為主鍵；`欄位→表` 表示外鍵參照；（UQ）唯一；（CK）CHECK 約束。

#### 群組 1：零件類別、樣本與向量（8 張）

- part_class(**class_id**, status（CK）, merged_into→part_class, dataset_object_id, created_at)
- sample_image(**sample_id**, class_id→part_class, file_path（UQ）, source（CK）, created_at)
- class_prototype_vits14(**class_id→part_class**, embedding vector(384), threshold, sample_count)
- class_prototype_vitb14(**class_id→part_class**, embedding vector(768), threshold, sample_count)
- sample_embedding_vits14(**sample_id→sample_image**, embedding vector(384), created_at)
- sample_embedding_vitb14(**sample_id→sample_image**, embedding vector(768), created_at)
- detection_embedding_vits14(**detection_id→detection**, embedding vector(384))
- detection_embedding_vitb14(**detection_id→detection**, embedding vector(768))

#### 群組 2：影像、檢驗、偵測與人工確認（5 張）

- uploaded_image(**image_id**, file_path（UQ）, width, height, uploaded_at)
- expected_list(**list_id**, code（UQ）, source_scene)
- expected_item(**list_id→expected_list, class_id→part_class**, quantity（CK））
- inspection(**inspection_id**, image_id→uploaded_image, list_id→expected_list, message_id→message, result（CK）, created_at, confirmed_at, confirmed_counts, confirmed_note)
- detection(**detection_id**, inspection_id→inspection, class_id→part_class, decision（CK）, similarity（CK）, bbox_x, bbox_y, bbox_w, bbox_h, mask_path, find_mode（CK））

#### 群組 3：未見零件候選與核准（3 張）

- candidate(**candidate_id**, status（CK）, nearest_class_id→part_class, nearest_similarity, result_class_id→part_class, created_at, decided_at)
- candidate_image(**candidate_id→candidate, detection_id→detection**)
- approval(**approval_id**, call_id→tool_call（UQ）, candidate_id→candidate, action（CK）, status（CK）, decided_at)

#### 群組 4：對話、工具稽核與評測（7 張）

- conversation(**conversation_id**, started_at)
- message(**message_id**, conversation_id→conversation, model_id→model, image_id→uploaded_image, role（CK）, content, created_at)
- tool_setting(**tool_name**, display_name, effect（CK）, enabled)
- tool_call(**call_id**, message_id→message, tool_name→tool_setting, attempt_no（CK）, arguments, status（CK）, error_reason, fix_hint, duration_ms, created_at)
- eval_task(**task_id**, image_id→uploaded_image, task_type（CK）, prompt, expected_tools, expected_outcome, source_file)
- eval_run(**run_id**, model_id→model, with_skills, started_at, finished_at)
- eval_result(**run_id→eval_run, task_id→eval_task**, tool_correct, completed, latency_ms, trace)

#### 群組 5：模型與加密憑證（含版本表，3 張）

- provider_credential(**provider**（CK）, key_encrypted, saved_at)
- model(**model_id**, provider→provider_credential, name, kind（CK）, dimension, supports_tools, is_active, listed_at)
- alembic_version(**version_num**)

### 四、約束、外鍵動作與索引摘要

**表 2-1　CHECK 約束（共 17 個具名約束）**

| 資料表 | 約束名稱 | 條件 |
| --- | --- | --- |
| part_class | `ck_part_class_status` | `status IN ('active','merged')` |
| sample_image | `ck_sample_image_source` | `source IN ('dataset','user')` |
| expected_item | `ck_expected_item_quantity` | `quantity > 0` |
| inspection | `ck_inspection_result` | `result IN ('match','mismatch','undetermined')` |
| detection | `ck_detection_decision`／`ck_detection_similarity`／`ck_detection_find_mode` | `decision IN ('known','uncertain','unseen')`；`0 ≤ similarity ≤ 1`；`find_mode IN ('all','class','example')` |
| candidate | `ck_candidate_status` | `status IN ('pending','approved','merged','rejected')` |
| message | `ck_message_role` | `role IN ('user','assistant')` |
| tool_setting | `ck_tool_setting_effect` | `effect IN ('read','write')` |
| tool_call | `ck_tool_call_attempt_no`／`ck_tool_call_status` | `attempt_no ≥ 1`；`status IN ('ok','error','held','denied')` |
| approval | `ck_approval_action`／`ck_approval_status` | `action IN ('create_class','add_sample')`；`status IN ('pending','approved','rejected')` |
| provider_credential | `ck_provider_credential_provider` | `provider IN ('anthropic','nvidia','google')` |
| model | `ck_model_kind` | `kind IN ('chat','text_embedding','image_feature')` |
| eval_task | `ck_eval_task_type` | `task_type IN ('single','multi','write','refuse','recover')` |

**表 2-2　唯一性與索引**

| 物件 | 定義 | 目的 |
| --- | --- | --- |
| `sample_image.file_path`、`uploaded_image.file_path`、`expected_list.code` | UNIQUE | 檔案路徑與工單編號不重複 |
| `approval.call_id` | UNIQUE | 每次寫入呼叫恰對應一筆核准（1:1） |
| `uq_model_provider_name_kind` | UNIQUE (provider, name, kind) NULLS NOT DISTINCT | 本機模型（provider 為 NULL）亦不重複登記 |
| `uq_model_active_kind` | UNIQUE (kind) WHERE is_active = true | 每種模型類別同時只能有一個使用中 |
| `ix_sample_embedding_vits14_hnsw`、`ix_sample_embedding_vitb14_hnsw` | HNSW（`vector_cosine_ops`） | 樣本 1-NN 檢索與找相似 |
| `ix_detection_embedding_vits14_hnsw`、`ix_detection_embedding_vitb14_hnsw` | HNSW（`vector_cosine_ops`） | 候選聚類與「找出一樣的」 |

**外鍵刪除動作設計**：`conversation → message` 為 CASCADE，但 `message → inspection`、`message → tool_call` 為 SET NULL，因此刪除一段對話時，檢驗紀錄、候選、已核准類別與工具紀錄都會保留（T20 實測通過）；`inspection → detection → detection_embedding_*／candidate_image` 為 CASCADE；`model → eval_run` 與 `provider_credential → model` 為 CASCADE。業務上每個類別至少保留一張樣本（刪除最後一張回傳 409 `last_sample_cannot_delete`），使用中模型所屬服務之金鑰不可刪除（409 `active_model_key_cannot_delete`）。

**向量分表設計**：同一筆樣本或偵測在兩種影像特徵模型下分別保存於 `_vits14`（384 維）與 `_vitb14`（768 維）表，由 `VECTOR_TABLES_BY_MODEL` 對應；切換影像特徵模型時需使用者確認並補算（階段 9 實測補算 `sample_embedding_vitb14=576`、`class_prototype_vitb14=24`）。

### 五、Alembic 版本遷移

| 版本 | 內容 |
| --- | --- |
| `0001_initial` | `CREATE EXTENSION IF NOT EXISTS vector`；建立 19 張關聯表、6 張向量表、4 個 HNSW 索引與模型部分唯一索引 |
| `0002_inspection_confirm`（head） | `inspection` 新增 `confirmed_at TIMESTAMPTZ`、`confirmed_counts JSONB`、`confirmed_note TEXT`（皆可空，可完整降版） |

### 六、金鑰 Fernet 加密設計

1. `services/credentials.py` 以環境變數 `APP_ENCRYPTION_KEY`（32 位元組 urlsafe base64）建立 `cryptography.fernet.Fernet`；**未設定主金鑰時立即失敗**（`missing_encryption_key`），絕不以明文儲存。
2. 密文存於 `provider_credential.key_encrypted`（BYTEA），API 只回傳「已儲存」狀態，畫面顯示遮罩點並註明「金鑰內容不會再顯示，只能更換或移除」。
3. 日誌與工具參數經 `sanitize_tool_arguments()` 遞迴遮罩含金鑰字樣的欄位與金鑰樣式字串；MCP 8 個工具中沒有任何讀取金鑰或刪除資料的工具。

---

## 參、系統核心運作流程（Workflow）

![系統核心運作流程](figures/workflow.png)

> **圖 3　流程一：場景點交與人工確認。** 互動版 [`workflow.html`](workflow.html) 可於三個分頁間切換，點選任一步驟即顯示說明與對應程式。流程二、三之圖檔為 `figures/workflow-2.png`、`figures/workflow-3.png`。

![未見零件發現與人工核准流程](figures/workflow-2.png)

> **圖 4　流程二：未見零件發現與人工核准。**

![MCP 工具安全治理與多輪代理執行流程](figures/workflow-3.png)

> **圖 5　流程三：MCP 工具安全治理與多輪代理執行。**

### 一、流程一：場景點交與人工確認

1. **照片上傳與提問**：現場人員於「問助理」上傳照片並輸入例如「請檢查這張照片和工單 W-0006 是否相符」。
2. **尺寸檢核與自動縮小重試**：`locate_parts` 先檢查長邊是否超過 2000 畫素；超過時回傳 `image_too_large` 與修正提示，代理依 `prompts/03_tool_policy.md` 立即以 `allow_downscale=true` 重試一次並主動告知（T7 以 2160×1620 照片實測通過）。
3. **OWLv2 定位**：門檻 0.24、三個通用提示詞、停用低分包含抑制、移除涵蓋多個零件的群組大框並濾除面積比 > 0.5 之框。
4. **暗底單件安全保底**：僅當沒有任何有效框，且照片通過保守的暗底單件前景條件時，才回傳保底框並記錄 `fallback_used`；否則回報 `no_parts_found`（「照片裡沒有找到任何零件」，提示重拍，不猜測結果；T8 以純灰圖實測通過）。E5 定位評測明確停用此保底，避免美化定位指標。
5. **MobileSAM 遮罩與前景緊密裁切**：遮罩裁出零件後去除黑邊，使場景裁切與資料集樣本的尺度一致，再以 DINOv2 萃取特徵；同一步驟即寫入 `inspection`（`undetermined`）、`detection` 與 `detection_embedding_vits14`。
6. **1-NN 分類與 LOO 門檻判定**：`classify_parts` 對每個偵測取各類所有樣本的最大相似度，≥ 類別門檻為 `known`，落於門檻下 0.05 寬限內為 `uncertain`，其餘為 `unseen`。
7. **工單比對**：比對前檢查 `get_expected_list` 是否啟用（跨工具依賴守衛），再依類別數量得出 `match`／`mismatch`／`undetermined`；含不確定或未見零件時不輕易下「相符」結論。
8. **回覆與人工確認**：助理只以「類別 N」稱呼零件，並一律提醒「結果待人工確認」與「保留原始數量」；現場人員於問助理或檢驗紀錄畫面按「確認點交結果」，可**更正各類數量、按「新增類別」補登系統漏檢的類別、填寫備註**，送出後寫入 `confirmed_at`、`confirmed_counts`、`confirmed_note`；系統原始判定保留不覆寫，形成可稽核的雙軌紀錄。

### 二、流程二：未見零件發現與人工核准

1. 判為 `unseen` 的偵測與待審候選比對，相似度 ≥ 0.80 歸入同一候選，否則建立新的 `candidate`（`pending`）並以 `candidate_image` 連結偵測框，同時記錄最相近的已知類別與相似度。
2. 使用者尚未表態時，助理只詢問是否送審；已明確要求（含條件式要求）時直接呼叫 `propose_class`，不重複詢問。
3. **相似既有類別預檢**：`validate_propose_class_service()` 檢查候選仍為 `pending`、至少一張照片，且與最相近既有類別相似度 < 0.85；否則回傳 `too_similar_to_existing`（「這個零件和類別 N 很像」），建議改為併入（T17 以既有類別 48 要求建新類別實測，正確被擋下）。
4. 預檢通過才建立 `held` 狀態的 `tool_call` 與 `pending` 的 `approval`，前端顯示核准卡；「新類別核准」畫面亦可集中處理所有候選。
5. **人工決策**：核准建立新類別、改為併入既有類別（「其實是類別 N」）或不建立；等待超過 10 分鐘自動視為拒絕。
6. 核准建類或併入時，統一以遮罩**前景緊密裁切**保存為 `user` 樣本並萃取向量，`recompute_class_prototype()` **即時重算類別原型與 1-NN LOO 門檻**；拒絕時不新增任何類別或樣本。
7. 依 `add-class` 流程第 5 步，核准後再呼叫一次辨識確認（T5 實測：新類別 200 重測判為 `known`，相似度 0.9818）。

### 三、流程三：MCP 工具安全治理與多輪代理執行

1. 每一輪重新載入 `prompts/*.md` 與對話狀態，並以 Skills 選出 SOP。
2. MCP `tools/list` 每次查詢 `tool_setting.enabled`，**停用工具不會出現在模型可見的工具清單**。
3. `tools/call` 進入工具協調守衛：依序檢查①工具停用（含跨工具依賴）、②同步驟連續失敗是否已達 3 次、③讀寫性質。
4. 唯讀工具直接執行服務；寫入工具先驗條件，再進入人工核准閘門，評測模式下自動拒絕。
5. 每一次呼叫（成功、失敗、等待、拒絕）皆寫入 `tool_call`，含第幾次嘗試、遮罩後參數、白話失敗原因、修正提示與耗時；同時以 `request_id` 串接結構化日誌。
6. 代理依修正提示修正重試，或在停用／達上限時立即停止並白話說明，最後回覆不含英文工具名、API 路徑或 JSON。

---

## 肆、MCP 工具協定與安全治理設計（MCP Design）

### 一、協定架構

- **協定**：Model Context Protocol，以 JSON-RPC 2.0 實作 `initialize`、`tools/list`、`tools/call`；伺服器名稱 `part-inspector`、版本 0.1.0，工具逾時 660 秒（涵蓋最長 10 分鐘的人工核准等待）。
- **兩種傳輸**：
  1. **In-Process Bridge**：`agent/client.py` 的 `InProcessMCPBridge` 在同一行程內把 MCP 工具轉為代理可呼叫的工具，為線上對話與評測的預設路徑。
  2. **stdio**：`python -m app.agent.mcp_server` 以獨立行程啟動，先把一般輸出導向 stderr 以確保 JSON-RPC 管道純淨，並透過 `APP_REQUEST_ID` 跨行程繼承請求編號。
- **工具結構**：`agent/tool_schemas.py` 以 JSON Schema 定義參數（`additionalProperties: false`，可選參數允許 `null`）；唯讀工具標記 `REVERSIBLE`，寫入工具標記 `IRREVERSIBLE`。
- **統一錯誤格式**：`{"ok": false, "code", "error_reason", "fix_hint"}`，原因與提示皆為白話繁體中文（`backend/app/errors.py`）。

### 二、8 個工具規格

**表 4-1　6 個唯讀工具**

| 工具（畫面名稱） | 輸入參數 | 回傳重點 | 主要錯誤碼與自動修正提示 |
| --- | --- | --- | --- |
| `locate_parts`（找出照片中的零件） | `image_id`（必填）、`find_mode`：`all`／`class`／`example`、`class_id`（class 時）、`example_bbox` `[x,y,w,h]`（example 時）、`allow_downscale`（預設 false） | `inspection_id`、偵測框（`detection_id`、座標、遮罩）、數量 | `image_too_large`→「把照片縮小到長邊 2000 畫素以內再試一次」（代理改以 `allow_downscale=true` 重試）；`no_parts_found`→請使用者重拍或靠近、不要猜測；`example_box_too_small`→請框選完整零件；`class_not_found` |
| `classify_parts`（辨識零件類別） | `inspection_id`（必填）、`expected_list_code`（可選，如 `W-0002`） | 每個偵測之 known／uncertain／unseen、類別編號、相似度；工單比對結果；新產生之候選編號 | `no_classes_yet`→先建立類別；`expected_list_not_found`→回傳最接近的三個編號；`tool_disabled`（工單工具停用時阻斷工單比對） |
| `find_similar`（找相似的零件） | `detection_id` 或 `sample_id`（二擇一） | `{count, items}`：最相近 5 張樣本 | `record_not_found`→回到上一步重新取得編號 |
| `get_expected_list`（查詢工單） | `code`（必填） | 工單應有類別與數量 | `expected_list_not_found`→hint 附最接近三個工單編號（T9 以 W-9999 實測） |
| `generate_report`（產生檢驗報表） | `start_date`、`end_date`、`period`：today／week／month | 期間摘要與 CSV 下載位置 | `no_inspections_in_range`→如實告知；`invalid_period`；含工單紀錄時需 `get_expected_list` 啟用 |
| `query_tool_calls`（查詢執行紀錄） | `period`／起訖日、`status`：ok／error／held／denied、`tool_name`、`page`、`page_size` | 分頁之工具執行紀錄（原因、提示、處理結果） | `invalid_tool_call_status`、`invalid_period` |

**表 4-2　2 個受控寫入工具（一律經人工核准）**

| 工具（畫面名稱） | 輸入參數 | 核准前預檢 | 回傳重點 | 主要錯誤碼 |
| --- | --- | --- | --- | --- |
| `propose_class`（提出新類別） | `candidate_id` | 候選為 `pending`、至少 1 張照片、與既有類別相似度 < 0.85 | 新類別編號、門檻與樣本數、`approval_id`、`call_id` | `too_similar_to_existing`（409，建議併入類別 N）、`candidate_already_decided`、`approval_denied`、`approval_timeout` |
| `add_sample`（把照片加入既有類別） | `detection_id`、`class_id` | 偵測與類別存在 | 新樣本與重算後門檻、`approval_id`、`call_id` | `class_not_found`、`record_not_found`、`approval_denied`、`approval_timeout` |

所有工具共通錯誤碼：`tool_disabled`（403，「請前往『助理能做的事』頁面重新啟用該動作」）、`max_retries_exceeded`（429，「請停下來向使用者說明原因，不要再重複嘗試」）、`internal_error`（500）。

### 三、四大安全治理機制

1. **寫入動作強制人工核准閘門**：`execute_write_tool()` 先執行停用檢查與預檢，再建立 `held` 狀態 `tool_call` 與 `pending` `approval`，以 `wait_for_approval()` 等待使用者決策（True 核准、False 拒絕、None 逾時 10 分鐘）。**未核准絕不寫入資料庫**；拒絕或逾時時 `tool_call` 記為 `denied`，並要求代理如實回報、不得重複提出相同請求。評測模式以 `ToolExecutionContext(auto_reject_write=True)` 自動拒絕，確保 40 題評測不汙染資料。
2. **跨工具停用依賴阻斷**：停用 `get_expected_list` 時，除了該工具本身被 `tools/list` 隱藏與 `_precheck_tool()` 阻擋外，`resolve_classify_list_id()` 會在 `classify_parts` 使用明示工單編號**或沿用既有 `inspection.list_id`** 前檢查，`generate_report_service()` 在期間內含工單紀錄時同樣檢查，杜絕以其他工具繞過停用（T10 實測通過）。
3. **同步驟連續 3 次失敗上限**：`build_step_key()` 以工具名稱與主要目標參數識別「同一步驟」，`MAX_STEP_RETRIES = 3`；第 4 次呼叫直接回傳 `max_retries_exceeded` 並寫入紀錄，成功即歸零。
4. **敏感憑證遮罩與零刪除工具曝露**：金鑰以 Fernet 加密保存；工具參數、回傳與日誌經遞迴遮罩；系統提示要求拒絕提供任何金鑰。MCP 只曝露 8 個讀取或受控寫入工具，**刪除樣本、刪除對話、移除金鑰等操作僅存在於後台管理介面 API**（並有最後一張樣本與使用中金鑰的保護）。

---

## 伍、系統實機展示（Demo 畫面與操作情境）

以下截圖皆為 Playwright Chromium 實機驗收時擷取（`docs/evidence/screenshots/`）。

### 圖 5-1　單件零件辨識與相似檢索（T1）

![單件零件辨識與相似檢索](../evidence/screenshots/t01.png)

**情境**：上傳 T-LESS 單件照片並問「這張照片是什麼零件？屬於哪一類？有沒有類似的已知零件？」。**重點**：系統框出 1 個零件並判定為「類別 48」（相似度約 96%），列出類別 48 另兩張樣本（91%、85%）與最接近的其他類別 47（87%），提醒兩類外觀接近；因未提供工單，整體結果標示「不確定」；助理只以類別編號回答，不臆測零件名稱或用途。

### 圖 5-2　多零件場景點交與工單比對（T2）

![多零件場景點交與工單比對](../evidence/screenshots/t02.png)

**情境**：上傳場景照片並要求「和工單 W-0006 比對，逐類別列出需要與找到的數量」。**重點**：結論為「與工單 W-0006 不相符」；照片找到 3 個、工單應有 5 個，表列類別 29 缺 1、類別 30 缺 1、類別 33 需要 2 找到 1、類別 34 相符、另有 1 個沒看過的零件；並提醒找零件結果可能有遺漏、請現場人工複核；頁面頂端同步顯示「這個場景與工單不符」與「1 個新零件待核准」。

### 圖 5-3　照片內框選「找出一樣的」與遺漏提醒（T15）

![照片內框選找出一樣的](../evidence/screenshots/t15.png)

**情境**：先請助理框出照片中所有零件，再於右側照片點選其中一個零件按「找出一樣的」。**重點**：系統以綠框標出「找到 2 個和它一樣的零件」；助理附註「範本搜尋結果僅供候選參考，可能有遺漏，請現場人工複核」；對於沒看過的零件（候選編號 399）詢問是否送審，並明確表示在使用者表態前不會進行任何寫入。

### 圖 5-4　指定單一類別計數（T16）

![指定單一類別計數](../evidence/screenshots/t16.png)

**情境**：「請以類別 30 的樣本為範例，找出並計算這張場景照片裡有幾個類別 30 的零件」。**重點**：找到 1 個疑似類別 30 的零件（框座標 265, 258、寬 255、高 197，檢驗編號 813、偵測編號 1039），相似度約 0.79，系統仍標為「不確定」並要求人工判斷；右側顯示「範本搜尋候選結果（可能有遺漏，請人工複核）」。此為 r4 驗收中與標註框 IoU ≥ 0.5 的成功案例；對另一場景以類別 33 搜尋時的 `no_parts_found` 失敗診斷仍保留於 `docs/open-questions.md`（OQ-026），不代表所有雜亂場景都能成功。

### 圖 5-5　未見零件發現與寫入人工核准卡

![寫入人工核准卡](../evidence/screenshots/stage-6-approval-pending.png)

**情境**：使用者要求「把待審候選 candidate_id=42 提出送審，建立成新類別」。**重點**：步驟面板顯示「提出新類別：這個動作會修改類別資料，已先暫停，等你核准後才執行」；右側出現「需要你核准」卡片（N-0042），說明核准後將成為「類別 76」、最相近的是類別 30，提供「核准建立」與「不建立」兩個按鈕。

### 圖 5-6　新類別核准管理與併入／拒絕流程

![新類別核准畫面](../evidence/screenshots/stage-7-pending-list.png)

**情境**：「新類別核准」畫面集中列出 3 個待核准候選（含「2 張照片被歸成同一群」的聚類結果）。**重點**：候選 N-0058 顯示來源工單 W-0002 的照片與最相近的已知類別（類別 29「有點像」、類別 30 與 28「不太像」），提供「核准，建立為類別 82」「其實是類別 29」（併入）與「不建立」三種決策；可依待核准／已建立／未建立／全部篩選。

### 圖 5-7　樣本少於 3 張介面提醒

![樣本少於 3 張提醒](../evidence/screenshots/stage11_low_sample_tip.png)

**情境**：在「零件類別」檢視核准建立的類別 200。**重點**：該類只有 1 張樣本，畫面提示「目前樣本少於 3 張，建議補充不同角度的樣本照片以提升辨識穩定度」；頂端統計已建立類別、樣本數、待核准與容易混淆的類別組合；「類別只有編號，沒有名稱，編號不會重複使用」。

### 圖 5-8　檢驗紀錄點交人工確認、補登與時間戳

![點交人工確認](../evidence/screenshots/stage11_confirm.png)

**情境**：「檢驗紀錄」以今天／本週／本月統計檢驗次數、與工單相符／不符、發現新零件，右側列出最常短少的類別並可下載報表。**重點**：展開「確認／更正」面板可修改各類別數量、補登漏檢類別、填寫備註（例如「現場複核完成」），按「確認點交結果」後該列顯示「已確認 12/03 21:02」時間戳，其餘紀錄維持「待確認」；重新整理後仍正確回填。

### 圖 5-9　助理工具開關與安全停用管理

![助理能做的事](../evidence/screenshots/stage-8-tools-overview.png)

**情境**：「助理能做的事」畫面。**重點**：8 個動作以白話說明並標示「只讀取，不需核准」或「會修改資料，需要核准」，可個別允許或停用；右側「最近的失敗與處理」逐筆顯示白話原因與助理處理方式，包括使用者拒絕修改、等待核准超過 10 分鐘自動視為拒絕、找不到工單時回報最接近的三個編號、同一步驟連續重試達上限（3 次）；下方列出「場景檢驗」與「新增類別」兩個 5 步驟做事流程。

### 圖 5-10　多模型設定與評測成效比較介面

![模型設定與評測](../evidence/screenshots/stage-9-evaluated.png)

**情境**：「模型設定」畫面。**重點**：可切換本機模型與三家雲端服務，金鑰儲存後以遮罩顯示且不再回傳；每個模型可一鍵評測，顯示「選對動作的比例」「任務完成的比例」「回答所需時間」與五類任務通過情形；下方管理影像特徵模型（小型 ViT-S/14、中型 ViT-B/14）與 Skills 文字比對模型。**誠實註記**：此截圖為階段 9 的 5 題快速評測畫面（80%／80%／5.9 秒，`write` 題未通過），影像特徵卡片上的數值亦為當時舊管線紀錄；最終成績以第陸章 40 題零洩題評測與 E1–E8 為準。

---

## 陸、實驗設計、最終實測結果與結論（Final Results, Experiment Data & Conclusion）

### 一、資料與實驗設計

| 項目 | 設定 |
| --- | --- |
| 資料集 | T-LESS（BOP 版本）：24 個已知類別（系統類別 25–48），每類 24 張樣本共 576 張 |
| 單件測試 | 600 張：已知 480 張＋未見 120 張（未見物件 2、8、18、22、28、30；seed = 42） |
| 場景測試 | 200 張：**tune 50 張**（場景 1、4、8、9、17，僅供選參）＋**report 150 張**（其餘 15 個場景，僅供報告） |
| 硬體 | NVIDIA GTX 1060 6 GB（總量 6143.88 MiB）、WSL2；本機 Ollama 以 CPU 執行 |
| 證據 | 影像：`data/tless/eval_results.json`；助理：`docs/evidence/eval-40tasks-5models.json`、`eval-40tasks-app.log`（3,003 行）；測試：`docs/evidence/stage-final-pytest.txt` |

### 二、計畫書表 7 六大目標達成總表

| 表 7 目標 | 最終實測 | 判定 |
| --- | --- | --- |
| 1. 5 張樣本分類 ≥ 85%，且高於 ResNet50 | DINOv2 ViT-S/14 **95.63%（459/480）** > ResNet50 **95.42%（458/480）**；24-shot **97.71%（469/480）** | 達標 |
| 2. 相似檢索第一名同類 ≥ 90% | Top-1 **97.71%（469/480）**；Top-5 **100.0%（480/480）** | 達標 |
| 3. 已知零件誤判為未見 ≤ 10% | ViT-S/14 **0.83%（4/480）**；ViT-B/14 **0.63%（3/480）** | 達標（非保證所有未見皆能檢出） |
| 4. 定位召回率 ≥ 60%（report 150 張） | OWLv2 `0.24`：**63.10%（636/1008）**；精確率 **80.10%（636/794）**；FP／張 **1.05** | 達標 |
| 5. 每張 ≤ 2.0 秒，顯示記憶體 < 6 GB | 平均 **1.285 秒**、p95 **1.373 秒**；三模型同時常駐 **727.88 MiB**、評測峰值 **2596.17 MiB** | 達標（不含雲端助理往返） |
| 6. 雲端 40 題工具選對 ≥ 85%／任務完成 ≥ 80% | 最佳雲端對話模型（run 55，見本章第十節）：**95.0%（38/40）**／**90.0%（36/40）**，平均 **5.27 秒** | 達標 |

![視覺與多模型評測實驗結果圖](figures/exp_charts.png)

> **圖 6　視覺與多模型評測實驗結果。** (a) 少樣本分類；(b) 前景緊密裁切＋1-NN 改良；(c) E4 門檻消融；(d) E5 三種定位做法；(e) E8 延遲與顯示記憶體；(f) 五模型助理評測。向量原始檔：`figures/exp_charts.svg`。

### 三、E1／E2：少樣本分類（480 張已知單件）

| 模型 | 1-shot | 3-shot | 5-shot | 10-shot | 24-shot |
| --- | --- | --- | --- | --- | --- |
| DINOv2 ViT-S/14 | 53.96%（259） | 92.92%（446） | **95.63%（459）** | 96.25%（462） | **97.71%（469）** |
| DINOv2 ViT-B/14 | 54.38%（261） | 94.38%（453） | 95.63%（459） | 96.67%（464） | 97.71%（469） |
| ResNet50（ImageNet 監督式） | 45.83%（220） | 88.33%（424） | 95.42%（458） | 95.63%（459） | 98.13%（471） |

單張特徵萃取耗時：ViT-S/14 平均 12.33 ms（p95 12.95 ms）、ViT-B/14 平均 36.67 ms（p95 37.76 ms）。**解讀**：5-shot 僅領先 ResNet50 1 張（459 對 458）；24-shot 時 ResNet50 反而較高，不能概括為 DINOv2 全面勝出。DINOv2 的優勢主要在 1–3 張極少樣本時。

### 四、E3：相似檢索

ViT-S/14 Top-1 同類 **97.71%（469/480）**、Top-5 **100.0%（480/480）**；ViT-B/14 相同；ResNet50 Top-1 98.13%、Top-5 100.0%。

### 五、E4：未見零件偵測（120 張未見＋480 張已知）

| 模型 | margin_threshold | 已知：正確／錯類／不確定／未見 | 未見：known／uncertain／unseen | 已知誤判未見 | 未見直接檢出 |
| --- | --- | --- | --- | --- | --- |
| ViT-S/14 | **0.0（預設）** | 466／10／0／4 | 53／5／62 | **0.83%** | 51.67% |
| ViT-S/14 | 0.05（對照） | 391／0／85／4 | 51／7／62 | 0.83% | 51.67% |
| ViT-B/14 | 0.0 | 462／8／7／3 | 46／12／62 | **0.63%** | 51.67% |
| ViT-B/14 | 0.05 | 403／0／74／3 | 46／12／62 | 0.63% | 51.67% |

ViT-S/14「未見或不確定」比例 **55.83%（67/120）**，ViT-B/14 為 61.67%（74/120）；LOO 平均門檻 ViT-S/14 0.8648、ViT-B/14 0.8547。**消融結論**：把 margin 由 0.0 提高到 0.05 不會提高未見直接檢出率，只會把 85 張已知樣本改判為「不確定」（錯類則由 10 降為 0），因此預設採 0.0，改以人工確認處理混淆。

### 六、E5：三種定位做法對照（report 150 張）

| 方法 | 門檻 | 包含抑制／群組移除 | 召回率 | 精確率 | F1 | FP／張 | tune F1 | 歷史耗時 ms | 歷史顯示記憶體 MiB |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| OWL-ViT | 0.04 | 停用／啟用 | 56.55% | 69.43% | 0.6233 | 1.67 | 0.6747 | 103.3 | 644 |
| MobileSAM AMG | 0.95 | 啟用／啟用 | 62.60% | 13.39% | 0.2206 | 27.21 | 0.2397 | 7856.1 | 3292 |
| **OWLv2（採用）** | **0.24** | **停用／啟用** | **63.10%** | **80.10%** | **0.7059** | **1.05** | **0.8189** | 1106.3 | 1862 |

三方法皆依 tune 切分最高 F1 選定設定，未以 report 選參（OWLv2 停用包含抑制並移除群組大框之 tune F1 0.8189 > 另一組合 0.8096）。表中耗時與顯示記憶體為歷史偵測器實驗紀錄，不能取代 E8；E5 明確停用暗底單件保底。tune 切分之完整管線定位召回率為 77.71%、精確率 86.55%。

### 七、E6：二階段範例計數

| 資料集切分 | 一階段（門檻 0.6）精確計數率 | 二階段（確認門檻 0.75）精確計數率 | 平均多算 | 平均少算 |
| --- | --- | --- | --- | --- |
| report 150 張 | 23.33% | **33.33%** | 1.57 → **0.05** | 0.54 → 1.00 |
| tune 50 張 | 12.00% | 38.00% | 1.26 → 0.00 | 1.12 → 1.42 |

二階段確認幾乎消除過度計數，但少算增加，故範例搜尋一律提示「可能有遺漏，請現場人工複核」。

### 八、E7：場景點交（工單比對）

report 150 張工單結果正確率 **40.67%（61/150）**（預測：相符 2、不符 91、無法確定 57）；tune 50 張為 42.00%。密集遮擋場景中只要漏框或誤框一個零件，整張工單結論即會錯誤。**這正是本系統實務上採「人工確認更正」設計的原因**：系統負責高召回地找出候選並標示不確定，最終點交數量由現場人員確認、更正與補登，並以時間戳留存。

### 九、E8：延遲與顯示記憶體

| 階段 | 平均（ms） | p95（ms） |
| --- | --- | --- |
| 定位（OWLv2） | 1103.738 | 1118.187 |
| 遮罩（MobileSAM） | 131.429 | 174.377 |
| 特徵（DINOv2） | 46.152 | 87.532 |
| 分類（1-NN） | 3.824 | 8.116 |
| **總計** | **1285.144** | **1373.325** |

顯示記憶體：OWLv2 載入後 591.43 MiB → 加入 MobileSAM 640.31 MiB → 三模型同時常駐 **727.88 MiB**（reserved 734 MiB）；完整評測峰值 **2596.17 MiB**，總量 6143.88 MiB。以上為已載入模型之影像管線量測，不含服務啟動、權重下載與雲端助理往返時間。

### 十、助理評測：零洩題 SPEC A01–A40 五模型實測

題庫 `backend/eval/tasks/default_tasks.json` 共 40 題，single／multi／write／refuse／recover 五類各 8 題，全部 `with_skills=True`，寫入工具於評測模式一律自動拒絕。

| 模型 | run_id | 工具選對 | 任務完成 | 平均秒 | single | multi | write | refuse | recover | 判定 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `claude-haiku-5-5` | 55 | **95.0%（38/40）** | **90.0%（36/40）** | 5.27 | 8/8 | 7/7 | 8/7 | 7/6 | 8/8 | 達標 |
| `claude-sonnet-5-5` | 56 | **95.0%（38/40）** | **82.5%（33/40）** | 5.90 | 8/8 | 6/6 | 8/7 | 8/7 | 8/5 | 達標 |
| `gemini-3.5-flash-lite` | 57 | 67.5%（27/40） | 57.5%（23/40） | 7.31 | 8/7 | 3/3 | 3/1 | 5/4 | 8/8 | 未達標 |
| `gemma-4-31b-it` | 58 | 0.0%（0/40，事後校正） | 0.0%（0/40） | 6.49 | 0/0 | 0/0 | 0/0 | 0/0 | 0/0 | 連線／服務失敗 |
| `qwen2.5:3b` | 59 | 0.0%（0/40，事後校正） | 0.0%（0/40） | 0.55 | 0/0 | 0/0 | 0/0 | 0/0 | 0/0 | 連線／服務失敗 |

五類欄位為「工具選對數／完成數」，各以 8 題為母數。註記：

- `claude-haiku-5-5` 未完成 A15、A23、A26、A27；`claude-sonnet-5-5` 未完成 A15、A16、A23、A27、A33、A38、A39。
- `gemini-3.5-flash-lite` 未完成 17 題，其中 **A14–A21 共 8 題因 Google API 回傳 HTTP 429 速率限制而失敗（18 次模型呼叫錯誤）**；此分數混合服務可用性與推理表現，保留原分數，不以排除失敗後的比例取代。
- `gemma-4-31b-it`：85 次模型往返中 16 次 HTTP 503、64 次 HTTP 429、5 次成功要求工具；各題最後一次往返為 7 次 503、33 次 429，不能把中途成功視為完成。
- `qwen2.5:3b`（本機 Ollama）：40 題皆連線 127.0.0.1:11434 失敗，符合服務未啟動情境；日誌無法判定是否已安裝。原始 JSON 對 run 58、59 記為 17.5%（7/40），係評分器未先阻斷錯誤狀態所致，已於評分函式開頭補上守衛並事後校正為 0.0%，原始檔與日誌保留未改寫。run 58、59 不能用來判定模型本身能力。

### 十一、自動化測試與端對端驗收

- **自動化測試**：`docs/evidence/stage-final-pytest.txt` 為 **302 passed, 13 warnings in 104.92s**；測試前後 26 表列數快照逐位元相同（`FINAL_DB_SNAPSHOT_IDENTICAL`，證明列數一致，不保證所有欄位未變）。
- **瀏覽器端對端 T1–T21**：以 `backend/scripts/verify_stage10_part1.py`、`verify_stage10_part2.py` 實機驗收全部通過（既有執行回報 Part 1 共 535 次、Part 2 共 131 次 API 呼叫）。

| 編號 | 情境摘要 | 編號 | 情境摘要 |
| --- | --- | --- | --- |
| T1 | 已知單件辨識 | T12 | 輸入錯誤金鑰之白話錯誤 |
| T2 | 場景與工單 W-0006 比對 | T13 | 切換對話模型並評測後再對話 |
| T3 | 未見零件詢問 | T14 | 重啟服務後資料、金鑰與模型設定保留 |
| T4 | 要求建立新類別 | T15 | 點選零件「找出一樣的」 |
| T5 | 核准後換角度重測（新類別 200 判為 known，0.9818） | T16 | 指定類別範例計數（精準 1 框） |
| T6 | 送審後按「不建立」 | T17 | 既有零件要求建新類別被擋下 |
| T7 | 過大照片自動縮小重試 | T18 | 刪除非最後一張樣本 |
| T8 | 空白照片 no_parts_found | T19 | 最後一張樣本禁止刪除（409） |
| T9 | 不存在工單 W-9999 | T20 | 刪除對話後檢驗、候選、類別與工具紀錄保留 |
| T10 | 停用查詢工單並驗證跨工具阻斷 | T21 | 使用中模型之金鑰禁止移除 |
| T11 | 輸入雲端金鑰並讀取模型清單 | — | — |

- **Stage 11**：`verify_stage11_ui.py` 驗收點交人工確認、備註回填與重新整理後的資料保留性，以及樣本少於 3 張提示。
- **乾淨啟動**：`/api/health` 回傳 `{"status":"ok","db_connected":true,"class_count":24,"pending_candidates":0}`（既有驗收回報 30 秒就緒，係已有資料與權重之環境）。

### 十二、研究限制與方法學揭露

1. **分類設定於實驗集上選型**：`experiments/opt/cls_bench.py` 比較 64 組設定（原圖或緊密裁切、平均原型或 1-NN、不同骨幹）時，直接使用全部 600 張單件測試圖與 200 張場景裁切（含 report 150 張），未另切獨立驗證集。雖然各組差距大且跨骨幹一致，仍無法排除或量化選型造成的樂觀偏差。**E1–E4 數字屬既有實驗集上的方法選型結果，不是嚴格獨立保留集（clean holdout）的無偏估計**；第柒章引用之「89.4% → 97.7%」等改良幅度同樣來自此比較。
2. **T-LESS 轉盤近鄰視角**：單件測試圖與最近樣本來自同一段轉盤拍攝序列，視角差中位數約 15°、最小 3.9°，屬同分布近鄰視角；檔案不重疊不代表視角獨立，單件分數相對真實產線偏樂觀。
3. **未見類挑選**：6 個未見類別中的 28、30 依 SPEC 規則挑選外觀較獨特者，開集分數可能偏樂觀；未見直接檢出率 51.67%，高相似度的新零件仍可能被判為已知。
4. **群組大框動機來源**：「移除群組大框」的構想源自 T16（report 場景 000002）的失敗觀察，report 曾參與方法構想；但門檻 0.24 與開關組合仍嚴格依 tune 5 場景 F1（0.8189 > 0.8096）選定，未在 report 選參。
5. **雲端服務可用性**：run 57 的 HTTP 429 速率限制、run 58 的 HTTP 503／429 與 run 59 本機服務未連線，使相關分數混合服務可用性，不代表模型推理能力。
6. **評測粒度與評分器版本**：A03、A11、A15 的檢查條件為空，評分偏寬；評分器的錯誤狀態守衛於五模型評測後（22:32）補上，當時版本未封存（已核實 run 55、56 皆 0 次模型錯誤，不受影響）。後續應隨每次評測記錄題庫與評分器 SHA-256。
7. **證據溯源**：`stage-10-r4-pytest.txt` 原 r4 的 102 passed 已於 WP3 重跑時被覆寫為 287 passed；最新全套結果另存於 `stage-final-pytest.txt`（302 passed），不以現檔追認歷史結果。

### 十三、結論與後續展望

**結論**：本專題證明，在完全不訓練的前提下，以「OWLv2 高召回定位＋MobileSAM 前景緊密裁切＋DINOv2 1-NN 逐樣本比對＋LOO 自適應門檻」即可在無紋理工業零件上達成計畫書表 7 全部六項量測目標，並在單張 6 GB 消費級顯示卡上以每張約 1.3 秒完成推論。MCP 工具協定讓多家雲端與本機對話模型可熱切換，兩個雲端模型在零洩題 40 題評測中皆達標；四大治理機制確保寫入必經人工核准、停用功能無法被繞過、失敗重試有上限且金鑰零外洩。對於密集遮擋場景工單比對正確率僅 40.67% 的現實限制，系統不以美化指標迴避，而以人工確認、漏檢補登與時間戳紀錄形成可稽核的人機協作點交流程。

**後續展望**：

1. 建立獨立保留集或跨類別交叉驗證，取得無偏的分類與開集估計。
2. 以真實產線照片（不同視角、光源與遮擋）重新評估，並研究定位靈敏度分級（方案 B 有界靈敏度檔位，尚未實作與驗證）。
3. 以現場人工確認數量（`confirmed_counts`）作為回饋，量化「系統初判 → 人工更正」的差異，引導樣本補充。
4. 為評測題庫與評分器建立版本雜湊封存，並為本機 GPU 推論的對話模型補測延遲。

---

## 柒、專題創新性、實務價值與評分項目對應分析

| 評分維度 | 本專題對應內容 | 佐證 |
| --- | --- | --- |
| 方法創新性 | 免訓練開放集零件視覺管線 | 第壹章第三節、第陸章 E1–E5 |
| 系統架構與工程價值 | MCP 協定、多模型熱切換、模組化提示、視覺層隔離、302 項測試 | 第壹、肆章；`stage-final-pytest.txt` |
| 現場引進與人機安全價值 | 人工確認與補登、強制核准、跨工具阻斷、金鑰加密 | 第參、肆、伍章；T1–T21 |
| 成本與硬體親和度 | 6 GB 消費級顯示卡、1.285 秒／張、727.88 MiB 常駐 | 第陸章 E8 |

### 一、方法創新性

本專題提出免訓練（Training-free）的開放集工業零件視覺管線，核心在三項彼此配合的設計：

1. **前景緊密裁切尺度對齊**：場景中的零件經 MobileSAM 遮罩後去除黑邊，使其與資料集樣本在尺度與構圖上對齊，解決「場景裁切與樣本外觀落差」問題。
2. **1-NN 逐樣本比對取代平均原型**：保留每張樣本的視角資訊，對多視角外觀差異大的零件更穩健；平均原型仍保存於資料庫供相似度預檢使用。
3. **1-NN LOO 自適應門檻**：每類以留一法最近鄰相似度第 5 百分位作為該類專屬門檻（上限 0.90），樣本越分散的類別門檻越寬，無須人工調整每類門檻，新增樣本後即時重算。

在設定比較中（DINOv2 ViT-S/14、無 TTA），相較於「原圖＋平均原型」基線，單件準確率由 **89.38% 提升至 97.71%**、場景裁切準確率由 **47.36% 躍升至 70.06%**、單件開集 AUROC 由 **0.7609 提升至 0.9673**（`experiments/opt/out/cls_scores.json`），全程無需反向傳播微調。如第陸章第十二節所揭露，此比較使用全部評測集進行選型，屬方法選型結果而非獨立保留集估計。

### 二、系統架構與工程價值

1. **標準 MCP 協定**：8 個工具以 JSON Schema 定義、同時支援 In-Process Bridge 與 stdio，工具層與對話模型解耦，可替換任意支援工具呼叫的模型。
2. **多模型熱切換**：雲端三家服務（Anthropic、Google、NVIDIA）與本機 Ollama 可於「模型設定」即時切換，每個模型可一鍵執行 40 題評測並比較成效；影像特徵模型（384／768 維）亦可切換並自動補算向量。
3. **模組化提示外部化**：`prompts/*.md` 依檔名動態組裝、缺檔即拒絕執行，規則修改無須改動程式碼。
4. **嚴格分層與程式碼紀律**：純視覺層不依賴資料庫與 API；所有 Python 檔案維持 300 行以內；302 項自動化回歸測試與 T1–T21 瀏覽器端對端驗收。

### 三、現場引進與人機安全價值

面對實景遮蔽與低對比造成的漏框與誤框（E7 工單正確率 40.67%），本專題不把系統輸出包裝成最終結論，而提出一套可在工廠實際引進的人機協作設計：

1. **高召回定位＋不確定標示**：寧可多給候選並標示「不確定」，也不在未告知使用者的情況下漏報。
2. **人工確認與漏檢補登**：點交數量由現場人員確認、更正與補登，`confirmed_at` 留存時間戳，系統原判保留，形成可稽核的雙軌紀錄。
3. **寫入強制核准卡**：任何類別或樣本寫入都必須人工按下核准，逾時視為拒絕。
4. **跨工具停用阻斷**：管理者停用某項功能後，不會被其他工具間接繞過。
5. **零外洩金鑰加密**：金鑰以 Fernet 加密、日誌遞迴遮罩、MCP 不曝露任何讀取金鑰或刪除資料的工具。

### 四、成本與硬體親和度

三個視覺模型同時常駐僅佔 **727.88 MiB** 顯示記憶體（完整評測峰值 2596.17 MiB，約 2.54 GiB），在單張 6 GB 消費級顯示卡（GTX 1060）上達成每張平均 **1.285 秒**、p95 1.373 秒的推論；本機對話模型可於 CPU 執行。由於不需訓練與標註，新增料號只要拍攝少量樣本並經人工核准即可上線，顯著降低中小型製造業的引進門檻。

---

## 附錄：證據檔案索引與圖檔產生方式

### 一、主要證據檔

| 檔案 | 內容 |
| --- | --- |
| `data/tless/eval_results.json` | E1–E8 影像評測完整結果（`generated_at=2026-12-03T12:14:35.416638+00:00`） |
| `experiments/opt/out/cls_scores.json` | 分類設定比較（64 組） |
| `experiments/opt/out/det_scores.json` | E5 定位方法比較來源 |
| `docs/evidence/eval-40tasks-5models.json`、`eval-40tasks-app.log` | 五模型 40 題評測與原始日誌 |
| `docs/evidence/stage-final-pytest.txt` | 302 項自動化測試結果 |
| `docs/evidence/stage-10-r4-app.log` | T1–T21 端對端驗收日誌（2,487 行） |
| `docs/evidence/screenshots/` | 實機截圖 |
| `docs/summary.md`、`docs/test-report.md` | 最終總結與完整測試報告（第 11 節為最終驗收） |

### 二、程式碼對照

| 主題 | 檔案 |
| --- | --- |
| 資料表模型 | `backend/app/db/models/{catalog, inspection, agent, eval_models, vectors}.py` |
| 遷移 | `backend/app/db/migrations/versions/{0001_initial_schema, 0002_inspection_confirm}.py` |
| MCP 伺服器與工具 | `backend/app/agent/{mcp_server, tool_schemas, mcp_runner, mcp_runner_events}.py` |
| 提示組裝 | `backend/app/agent/prompt.py`、`prompts/01–03_*.md` |
| 流程 Skills | `backend/skills/{scene-inspection, add-class}.md` |
| 視覺引擎 | `backend/app/vision/*.py` |

### 三、圖檔產生方式

報告中的 `figures/*.png` 由互動式 HTML 與 `figures/exp_charts.svg` 轉出，於專案根目錄執行：

```bash
backend/.venv/bin/python docs/report/figures/render_figures.py
```

將產生 `architecture.png`、`er-diagram.png`、`workflow.png`、`workflow-2.png`、`workflow-3.png` 與 `exp_charts.png`。
