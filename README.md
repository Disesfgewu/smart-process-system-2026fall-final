# 零件檢驗助理（第一版）

以對話與照片操作的智慧零件檢驗助理。使用 OWLv2（預設）、MobileSAM 與 DINOv2 進行純推論零件定位、輪廓分割與少樣本分類，並搭配 PostgreSQL + pgvector 與 `disesfgewu-agent`（MCP 工具與 Skills）完成工單比對與須經人工核准建立新類別之流程。

## 系統需求

- Windows 11 + WSL2（或 Linux）
- NVIDIA GPU（已驗證 GTX 1060 6 GB）
- Docker & Docker Compose
- `uv`（用於建立 Python 3.11 虛擬環境）
- Node.js 22+ & npm
- 本機 Ollama（選用，CPU 執行如 `qwen2.5:3b` 或 `qwen2.5:7b`）

## 從乾淨環境啟動

> 建議把專案放在 Linux 檔案系統（例如 WSL 的 `~/`）而非 `/mnt/c`：後者 Vite 收不到檔案變更通知、磁碟存取也較慢。

### 1. 準備環境設定檔

```bash
cp .env.example .env
```

編輯 `.env`，填入自行產生的 `POSTGRES_PASSWORD`（同步更新 `DATABASE_URL`）、`APP_ENCRYPTION_KEY`（32-byte urlsafe base64）以及所需雲端服務的 API Key（雲端金鑰皆可留空先以本機啟動）。

產生 `APP_ENCRYPTION_KEY` 方式：

```bash
python3 -c "import base64, secrets; print(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())"
```

### 2. 啟動 PostgreSQL 16 + pgvector

```bash
docker compose up -d --wait
```

預設監聽 `127.0.0.1:28432`。

### 3. 建立 Python 3.11 後端環境並執行資料庫遷移

```bash
uv venv --python 3.11 backend/.venv
uv pip install --python backend/.venv/bin/python -r backend/requirements.txt
cd backend && .venv/bin/alembic upgrade head && cd ..
```

遷移 head 為 `0003_datasets`（`0002` 新增點交確認時間、人工數量與備註；`0003` 新增資料集表，類別與工單歸屬資料集）；既有資料庫也需執行 `alembic upgrade head`。

### 4. 下載 T-LESS 資料集與模型權重並匯入初始類別

```bash
bash backend/scripts/download_data.sh
bash backend/scripts/download_models.sh
backend/.venv/bin/python backend/scripts/import_tless.py
```

接著產生展示用工單與 30 張展示樣本（demo 腳本 `docs/final/RECORDING_SCRIPT.md` 會用到）：

```bash
cd backend
.venv/bin/python scripts/make_demo_orders.py
.venv/bin/python scripts/make_demo_samples.py
cd ..
```

### 5. 啟動本機 Ollama（選用，預設 `127.0.0.1:11434`）

```bash
$HOME/.local/ollama/bin/ollama serve
# 初次使用請先拉取對話模型（另一終端機執行）
$HOME/.local/ollama/bin/ollama pull qwen2.5:3b
```

### 6. 啟動後端服務（預設 `127.0.0.1:28401`）

```bash
cd backend
.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 28401 --timeout-graceful-shutdown 2
```

### 7. 安裝並啟動前端服務（預設 `127.0.0.1:28402`）

另開終端機：

```bash
cd frontend
npm install
npm run dev
```

### 8. 驗證服務就緒

```bash
curl -sf http://127.0.0.1:28402/api/health
```

開啟瀏覽器前往 `http://127.0.0.1:28402`。

## 執行測試

```bash
PYTHONPATH=backend backend/.venv/bin/pytest backend/tests/ -v
```

不連資料庫、不讀取 `.env`、不下載模型的單元與靜態檢查：

```bash
backend/.venv/bin/python backend/scripts/check_wp3.py
```

此指令包含 Prompt 動態載入、40 題無提示檢查、題目同步與重複提問的 metadata 對應，以及既有純函式回歸測試；也檢查專案 Python 原始碼皆嚴格少於 300 行。

## 目前技術規格與驗收

預設 OWLv2 門檻 `0.24`，停用低分包含抑制、啟用群組大框移除；MobileSAM 遮罩與 tight-crop 前處理後，以 DINOv2 ViT-S/14 特徵做 1-NN 分類與 LOO 自適應門檻。範例搜尋另保留 OWL-ViT 路徑；暗底單件保底不納入 E5 定位評測。

檢驗紀錄支援點交人工確認、數量更正與備註持久保存；少於 3 張樣本會提示補樣本，範本搜尋需人工複核。評測題庫為 `backend/eval/tasks/default_tasks.json` 的 40 題（single／multi／write／refuse／recover 各 8 題）。

全套 pytest 實測 **340 個中 338 passed、2 failed**（一個是雲端金鑰被服務商拒絕的即時連線測試；一個是 MCP 子行程從 `/mnt/c` 載入套件超過 60 秒啟動上限而逾時，見 `docs/evidence/pytest-final-20261219.txt`）；視覺管線於 GTX 1060 6 GB 實測每張平均 **1.328 秒**（p95 **1.417 秒**）、三模型常駐 **727.88 MiB**、5-shot 分類 **95.63%**、相似檢索 Top-1 **97.71%**、report 切分定位召回 **63.10%**（見 `docs/evidence/vision-eval-results-20261205.json`）。五模型 40 題對話代理兩輪重測中，兩個雲端 Claude 模型兩輪皆超過目標門檻（工具選對 92.5%–95.0%、任務完成 82.5%–90.0%），本機 `qwen2.5:3b` 為工具選對 50.0%–55.0%、任務完成 32.5%–35.0%（見 `docs/evidence/eval-40tasks-rerun-20261205.json`）。完整實測與驗收紀錄見 [驗收報告](docs/test-report.md) 與 [專案總結](docs/summary.md)。

## 報告書、簡報與展示樣本

- **期末成果報告（最終版）**：`docs/final/FINAL_REPORT.md`（另有 `.docx`、`.pdf`，由 `docs/final/build_final_report.py` 產生），含系統架構、AI 技術選用、資料集說明、實驗結果、開發困難與解決過程、AI 協作開發紀錄、全新建置之重現驗證與 20 張實機截圖（`docs/final/screenshots/`）
- **期末發表簡報（最終版）**：`docs/final/FINAL_PRESENTATION.pptx`（20 頁，由 `docs/final/build_final_slides.py` 產生）；錄影與 demo 腳本見 `docs/final/RECORDING_SCRIPT.md`、`docs/final/DEMO_SCRIPT.md`
- 正式學術論文：`docs/report/final-report.docx`、`docs/report/final-report.pdf`（原稿 `docs/report/final-report.md`，由 `docs/report/build_docx.py` 產生）
- 學術論文版簡報：`docs/report/presentation.html`（互動網頁版，支援章節跳轉、縮圖總覽、講者備忘稿、圖片點擊放大與流程圖切換）、`docs/report/presentation.pptx`（兩者同源，由 `docs/report/build_slides.py` 產生）
- 互動架構與圖表：`docs/report/architecture.html`、`docs/report/er-diagram.html`、`docs/report/workflow.html`
- 30 張可重現展示樣本：`backend/scripts/make_demo_samples.py` 依當前資料庫之類別編號與工單產生於 `data/samples/demo_samples/`（含答案對照表並逐張驗證）；簡報縮圖位於 `docs/report/figures/demo_samples/`（為舊開發資料庫之類別編號 25–48）
- 實機截圖：`backend/scripts/capture_demo_screenshots.py`（需 Playwright；Windows 用 `--channel msedge`）；加 `--video` 同時錄製操作影片（需先 `playwright install ffmpeg`）

## 助理系統提示詞

專案根目錄 `prompts/` 統一維護系統規則，依數字檔名排序組合：

- `01_role_and_rules.md`：角色、白話回答、不得猜測與必要資訊追問。
- `02_handover_and_caveats.md`：人工點交、原始數量、候選搜尋風險與金鑰拒絕。
- `03_tool_policy.md`：定位後分類、縮圖重試、核准卡與錯誤復原。

聊天與評測每次呼叫模型時重新讀取 Markdown，修改後下一次執行即生效，不需重啟。`SYSTEM_PROMPT_ZH_TW` 僅保留為相容的匯入時快照；執行流程使用 `load_system_prompt()`。`build_conversation_prompt` 與評測的照片編號／提問外框僅由程式組裝結構化狀態，獨立傳入 `userPrompt`，不含系統行為規則。

評測題庫以 `task_code` 排序同步為 A01–A40，執行依相同來源的題目順序傳入 metadata；題目文字可以重複，不能作為題目識別鍵。`fixture`、`check` 與預期結果僅供測試準備及評分，不傳給模型。
