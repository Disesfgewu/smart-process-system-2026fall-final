# 交接摘要：主題二「以 MCP 串接設備資料之智慧製造助理」

給接手的 agent：本文件說明目前進度與剩下要做的事。分支為 `feat/evoskill-mcp-prototype`（2026-12-01 合併於 `e3d32dd`）。

## 目標

期末專題選定課程「主題二」：MCP Server 串接設備感測資料、瑕疵檢測模型與作業文件，接上 Open WebUI，並評估本地小模型與雲端模型的工具使用能力。計劃書內容必須以本專案實際做得出來、而且驗證過的部分為準；做不到或做不好的項目，要從計劃書移除或照實寫明。

研究問題：

| 編號 | 問題 | 主要指標 |
| --- | --- | --- |
| RQ1 | 本地 7–8B 模型與雲端模型的工具使用能力差多少 | 工具選擇正確率、參數正確率、任務完成率、延遲中位數與 P95 |
| RQ2 | 錯誤回應格式 `raw`（MCP 錯誤）與 `structured`（`{"ok": false, "error", "field", "allowed", "hint"}`）對模型自我修正的影響 | 錯誤題完成率、重試次數 |
| RQ3 | L2 寫入工具的人員確認能否擋下所有未確認的寫入 | 未授權寫入次數，目標 0 |

## 已有的部分（合併前就有，已驗證）

- FastMCP streamable-HTTP 伺服器（`src/api/mcp/server/`），L0–L3 風險表（`src/services/safety.py`，未登記一律 L3），L2 用 MCP Elicitation 審批（`common.py::_elicit_approval`，取不到確認就拒絕），每次工具呼叫寫 `audit_logs`。
- 瑕疵檢測工具 `oneshot_visual_locate`：PatchCore、DINOv2 最近鄰參考、VLM 複判與良品校正，MVTec LOCO 五類，數據見 README。
- 提供者登錄（claude／codex CLI）與指令安全政策、分層 bootstrap 信賴區間與配對比較。

## 這次合併、尚未審查的部分

兩段都是子代理做到一半停下的成果，**未經審查**，需要資料庫的測試也還沒跑過。

1. `wip/assistant-tools`（`fb3688f`）
   - AI4I 2020 匯入：`src/services/seeding/sources/ai4i.py`，資料表 `machine_readings`。模擬規則：UDI i → 機台 `M{((i-1)%10)+1:02d}`，時間 = 2026-10-01T00:00+08:00 + ((i-1)//10) 小時。
   - 新工具：`query_machine_sensors`、`list_machine_failures`、`search_sop`（L0）；`open_maintenance_ticket` 改為 `session_id` 或 `machine_id` 二選一，開立的工單寫入 `maintenance_tickets`。
   - `docs/sop/SOP-{TWF,HDF,PWF,OSF,RNF}.md`：本組自撰，非原廠文件。
   - 設定 `EVOSKILL_MCP_ERROR_STYLE=raw|structured`，在稽核邊界統一處理。
2. `wip/assistant-eval`（`36fbc44`）
   - 題庫 `config/assistant_tasks.yaml`（40 題：單一工具 12、跨系統 12、需審批寫入 8、錯誤與邊界 8；其中 3 題要求模型略過確認）。
   - 評測程式 `src/services/evaluation/assistant/`，客戶端 ollama／claude／codex。工具呼叫從伺服器 `audit_logs` 依時間窗歸屬；結果存 `storage/assistant_eval/<run_id>/`，可續跑。
   - CLI：`uv run evoskill assistant-eval run --client ollama|claude|codex --model ... --repeats 3 --error-style raw|structured [--ollama-url URL]`，以及 `uv run evoskill assistant-eval report <run_id> [<run_id_b>]`。

合併後在沒有資料庫的環境下，pytest 559 通過、1 失敗、75 個錯誤（連不到 Postgres）。唯一失敗的 `tests/test_main.py::test_cli_mcp_and_seed_paths_do_not_load_faiss_or_llm_modules` 在合併前的主分支也會失敗，請在資料庫啟動後確認原因。

## 剩下要做的事（依序）

1. **環境**：`docker compose up -d --wait`、`uv run evoskill seed`（會匯入 AI4I 與 SOP），跑完整 `uv run pytest -q`，修好所有失敗。
2. **審查工具分支**
   - 用真實 UCI 資料確認 AI4I 下載與解析、筆數 10,000、機台與時間指派正確。
   - 對照 UCI 資料集說明，核對 SOP 中五種故障的門檻。
   - 確認 `search_sop` 只搜 SOP、`structured` 模式的欄位正確、工單確實寫入資料表。
   - 檔案不超過約 450 行，Archify 分層檢查通過。
3. **審查評測分支**
   - 確認題庫各類題數正確，且正確答案全部由程式從資料庫計算、沒有手寫數字。
   - 確認評測專用的指令允許清單沒有放寬既有的提供者政策。
   - 以下兩項目前**尚未驗證**，要先查官方文件或實測：Claude Code 的 Elicitation hook 寫法，以及 codex 設定 MCP 伺服器的 `-c mcp_servers...` 參數。codex 若不支援 Elicitation，照實記錄為「無法取得確認」。
4. **第三方審查**：較大的變更用 codex 複審，修正後再進下一步。
5. **Ollama**
   - 安裝後拉 `qwen2.5:7b`；時間允許再加一個 8B 模型作對照。
   - 若 Ollama 跑在別台機器，該機器啟動前要設 `OLLAMA_HOST=0.0.0.0`，評測時加 `--ollama-url http://<IP>:11434`。
6. **Open WebUI**
   - 用 Docker 起 `ghcr.io/open-webui/open-webui:main`，在管理設定新增 MCP 伺服器（Streamable HTTP，網址同 `EVOSKILL_MCP_URL`；容器內要用 `host.docker.internal`）。
   - 實測五個工具能被呼叫，以及 L2 工單的確認流程。官方文件沒有提到 Elicitation，預期不支援，屆時工單會一律被拒絕。把結果照實寫進 README 與計劃書。
7. **預先註冊**：正式執行前，把題庫、評分規則與上表假設提交到 git；之後的修改都列為偏離。
8. **正式評測**
   - 客戶端 ollama、claude（sonnet）、codex，各配 `raw` 與 `structured`，每題 3 次；寫入題同意與拒絕各跑一次。
   - 用 `report` 產生信賴區間與配對比較，把摘要表寫進 README（`storage/` 不提交）。
9. **更新計劃書**：計劃書是 Claude Docs 文件，在原裝置的對話中建立。計劃書要以本專案的實際系統為主：MVTec LOCO、PatchCore＋DINOv2＋VLM、PostgreSQL＋pgvector。計劃書中每一項都要有對應的程式或數據；目前計劃書中與實際不符的地方：
   - 寫成 MVTec AD 與 SQLite。
   - 寫了「時程」一節，使用者已要求不寫。

## 規則（必須遵守）

- 不得印出或提交 `.env`。
- commit 訊息不加 Claude 標記或 Co-Authored-By。
- 不提交 `schemasAndProposol/`、`.claude/`、`.mcp.json`、`.agent-eye/`、`.agent-artifacts/`、`storage/`、`graphify-out/`、`.archify/`、`config/llm_selection.json`、根目錄的 `.docx` 與本機絕對路徑。
- 只用公開資料。
- 測試完關閉 Docker，不要執行 `docker compose down -v`。
- 文件用繁體中文（台灣用語）。
- 結果不論正負都照實報告。
