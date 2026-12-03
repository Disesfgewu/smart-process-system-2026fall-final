請以獨立第三方審查者身分（嚴格只讀審查，不可修改檔案），全面審查本專案 `/mnt/c/Users/martin/smart-process-system-2026fall-final` 是否已完整達成：
1. 原規格書 `實驗用 Prompt SPEC：零件檢驗助理第一版.md`（包含 0.3 完成條件與 Stage 10 r3 遺留的兩個阻斷項 #1 T16 群組大框多計、#5 `classify_parts` 省略 `expected_list_code` 繼承 `inspection.list_id` 繞過已停用 `get_expected_list`）；
2. 正式期末專題計畫書 `P76154278_陳羿錦_期末專題計畫書 (2).pdf`（表 7 六大目標、OWLv2 預設 0.24 停用低分包含抑制＋群組大框移除、前景緊密裁切 + 1-NN + 1-NN LOO、點交人工確認／更正與時間戳、少於 3 張樣本介面提示、範本搜尋「可能有遺漏」提醒、40 題完整助理評測題庫與實跑結果）。

請你親自查核（用唯讀工具檢視檔案、核對 SHA-256、檢查行數與規則，不要輕信文件宣稱）：
1. **Stage 10 r3 阻斷項修復查核**：
   - `backend/app/services/expected_list.py`、`backend/app/agent/mcp_server.py`、`backend/tests/test_stage10_delete.py`（確認停用 `get_expected_list` 時，無論明傳或省略 `expected_list_code` 繼承 `inspection.list_id` 皆阻斷；`assign_unseen_to_candidate` 重跑不觸發 `UniqueViolation`）。
   - `backend/app/vision/locate.py`、`backend/app/vision/foreground.py`、`backend/scripts/verify_stage10_part1.py`（確認 T16 消除群組大框多計、恰回 1 框與 GT IoU >= 0.5；暗底單件退回在 E5 明確停用且保留空白圖 `no_parts_found`）。
2. **WP1 核心視覺升級與表 7 數據核實**：
   - 核對 `backend/app/vision/{registry.py, locate.py, embed.py, classify.py, foreground.py}`、`backend/app/services/{inspection.py, inspection_classify.py, vision_db.py, model_activation.py}`、`backend/scripts/recompute_tight_samples.py` 與 `data/tless/eval_results.json`（5-shot 95.63% > ResNet50 95.42%、Top-1 97.71%、已知誤判未見 0.83%、report 150 張定位召回 63.10%／精確率 80.10%、總耗時 1.285s / p95 1.373s、三模型顯存 727.88 MiB／峰值 2596.17 MiB）。
   - 確認絕無任何模型訓練程式碼。
3. **WP2 正式計畫書補齊功能核實**：
   - Alembic 遷移 `backend/app/db/migrations/versions/0002_inspection_confirm.py`、`backend/app/services/inspection_confirm.py`、`backend/app/api/inspections.py`、`frontend/src/components/InspectionConfirmPanel.tsx`、`frontend/src/pages/InspectionsPage.tsx`、`frontend/src/components/ChatPhotoCard.tsx`、`frontend/src/components/ClassDetailCard.tsx`（少於 3 張提示）、`backend/app/agent/prompt.py`（範本搜尋「可能有遺漏」與寫入核准卡規則）。
   - `backend/eval/tasks/default_tasks.json`（40 題：5 類 × 8 題）、`backend/app/services/eval_tasks.py`（冪等 40 題同步與 5 類判定）、`docs/evidence/eval-40tasks-summary.json`（`claude-haiku-5-5`, `run_id=47`, 36/40 = 90.0% / 90.0% 及 4 題未過誠實分析）。
4. **工程規範與證據完整性核實**：
   - 全部 `backend/app/`、`backend/scripts/`、`backend/tests/`、以及 `frontend/src/` 下之 `.py`、`.ts`、`.tsx`、`.css` 檔案均嚴格 `< 300` 行。
   - `backend/app/vision/` 絕不引入 `app.db`、`app.api`、`app.services`。
   - `frontend/src/`（`i18n/` 外）零繁體中文、零 inline `style=`、`tokens.css` 外零十六進位色碼。
   - `docs/test-report.md`、`docs/summary.md`、`docs/progress.md`、`docs/record.md`、`docs/open-questions.md`、`README.md` 與真實證據檔（`stage-10-r4-pytest.txt` 102 passed、`stage-10-r4-app.log` 2487 行、`eval-40tasks-summary.json`、`stage11_confirm.png`、`stage11_low_sample_tip.png`）一致、SHA-256 吻合、無密鑰外洩、`.gitignore` 排除 `.env`/`data/`/`logs/`/`experiments/opt/out/emb_cache/`。

請以繁體中文輸出結構化獨立審查報告，開頭明確給出結論：**`審查結論：通過`** 或 **`審查結論：不通過`**，並清楚分類列出 **阻斷項（Blocking，若有）**、**建議改善項（Non-blocking）** 與 **已驗證項目清單**。
