# 零件檢驗助理（第一版）

以對話與照片操作的智慧零件檢驗助理。使用 OWLv2（預設）、MobileSAM 與 DINOv2 進行純推論零件定位、輪廓分割與少樣本分類，並搭配 PostgreSQL + pgvector 與 `disesfgewu-agent`（MCP 工具與 Skills）完成工單比對與需經人工核准的新類別建立流程。

## 系統需求

- Windows 11 + WSL2（或 Linux）
- NVIDIA GPU（已驗證 GTX 1060 6 GB）
- Docker & Docker Compose
- `uv`（用於建立 Python 3.11 虛擬環境）
- Node.js 22+ & npm
- 本機 Ollama（選用，CPU 執行如 `qwen2.5:3b` 或 `qwen2.5:7b`）

## 從乾淨環境啟動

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

遷移 head 為 `0002_inspection_confirm`（新增點交確認時間、人工數量與備註）；既有資料庫也需執行 `alembic upgrade head`。

### 4. 下載 T-LESS 資料集與模型權重並匯入初始類別

```bash
bash backend/scripts/download_data.sh
bash backend/scripts/download_models.sh
backend/.venv/bin/python backend/scripts/import_tless.py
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

預設 OWLv2 門檻 `0.24`，停用低分包含抑制、啟用群組大框移除；MobileSAM 遮罩與 tight-crop 前處理後，以 DINOv2 特徵做 1-NN 分類。範例搜尋另保留 OWL-ViT 路徑；暗底單件保底不納入 E5 定位評測。

檢驗紀錄支援點交人工確認、數量更正與備註持久保存；少於 3 張樣本會提示補樣本，範本搜尋需人工複核。評測題庫為 `backend/eval/tasks/default_tasks.json` 的 40 題（single／multi／write／refuse／recover 各 8 題）。

Stage 10 r4 全套 pytest 102 passed；雲端助理 run 47 工具選對與任務完成皆 36/40。完整實測、生成時間、未過原因及 SHA-256 見 [驗收報告](docs/test-report.md) 與 [專案總結](docs/summary.md)。最終獨立審查與 GitHub 推送仍待執行。

## 助理系統提示詞

專案根目錄 `prompts/` 統一維護系統規則，依數字檔名排序組合：

- `01_role_and_rules.md`：角色、白話回答、不得猜測與必要資訊追問。
- `02_handover_and_caveats.md`：人工點交、原始數量、候選搜尋風險與密鑰拒絕。
- `03_tool_policy.md`：定位後分類、縮圖重試、核准卡與錯誤復原。

聊天與評測每次呼叫模型時重新讀取 Markdown，修改後下一次執行即生效，不需重啟。`SYSTEM_PROMPT_ZH_TW` 僅保留為相容的匯入時快照；執行流程使用 `load_system_prompt()`。`build_conversation_prompt` 與評測的照片編號／提問外框僅由程式組裝結構化狀態，獨立傳入 `userPrompt`，不含系統行為規則。

評測題庫以 `task_code` 排序同步為 A01–A40，執行依相同來源的題目順序傳入 metadata；題目文字可以重複，不能作為題目識別鍵。`fixture`、`check` 與預期結果僅供測試準備及評分，不傳給模型。
