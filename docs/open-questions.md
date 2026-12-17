# 未決事項與規格差異紀錄（Open Questions）

## 最終狀態更新（2026-12-03；Stage 10 r4／Stage 11）

本節更新目前狀態；下方 OQ 舊段落保留為問題發現時的歷史紀錄。實測來源、生成時間及雜湊統一見 `docs/test-report.md` 第 11 節與 `docs/summary.md`。

| 問題／阻斷項 | 目前狀態 | 解決依據及邊界 |
| --- | --- | --- |
| T16 群組大框造成多計（OQ-026／r3 Blocking #1） | **已解決** | r4 類別 30 精準 1 框、IoU ≥0.5；保留類別 33 未召回的診斷，不宣稱通用場景召回保證 |
| T10 跨工具讀取工單（r3 Blocking #5） | **已解決** | 傳入參數與沿用既有 inspection.list_id 都檢查 get_expected_list 啟用狀態；r4 自動化與瀏覽器驗收 |
| assign_unseen_to_candidate 重複分類冪等性 | **已解決** | 已存在關聯直接回傳，不重複新增、向量累加或寫入日誌；r4 pytest 通過 |
| 正式計畫書 SPEC A01–A40 評測 | **實測完成，限制保留** | 零洩題 run 55 工具 38/40、完成 36/40；run 56 工具 38/40、完成 33/40，均達標；run 57 未達標，58／59 外部服務失敗。run 47 舊題庫無法支持指定題庫結論 |
| 點交人工確認與備註持久性 | **已解決** | migration 0002_inspection_confirm、確認 API／面板回填與 Stage 11 截圖 |
| OQ-025 裁切尺度、LOO 過緊與暗底單件漏檢 | **已處理（保留泛化限制）** | tight-crop 一致前處理、1-NN／LOO 上限 0.90、暗底前景保底；E5 禁用保底以維持模型比較公平 |
| 最終獨立審查與 GitHub 推送 | **待執行** | 尚不能宣稱最終審查通過或已推送；原審查報告全部保留 |

仍保留的可選改善與限制：

- Task 7 的題庫期待 `list_classes`，超出 MCP 8 工具；未來可選擇調整題庫或正式擴充工具，這次不改判定。
- Tasks 18、24 高相似度未見物被判 known；Task 20 實際 uncertain，皆沒有候選可送審。未見直接檢出率只有 51.67%，不應只引用 0.83% 已知誤判率而隱藏漏檢。
- 未來可選「方案 B 有界靈敏度檔位」；需重新以 tune 選參數並在 report 驗證，明確界定誤判、不確定、漏檢及耗時範圍。未實作、未驗證，不列為交付阻斷或既有功能。
- E4 margin=0.05 增加不確定樣本，未提升這次未見直接檢出率；保留 margin=0.0 預設與兩組完整對照。
- 雜亂場景定位／精確計數仍有限；report 工單結果正確率 40.67%（61/150），範例二階段精確計數 33.33%。需人工確認，不能由表 7 六項達標推論全自動點交可靠。

本文件依 SPEC 第 0.1 條、第 11.2 節與第 12.6 節，記錄實作過程中發現與 SPEC 不符、未明確定義或環境差異之處，以及所採用的預設做法。

---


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


## OQ-001：SPEC 檔案路徑名稱差異
- **現象**：部分流程指示寫「`docs/SPEC.md`」，但專案根目錄實際檔案為 `實驗用 Prompt SPEC：零件檢驗助理第一版.md`，前端示意稿為 `零件檢驗助理 前端示意稿.html`。
- **預設做法**：全程以專案根目錄的 `實驗用 Prompt SPEC：零件檢驗助理第一版.md` 為唯一規格來源，不自行改動或複製覆寫規格原檔。

## OQ-002：資料庫「22 張表」與雙影像特徵模型「25 張實體表」之對照
- **現象**：SPEC 第 4 節總結「共 22 張表：19 張一般資料表，以及每個影像特徵模型一組的 3 張向量資料表」，同時第 4.6 節定義小型（`_vits14`，384 維）與中型（`_vitb14`，768 維）兩個模型各有獨立一組 3 張表，且切換模型時保留舊組。
- **預設做法**：資料庫實際建立 19 張一般表 + `_vits14` 3 張向量表 + `_vitb14` 3 張向量表 = **25 張實體資料表**（外加 Alembic 版本紀錄表 `alembic_version`），完整保留雙模型切換能力與歷史向量。

## OQ-003：`disesfgewu-agent` v1.7.0 套件安裝來源
- **現象**：SPEC 第 2 節寫套件名 `disesfgewuAgent`（`agent-client-template` v1.7.0）。實測該套件並未上架 PyPI（HTTP 404），GitHub repo `Disesfgewu/agent-client-template` 最新 tag 為 `v1.5.0`，而 `main` 分支之 `pyproject.toml` 套件名為 `disesfgewu-agent`、版本為 `1.7.0`（匯入模組名稱為 `disesfgewuAgent`）。
- **預設做法**：於 `backend/requirements.txt` 直接從 `git+https://github.com/Disesfgewu/agent-client-template.git@86c45dc689640c70b8a89e4f70751f8d29a8ad6d` 固定 commit 安裝 `disesfgewu-agent==1.7.0`，並於後續實作前完整閱讀其 README 與原始碼。

## OQ-004：本機預設服務埠號與獨立 Docker Volume
- **現象**：開發機上已有其他無關專案容器佔用 `8000`、`55432`、`55440`、`55932`、`55933` 等埠，且 Docker 中存在舊名稱 `smart-process-system-2026fall-final_pgdata` 磁碟區。
- **預設做法**：依使用者同意，將本專案固定於不衝突的 `28401`（後端）、`28402`（前端）、`28432`（PostgreSQL），並於 `docker-compose.yml` 使用專屬 volume `part_inspector_pgdata` 以免動到既有舊磁碟區資料。

## OQ-005：SPEC 第 7 節未列出之健康檢查端點 `/api/health` 與輪詢過濾
- **現象**：SPEC 第 8.3 節要求左側選單下方顯示「資料最後更新時間」與待核准數量標籤、且 SPEC 3.3 規則 7 規定「前端為了更新畫面而定期呼叫的路徑不逐筆記錄」，但第 7 節 API 表未明列健康檢查／狀態輪詢路徑。
- **預設做法**：新增 `GET /api/health` 回傳真實資料庫連線狀態、`class_count`、`pending_candidates` 與伺服器時間 `updated_at`；一般呼叫照常寫入日誌，前端背景定期輪詢時帶 `?poll=1` 跳過逐筆日誌以避免洗掉關鍵紀錄。

## OQ-006：自動化測試與開發資料庫／日誌檔共用策略
- **現象**：SPEC 尚未規定單元/整合測試應另建獨立測試資料庫或獨立日誌檔；目前 `pytest`（包含 `TestClient(app)`）連線至 `.env` 所指之資料庫並附加寫入 `logs/app.log`。
- **預設做法**：維持 `pytest` 使用真實 PostgreSQL + pgvector 驗證遷移、索引與端點整合，確保階段 1–3 不寫入假業務資料；後續階段若有寫入測試資料之用例，皆使用交易回滾或於測試前/後清理測試紀錄，並以明確 `request_id` 區分測試與實機紀錄。

## OQ-007：資料庫 ORM 模型依 300 行上限拆分為子模組套件
- **現象**：單一檔案定義 25 個資料表 ORM 模型達 515 行，超過 SPEC 3.2 規則 7「單一檔案超過約 300 行時拆開」。
- **預設做法**：將 `backend/app/db/models.py` 拆分為 `backend/app/db/models/` 套件（`base.py`, `catalog.py`, `inspection.py`, `agent.py`, `eval_models.py`, `vectors.py`, `__init__.py`），每個檔案皆在 130 行以內，並維持 `from app.db.models import ...` 向後相容。

## OQ-008：前端樣式依職責與 300 行上限拆分為多個樣式檔
- **現象**：SPEC 3.1 目錄結構僅列出 `frontend/src/styles/tokens.css`（設計規範變數），但本專案不使用 UI 元件庫，需要全域基礎樣式、版面與共用元件樣式；若全放 `tokens.css` 會超過 300 行且混入非變數規則。
- **預設做法**：維持 `frontend/src/styles/tokens.css` 僅放 `:root` 設計規範變數（74 行），並將共用樣式拆分為 `base.css`（59 行）、`layout.css`（213 行）、`components.css`（119 行），全部色碼與設計尺寸皆引用 `tokens.css` 變數。

## OQ-009：T-LESS 壓縮檔目錄結構與視角規則確認
- **現象**：
  1. `tless_base.zip` 解壓後落在 `data/tless/tless/`（含 `camera_primesense.json`、`dataset_info.md`、`test_targets_bop18.json`、`test_targets_bop19.json`），並非直接平鋪在 `data/tless/`。
  2. `tless_test_primesense_bop19.zip` 解壓後目錄名為 `data/tless/test_primesense/`（含 `000001`～`000020` 共 20 個場景），每個場景皆完整包含 `scene_camera.json`、`scene_gt.json`、`scene_gt_info.json`、`rgb/`、`depth/`、`mask/`、`mask_visib/`，每場景 50 張 `720×540` 影像，且同一場景 50 幀出現的物件組合完全相同。
  3. `train_primesense/` 30 個零件中，28 個為 1,296 張（`mode=0` 為零件正放拍攝 648 張 + `mode=1` 為零件翻面後拍攝 648 張），物件 19 與 20 為 648 張（全為 `mode=0` 648 張）；影像皆為 `400×400`。
  4. SPEC 5.4 未明寫單一樣本類別的門檻預設值（留一法需至少 2 張樣本）。
- **預設做法**：匯入程式以 `data/tless/train_primesense/`、`data/tless/test_primesense/` 與 `data/tless/tless/` 實際路徑讀取；一律篩選 `scene_camera.json` 中 `mode=0` 之 648 個上半球視角均勻抽樣；單一樣本類別暫定預設門檻 `0.75`。

## OQ-010：T-LESS 匯入之未見類別挑選結果與資料庫流水號
- **現象**：
  1. 依 SPEC 11.2 預設做法，以 `dinov2_vits14` 計算 30 種零件特徵相似度後，在固定 `{2, 8, 18, 22}` 之外選出與其餘 29 類最高餘弦相似度最低的兩類：`28`（`0.692191`）與 `30`（`0.728704`），合為 6 種未見類別 `[2, 8, 18, 22, 28, 30]`。
  2. `test_primesense/` 各場景的 `scene_gt.json` 幀編號並非從 `'0'` 開始（例如場景 1 起點為 `'1'`、場景 2 為 `'3'`、場景 3 為 `'5'`）。初次匯入曾因硬編 `'0'` 發生 `KeyError` 並交易回滾，導致 PostgreSQL 自動遞增序號依 SPEC 4.1「不重設序號」保留前進，正式寫入的 24 類 `class_id` 為 `25～48`、`expected_list.list_id` 為 `2～21`。
- **預設做法**：遵守 SPEC 4.1 不重設主鍵序號，畫面與工單一律以資料庫實際發放之 `class_id`（25～48）與 `expected_list.code`（`W-0001`～`W-0020`）為準。

## OQ-011：工單比對不確定優先順序與場景標註可見比例
- **現象**：
  1. SPEC 5.7 定義有不確定零件為 `undetermined`、有沒看過零件為 `mismatch`，未明寫兩者同時出現時的優先順序。
  2. `test_primesense/` 每個場景的 `scene_gt.json` 包含該場景所有擺放物件（部分實例可能有遮擋、`visib_fract` 較低）。
- **預設做法**：工單比對只要出現 `uncertain` 零件一律先判 `undetermined`（遵守 SPEC 5.7「不可在不確定時回報相符」）；工單統計採用 `scene_gt.json` 全部實例，第 3 步評測時會另外留意遮擋率對召回的影響。

## OQ-012：`mobile_sam` Python 套件安裝與依賴衝突預防
- **現象**：階段 2 僅下載 `mobile_sam.pt` 權重，但 `mobile_sam` 套件本身並非 PyPI 套件；直接從 GitHub 安裝若不限制依賴可能觸發升級既有鎖定之 `torch==2.5.1+cu121`、`numpy<2` 或 `timm==1.0.11`。
- **預設做法**：於 `backend/.venv` 以 `uv pip install --no-deps` 安裝 `ChaoningZhang/MobileSAM` 固定 commit `f706ad9c4eb7f219c00d9050e46328518ffb65d2`（見 `backend/requirements.txt`），實測與 `timm==1.0.11` 及 `torch==2.5.1+cu121` 相容載入並正常運作。

## OQ-013：SPEC 9.3 監督式比較模型與少樣本測試母體定義
- **現象**：SPEC 9.3 要求「換成一個以標註資料預訓練的現成模型取特徵，其餘完全相同」，未指定模型架構；此外「少樣本分類（測 600 張單一零件影像）」母體包含 480 張已知類測試圖與 120 張未見類測試圖。
- **預設做法**：監督式基準線選用 `torchvision` ImageNet 預訓練 `resnet50`（`ResNet50_Weights.DEFAULT`，移除分類頭僅取 2048 維推論特徵），在完全相同 224×224 黑底補齊與餘弦原型流程下比較；少樣本閉集分類正確率報告 480 張已知測試圖（`1/3/5/10/24-shot`），並將 120 張未見測試圖與 LOO 門檻檢出結果分列於「新類別發現」指標中。

## OQ-014：範例找零件（`find_mode="example"` / `"class"`）階段門檻預設值
- **現象**：SPEC 5.1 與 5.4 未規定 OWL-ViT `image_guided_detection` 第一階段分數門檻及範例找零件第二階段 DINOv2 確認門檻之確切數字。
- **預設做法**：經針對場景 2 進行 `0.3`～`0.7` 門檻試跑確認直到門檻 `0.7` 仍保留全部 4 個候選框、即各候選分數皆 `>= 0.7`（見證據日誌 `docs/evidence/stage-3-app.log` 第 1004–1008 行），暫定第一階段預設門檻 `0.6`、`example` 模式第二階段預設門檻 `0.75`（`class` 模式沿用資料庫 `class_prototype.threshold - 0.05`），並於 `eval_results.json` 完整報告單階段與兩階段之準確率／多找／漏找數據。

## OQ-015：場景工單比對基準率與階段 3 整合測試資料庫行為
- **現象**：
  1. 200 張場景真值包含 140 張含未見零件（`mismatch`，70%）與 60 張全為已知零件（`match`，30%）；因 OWL-ViT 場景召回約 28–37%，系統常漏檢零件而判為 `mismatch` 或 `undetermined`，總正確率為 49.50%（低於永遠猜 `mismatch` 的 70.00% 基準線；全場僅預測 3 次 `match`，即至多 3/60）。
  2. `test_stage3_vision.py` 的整合測試連線真實資料庫與 `data/` 並於 `finally` 清除測試列，依 `OQ-006` 保留主鍵序號且清除刪除本身不另寫入 `logs/app.log`。
- **預設做法**：於 `docs/test-report.md` 明確揭露 70.00% 基準率與總計僅 3 次 `match` 預測之事實，作為真實評測與後續 SPEC 檢討依據；整合測試維持僅在清理階段刪除自己產生的暫存列，不觸及 `stage3-direct-demo` 或匯入資料。

## OQ-016：階段 4 唯讀端點規則（混淆門檻、查詢期間、CSV 報表與樣本刪除順序）
- **現象**：
  1. SPEC 7.3 未定義「容易混淆的組合」之具體餘弦相似度門檻；依 SPEC 8.5 與 `page_2.html` 呈現需具體數值篩選與長條。
  2. SPEC 7.5 與 8.7 定義期間切換為「今天、本週、本月」，同時 `generate_report` 工具支援「起訖日期」；未明寫報表檔案格式（CSV vs 其他）與字元編碼。
  3. SPEC 7.3 列出 `DELETE /api/samples/{id}`，但 SPEC 11.1 將階段 4 定義為「兩個只讀取的畫面」並將「刪除功能」排於階段 10。
- **預設做法**：
  1. `CONFUSION_PAIR_THRESHOLD` 暫定為 `0.85`（`>= 0.90` 顯示「很像」、`0.85..0.90` 顯示「外觀相近」）；使用目前啟用中影像特徵模型的 `class_prototype`，彙總與詳情共用同一門檻以確保數字一致（目前 24 類共計 16 對混淆組合）。
  2. 「今天」採伺服器當地日曆日 `00:00` 至現在，「本週」為含今日共 7 天、「本月」為含今日共 30 天，同時支援 `start_date`/`end_date`（`YYYY-MM-DD`）；為遵守 SPEC 3.2 規則 2，清單 API 回傳純結構化 `details` 由前端 `zh-TW.ts` 組字，而下載檔案屬終端人員開啟之離線報表產物，由 `reports.py` 產出 UTF-8 with BOM（`utf-8-sig`）CSV 檔（`format_csv_summary`）存於 `data/reports/` 以便 Excel 直接檢視。
  3. 嚴格遵守 SPEC 11.1 步驟順序，階段 4 僅提供樣本選取檢視，`DELETE /api/samples/{id}` 及其確認刪除流程留待階段 10 實作並測試。

## OQ-017：`disesfgewuAgent` v1.7.0 `MCPServer` 與規格需求之實作差異
- **現象**：閱讀 `disesfgewuAgent/mcp.py` 與 `tools.py` 原始碼後發現三項與 SPEC 6.1–6.2 實作細節差異：
  1. `MCPServer._call("tools/list")` 預設回傳註冊表內全部工具，無法依資料庫 `tool_setting.enabled` 動態過濾已停用工具。
  2. `schema_from_function()` 使用 `typing.Union` 檢查可選型別，遇 Python 3.11 PEP 604 `X | None` 時不產生 JSON Schema 型別且若傳入 `null` 會被 `validate_input()` 拒收；此外 `MCPServer.ToolBox` 設為 `maxRetries=0` 且無內建 `tool_call` / `approval` 寫入機制。
  3. `MCPServer.serveStdio()` 在啟動後才將 `sys.stdout` 導向 `sys.stderr`，若本專案 `applog.setup_logging()` 在之前建立 `StreamHandler(sys.stdout)`，日誌輸出會混入 MCP stdio 管道。
- **預設做法**：依 SPEC 11.2「以套件的 README 與原始碼為準，記錄差異」，於 `PartInspectorMCPServer` 覆寫 `_call("tools/list")` 即時查詢 `tool_setting.enabled` 過濾清單，於 `tool_schemas.py` 明確提供支援 `["<type>", "null"]` 的 JSON Schema，由 `mcp_runner.py` 統一自動寫入 `tool_call` 與處理停用／重試上限／核准等待，並在 `__main__` stdio 入口先將 `sys.stdout` 重導為 `sys.stderr` 再傳入原始 `raw_stdout` 給 `serveStdio()`。


## OQ-018：同程序 MCP 橋接（InProcessMCPBridge）與 `AgentClient(onApprove=None)` 設計選擇
- **現象**：`disesfgewuAgent` 同時提供跨行程 `MCPClient(command=...)` 與直接接收 `Tool` 清單之 `AgentClient(tools=...)`。在單機 6GB VRAM 環境下，若每次對話建立 stdio 子行程連線，子行程會在獨立記憶體空間重新載入 OWL-ViT + MobileSAM + DINOv2（約 721–742 MiB VRAM）且無法共享 FastAPI 事件迴圈內的 `ToolExecutionContext` 即時 SSE 回呼與 `asyncio.Event` 核准等待器；此外 `AgentClient._approve` 為同步介面，無法非同步等待前端 `/api/approvals/{id}/approve` 請求。
- **預設做法**：採「同程序 JSON-RPC 橋接」（`InProcessMCPBridge`）呼叫共用的 `PartInspectorMCPServer.handle()`（仍走完整 `initialize`、`tools/list` 動態過濾停用工具與 `tools/call` 管道），寫入型工具保持 `effect=IRREVERSIBLE`（禁止自動重試），並設 `onApprove=None`，將人工核准與等待 10 分鐘逾時完全交由 `mcp_runner.execute_write_tool` 與 `services/approval.py` 透過非同步 `asyncio.Event` 與 SSE `approval_required` / `approval_resolved` 處理。

## OQ-019：本機 Ollama CPU 推論延遲與階段 6 預設本機模型選擇（`qwen2.5:3b`）
- **現象**：本機環境因 NVIDIA 驅動版本（560.94 < Ollama CUDA 需求）使 Ollama 以純 CPU 模式執行（符合 SPEC 2 與環境設定「Ollama 不佔 GPU，在 CPU 執行」之現況）。實測同一工單查詢任務（`請幫我查詢工單 W-0002 需要哪些零件。`，透過 `AgentClient` + 8 個工具）：
  - `qwen2.5:7b`（4.4 GiB 權重載入與推理）於純 CPU 環境超過 `120s` 請求逾時仍未完成單輪迴圈；
  - `qwen2.5:3b` 在 `42.78s` 內完成原生工具呼叫（`get_expected_list(code='W-0002')`）並以白話繁體中文正確回覆；
  - `qwen2.5:1.5b` 在 `23.12s` 內完成，但文字輸出混用「第 1 番」等非標準繁中用語。
- **預設做法**：階段 6 將 `.env` 與 `backend/app/config.py` 的預設本機 Ollama 模型改為 `qwen2.5:3b`（`qwen2.5:7b`、`qwen2.5:1.5b` 等已安裝模型仍可透過第 9 步「模型設定」自由切換比較與評測）。


## OQ-020：階段 6 未掛載流程 Skill 時本機 3B 模型偶發幻覺與報告揭露（SPEC 6.4、6.5、9.3）
- **現象**：在第 6 步實機瀏覽器測試（未安裝第 8 步流程 Skill、採用純 CPU 本機 `qwen2.5:3b`，最新複審 r3 日誌見 `docs/evidence/stage-6-r3-app.log`）中觀察到三項模型行為偏差：
  1. Turn 1 使用者上傳場景照並要求比對工單 `W-0002` 時，`qwen2.5:3b` 僅呼叫 `locate_parts`（r3 `call_id=399`、`inspection_id=132`）後即停止，未續呼 `classify_parts` 即在回覆文字中自行臆測「類別 25…相符」，而畫面照片區與比對卡片皆忠實顯示「不確定的零件／需再確認／?」。
  2. Turn 2 瀏覽器拒絕 `candidate_id=42` 送審後，工具已回報 `使用者拒絕了這項修改資料的動作`，但 `qwen2.5:3b` 文字仍自相矛盾寫出「無法進行。請告知使用者，我們已經將待審候選件候選編號 42 建立成新類別」，資料庫維持未新增類別。
  3. Turn 3 點擊「核准建立」完成建立「類別 76」（`call_id=401`、`approval_id=77`）後，`qwen2.5:3b` 誤寫「相似度達到了我們設定的門檻 0.75」（實際單張候選核准未經過 0.75 門檻篩選；較早 r2 執行於類別 `72` 亦曾誤寫「尚未完成審核」）。
- **預設做法**：依 SPEC 0.1、6.4 與 9.3 原則如實記錄於 `docs/test-report.md` 與本檔，不竄改結果；系統畫面與結構化卡片一律以資料庫／工具真實結果為準（不採用模型文字覆蓋狀態），第 8 步掛載 `scene-inspection.md` 與 `add-class.md` 流程 Skill，並於第 9 步切換更強雲端／對照模型完成定量評測。


## OQ-021：階段 7「全部」分頁標籤是否顯示數字（SPEC 8.6 vs 示意稿 `page_3.html`）
- **現象**：SPEC 第 8.6 節表格記載「狀態分頁：待核准、已建立、未建立、全部，各自顯示數量」，而前端示意稿 `page_3.html` 第 581 行渲染邏輯中僅前三個狀態分頁附帶數量，「全部」分頁僅顯示 `全部`（不附帶數字）。
- **預設做法**：遵循 SPEC 第 8 節「以下的顏色、尺寸與畫面結構已定案」與示意稿視覺規格，實作採前三個分頁顯示各自數量、「全部」不顯示數字，並於本檔及第 7 步審查報告（`docs/reviews/stage-7.md`）如實記錄。

## OQ-022：三家服務的模型清單與工具呼叫能力（階段 9，SPEC 7.8、11.2）
- **現象**：Anthropic `GET /v1/models`（header `x-api-key`）回傳含 `capabilities`；Google `GET /v1beta/models`（header `x-goog-api-key`）與 NVIDIA `GET /v1/models`（Bearer）清單皆不回報工具呼叫能力。
- **預設做法**：Google、NVIDIA 的 `supports_tools` 留空，畫面標「未確認」；Anthropic 僅在 `capabilities.server_tools.supported` 為布林時填值。Google 以 `supportedGenerationMethods` 分對話與文字向量；NVIDIA 以名稱關鍵字排除非對話模型（此為啟發式，可能誤分，已於畫面保留「重新讀取」）。
- **依據**：實測三個真實端點（階段 9 日誌 `service.models.refresh_provider`）。

## OQ-023：disesfgewuAgent 的 Google endpointUrl（階段 9，SPEC 11.2）
- **現象**：套件 `build_google` 會自行組出 `{endpointUrl}/v1beta/models/{modelName}:generateContent`，原先 `chat_models.py` 傳入完整路徑會變成重複路徑。
- **處置**：改傳基底網址 `https://generativelanguage.googleapis.com`（以套件原始碼為準，SPEC 11.2「套件實際用法與規格不同」）。gemini-3.5-flash-lite 評測 5/5 完成可佐證。

## OQ-024：Google 無法作為文字比對來源（階段 9，SPEC 11.2）
- **現象**：套件 `skillLoader` 對 embeddings 固定帶 NVIDIA 專用參數 `input_type`、`truncate`；Google OpenAI 相容介面回 HTTP 400（`Unknown name "input_type"`）。
- **處置**：畫面將 Google 標為不可用並說明原因（後端回傳結構化代碼 `incompatible_embedding_api`，由前端 `i18n/models.ts` 顯示繁中說明）；NVIDIA 為預設且實測可用；本機來源僅在 Ollama 偵測到向量模型時可用（複審 r2 已啟動 `~/.local/ollama/bin/ollama serve` 實測 `POST /api/local/models/refresh` 回傳 `200 OK`，偵測到 5 個對話模型、0 個本機向量模型，符合 `no_local_embedding_model` 行為）。
- **建議修改 SPEC**：7.8、8.9 補註各服務向量介面參數不一致。

## OQ-025（已處理；限制見最終狀態）：單張小物件裁切尺度落差、白背景外低比值未檢出與重複候選 LOO 門檻過緊（階段 10，SPEC 5.2、5.3、9.2）
- **現象**：
  1. T-LESS `train_primesense` 未裁切樣本影像為 400×400（如物件 01 僅佔畫面約 4%），而推論階段 `crop_masked_part` 會依 MobileSAM 遮罩緊密裁切並放大填框，導致 DINOv2 表徵產生顯著尺度落差（`000001/rgb/000000.png` 相似度僅 `0.544 < 0.7753` 而被判為未見零件；物件 29 佔比較大則穩判類別 48 `0.686`）。
  2. OWL-ViT `threshold=0.1` 對部分黑背景孤立零件幀（如 `000007/rgb/000000.png`、`000008/rgb/000000.png`）偶發 `raw_count=0`（`no_parts_found`）。
  3. 同一未見零件照片若連續送檢兩次被分群為同一候選（2 張高度相似裁圖），核准後 `compute_class_prototype` 的 LOO 第 5 百分位會產出接近 `~1.0` 的極高門檻；同一零件相鄰視角（`000002/rgb/000001.png`，cosine `0.988`）再上傳時雖為最高參考類別，仍會落入 `uncertain` 區間，直到刪除重複樣本剩 1 張並重算回預設 `0.75`（T18）。
- **建議修改 SPEC**：
  - SPEC 5.2／9.2：`import_tless.py` 匯入單一零件樣本時宜與推論一致先依遮罩或前景邊界裁切再填正方，以消除訓練與現場裁切尺度差異。
  - SPEC 5.3：單一置中黑背景零件當 OWL-ViT `raw_count=0` 時可評估是否補前景連通域保底，並將新類別 LOO 門檻計算納入去重／上限夾限（如上限 `0.90`）以免重複樣本把門檻鎖死。
- **複審 r2／r3 已處理項目（階段 10 r3）**：
  - 針對第 3 項已於 `backend/app/vision/classify.py` 實作 `MAX_LOO_THRESHOLD = 0.90` 上限夾限；r3 重測 `T5` 時類別 `171` 的兩張重複截圖門檻穩定夾限於 `0.9000`，相鄰視角 `000002/rgb/000001.png` 成功辨識為 `decision='known'`（`detection_id=826`, `sim=0.9877`）。
  - 針對第 1 項 T1 文書筆誤亦修正為明確標記 `obj 29 -> 類別 48`。

## OQ-026（T16 r4 阻斷已解決；歷史失敗保留）：T16 範例尋物（`find_mode='class'`）於多物件場景 `000006` 類別 33 未命中之實證紀錄（階段 10 r3，SPEC 5.1、5.2、5.4）
- **現象**：
  1. 於多物件雜亂場景 `data/tless/test_primesense/000006/rgb/000002.png` 指定類別 `33` 執行 `locate_parts(find_mode='class', class_id=33)`（r3 日誌 `request_id=7955f66d`）時，加入樣本前景裁切並過濾面積 `>= 0.85` 整圖退化提議框後，OWL-ViT `image_guided_detection` 未產生有效零件候選框，因此如實回傳 `no_parts_found`。
  2. 同流程於包含類別 30 的場景 `data/tless/test_primesense/000002/rgb/000003.png` 執行 `locate_parts(find_mode='class', class_id=30)`（`request_id=5c832858`，`inspection_id=660`）時，成功過濾掉整圖框並緊密定位 `3` 個候選（`confirm_threshold=0.634125`，分數 `[0.759198, 0.644423, 0.805086]`，2 個判 `known`、1 個重疊零件較高風險框判 `uncertain`），完全保留於 `[vision.locate.confirm]` 日誌與資料庫。
- **預設做法**：保留真實輸出，不降低 `0.6` 提議框門檻或強迫猜測類別；於報告與 `stage-10-r3-app.log` 如實並陳類別 33 失敗（`no_parts_found`）與類別 30 成功（`kept_count=3`）兩筆可重現證據。
- **建議修改 SPEC**：SPEC 5.1／5.3 可補充「`find_mode='class'` 範例圖宜先去除純黑背景邊界再送入 OWL-ViT 範例查詢、排除幾乎涵蓋整張影像的退化提議框，並記錄 `[vision.locate.confirm]` 確認相似度供稽核」；對於高度雜亂場景單一模型未召回之類別（如場景 `000006` 類別 33），建議改由 `find_mode='all'` 搭配 `classify_parts` 作為兜底提示。

### 本次收尾驗證

`backend/scripts/verify_final_evidence.py` 為唯讀檢核，不載入設定或開啟 .env；執行方式：`python3 backend/scripts/verify_final_evidence.py --review-baseline /tmp/stage-final-r2-review-baseline.json`。baseline 為本次開始修改前擷取的 reviews 全目錄檔名與 SHA-256 清單；可檢出新增、刪除及內容變動，不把未追蹤檔的 git diff 當作零異動證明。

本輪以唯讀核驗腳本重新確認 r4 327 行引用逐字相同、省略行數合計 2,487 行、五份文件 SHA-256 與實檔對應、200 筆逐題結果與原日誌一致（run 58–59 另列校正值），並檢查 Python 檔 <300 行、已知金鑰格式與程序環境金鑰零命中、reviews 全目錄與修改前 baseline 相同。實際計數見本輪核驗輸出；舊 `docs/evidence/final-evidence-check.txt` 保留歷史內容，不代表本輪結果。密鑰掃描不讀取 .env，也不宣稱涵蓋任意未知格式。

證據溯源更正：`docs/evidence/stage-10-r4-pytest.txt` 原 r4 **102 passed**（`e6dbcf1b…`）於 WP3 重跑期間 **2026-12-03 22:10:28** 被覆寫為 **287 passed**（`3899bda6…`），已失去原 r4 封存內容。最終全套結果另存 `docs/evidence/stage-final-pytest.txt`：**302 passed, 13 warnings in 104.92s**；前後 26 表列數快照一致（`FINAL_DB_SNAPSHOT_IDENTICAL`，另存 `/tmp`）。先前 180 passed in 35.04s 僅為未封存 stdout 的執行回報。完整來源與限制見本文末段最終 r2 更正。

## 最終 r2 更正與限制揭露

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
