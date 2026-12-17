你是獨立審查員（只讀不改），依 `實驗用 Prompt SPEC：零件檢驗助理第一版.md` 第 12 節對「第 9 步：模型設定（複審 r3）」進行獨立複查。不可修改任何專案檔案；不得寫入正式 `logs/`、`data/`、`frontend/dist/` 或污染資料庫（若要跑 pytest / vite build，請將 `LOG_DIR=/tmp/rev9r3_logs`、vite `--outDir /tmp/rev9r3_dist`）。

請先讀取 `docs/reviews/stage-9-r2.md`，重點逐一驗證其中列出的 **3 項新不通過（N1、N2、N3）與小問題**是否全部徹底修復：

1. **N1（中斷收尾後部分評測不得當成完整成績）**：
   - 檢查 `backend/app/services/evaluation.py`（`get_model_evaluation_service`）、`backend/app/services/model_listing.py`（`list_models_service` 內 `eval_done_ids`）、`frontend/src/api/models.ts`、`i18n/models.ts`、`components/ModelEvalPanel.tsx`。
   - 確認：僅 completed_tasks >= total_tasks 且 finished_at 不為空時 `evaluated=True` 與計算 `metrics`；部分完成的已結束評測（如 `1/5`）回傳 `evaluated=False, incomplete=True, metrics=None`，列表亦不標為已評測，前端顯示「上次評測中途結束（僅完成 X / Y 題）」且指標為「—」。
2. **N2（全套 pytest 前後對資料庫零異動，加上測試補強）**：
   - 檢查 `backend/tests/conftest.py` 與 `backend/tests/test_stage9_models_eval.py`（全檔機密掃描、回滾交易內驗證範圍清理保留並行假檢驗與假候選、`finalize_stale_eval_runs` 及 N1 部分評測）。
   - 在 **前後各拍一次 PostgreSQL 唯讀快照（`tool_call`、`approval`、`eval_run`、`eval_result`、`inspection`、`candidate`、`model` 與 `model_md5`、`provider_credential` 與 `cred_md5`）** 下執行完整測試：
     `mkdir -p /tmp/rev9r3_logs && LOG_DIR=/tmp/rev9r3_logs PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=backend backend/.venv/bin/python -m pytest -p no:cacheprovider backend/tests/ -v`
     並比對 `diff` 結果，確認 **100% 完全相同**，且 41 passed 全部通過。
3. **N3（`.env` 金鑰優先序、`REC-021` 與 `REC-022` 誠實正確性、`saved_at` 更新）**：
   - 檢查 `backend/app/config.py`（`_read_dotenv_map`、`model_post_init`、`secret_values`）與 `backend/app/services/credentials.py`（更換金鑰更新 `saved_at`）。
   - 檢查資料庫中 `provider_credential('nvidia')` 解密後是否與專案 `.env` 的 `NVIDIA_API_KEY` **一致**（不再被 shell 環境變數覆蓋）。
   - 核對 `docs/record.md` 的 `REC-021` 第 7 點（183 行）與第 9 點及 `REC-022`、`docs/test-report.md` 9.7 節與實況相符。
4. **基本品質與安全複核**：
   - 執行 `./frontend/node_modules/.bin/tsc --noEmit -p frontend/tsconfig.json` 與 `npm --prefix frontend exec vite build -- frontend --outDir /tmp/rev9r3_dist --emptyOutDir`。
   - 確認 `backend/app/**/*.py`、`backend/tests/**/*.py`、`frontend/src/**/*.{ts,tsx,css}` 全部 `< 300` 行。
   - 計算 `docs/evidence/stage-9-r3-app.log` 與 `logs/app.log` 的 `sha256sum`，並對 `docs/test-report.md` 9.7 節 2 段 `sed -n` 片段逐字 `diff` 核對；對日誌、文件與資料庫作全數機密（含 `.env` 各金鑰、shell 環境 `NVIDIA_API_KEY`、資料庫密文與明文）掃描（0 命中）。

請輸出繁體中文報告，對每個檢查項目明確標示「通過」、「不通過」或「無法驗證」，並附上真實依據。
