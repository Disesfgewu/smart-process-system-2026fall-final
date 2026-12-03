請以獨立第三方審查者身分（嚴格只讀審查，絕不可修改任何檔案），針對 `/mnt/c/Users/martin/smart-process-system-2026fall-final` 執行 **最終複審（Stage Final r2）與資料／答案洩漏稽核**。

請逐一親自查核以下兩大主軸（直接用唯讀工具查驗原始碼、資料檔與證據，切勿輕信文件宣稱）：

### 主軸一：逐條核實前輪審查（`docs/reviews/stage-final.md`）全部 B1–B7 與 Non-blocking #1–#3 是否徹底解決
1. **B1（跨工具停用阻斷）**：查核 `backend/app/services/reports.py` 與 `backend/app/agent/mcp_server.py` 與測試，確認停用 `get_expected_list` 時，`classify_parts` 與 `generate_report`（含工單檢驗時）皆不可繞過。
2. **B2 & B3（完整 SPEC A01–A40 與嚴格評分器）**：查核 `backend/eval/tasks/default_tasks.json`（40 題完整對應 A01–A40）、`backend/app/services/eval_fixtures.py`（前置環境建置／還原）、`backend/app/services/eval_checks.py`（工具順序／參數／B3 四組對抗案例／`status == "error"` 立即回傳 `(False, False)`）、`backend/app/services/evaluation.py`（五類各 8 題彙總，不再覆蓋）。
3. **B4（點交人工確認與補登漏檢類別）**：查核 `backend/app/services/chat_inspections.py`（回傳 `expected_counts`）與 `frontend/src/components/InspectionConfirmPanel.tsx`（僅計 `known`、納入工單漏檢類別、提供手動補登類別欄位）。
4. **B5（樣本前處理尺度一致）**：查核 `backend/app/services/sample_ops.py`、`backend/app/services/model_activation.py`、`backend/scripts/recompute_tight_samples.py`、`backend/app/services/inspection.py` 是否全面統一使用 `tight_crop_foreground`。
5. **B6（「找出一樣的」遺漏提醒）**：查核 `frontend/src/components/ChatPhotoCard.tsx` 在「找出一樣的」路徑是否顯示「可能有遺漏，請人工複核」。
6. **B7（r4 證據索引與 40 題日誌封存）**：查核 `docs/test-report.md` r4 索引是否全部指向實際業務 `request_id`（非 `/api/health`）、327 行逐字節錄與省略行數是否吻合 `docs/evidence/stage-10-r4-app.log`、`docs/evidence/eval-40tasks-app.log` 與 `docs/evidence/eval-40tasks-5models.json` 是否封存且 SHA-256 一致。
7. **Non-blocking 與新架構**：查核 `frontend/src/styles/tokens.css` 零中文、`backend/scripts/eval_detectors.py` 停用暗底保底、`prompts/01_role_and_rules.md`..`03_tool_policy.md` 動態由 `backend/app/agent/prompt.py:load_system_prompt()` 組裝（零硬編碼系統 Prompt）。

### 主軸二：資料／答案洩漏與分數虛高專項稽核（使用者特別指定）
請嚴格檢查是否存在任何會造成分數虛高的設計或洩漏：
1. **視覺評測 E1–E8 防洩漏**：
   - `tune` 場景（5 個）與 `report` 場景（15 個）是否嚴格互斥？所有定位門檻（OWLv2 `0.24`）與後處理（停用低分包含抑制、保留群組大框）是否僅在 `tune` 決定？
   - 單件測試（600 張：480 已知 + 120 未見）與資料庫樣本（576 張）是否嚴格零重疊？未見 6 類 `[2, 8, 18, 22, 28, 30]` 是否完全未出現在資料庫樣本？
   - 是否完全無任何模型訓練程式碼（純推論）？
2. **助理評測 A01–A40 防洩題與防評分放水**：
   - 親自檢查 `backend/eval/tasks/default_tasks.json` 全部 40 題的 `prompt`、`backend/app/services/evaluation.py` 組裝給 LLM 的 `userPrompt`、以及 `prompts/*.md` 與 `backend/skills/*.md`：
     - 是否有將 `expected_tools`、`expected_outcome`、`check` 或正確類別／工單答案偷偷傳給 LLM？
     - 40 題使用者提問是否已移除洩題暗示（例如 A22 不可提及類別 48 或建議併入、A04/A13 不可提示遺漏、A33 不可提示過大縮小、A40 不可提示最多 3 次）？
     - `claude-haiku-5-5`（95.0% / 90.0%, `run_id=55`）、`claude-sonnet-5-5`（95.0% / 82.5%, `run_id=56`）、`gemini-3.5-flash-lite`（67.5% / 57.5%, `run_id=57`）以及 `gemma-4-31b-it`（503/429）、`qwen2.5:3b`（離線）的實測數據是否真實可信、無放水虛高？
3. **工程規範底線**：全部受限檔 `< 300` 行、`vision/` 零禁止依賴、前端 `i18n/` 外零中文／零 inline style／`tokens.css` 外零色碼、零密鑰外洩、`.gitignore` 排除 `.env`/`data/`/`logs/`/`experiments/opt/out/emb_cache/`。

請以繁體中文輸出結構化獨立審查報告，開頭明確給出：**`審查結論：通過`** 或 **`審查結論：不通過`**，並分列 **阻斷項（若有）**、**資料／答案洩漏稽核專章**、**建議改善項（Non-blocking）** 與 **已驗證項目摘要**。
