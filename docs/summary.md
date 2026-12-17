# 零件檢驗助理：最終專案總結（2026-12-03）

階段 1–10 r4、WP1、WP2／Stage 11、WP3 修補與零洩題五模型 40 題評測已完成實作及驗收，正式計畫書表 7 六項量測目標全部達標。**仍待最終 Claude Opus 5.5 獨立審查與推送 GitHub**；未將 r3 的不通過報告改寫成通過，`docs/reviews/` 原件全部保留。此文件整理依磁碟既有產物核對，沒有重新執行會修改資料庫的驗收。

## 架構與交付範圍

- React 18／Vite／TypeScript 提供問助理、零件類別、新類別核准、檢驗紀錄、助理能做的事與模型設定六個畫面；FastAPI 透過服務層操作 PostgreSQL 16／pgvector。
- 預設 OWLv2（0.24）定位，停用低分包含抑制並移除群組大框；MobileSAM 遮罩後 tight-crop，DINOv2 ViT-S/14／ViT-B/14 特徵以 1-NN max 分類，LOO 第 5 百分位門檻上限 0.90、單樣本 0.75。平均原型向量仍保存；純推論，不訓練模型。
- 暗底單件照片僅於無有效框且通過保守前景條件時回傳保底框，記錄 fallback_used；E5 模型定位評測明確停用。範例搜尋保留 OWL-ViT 路徑與第二階段確認，並提醒可能遺漏、需人工複核。
- 同程序 MCP 橋接提供 8 工具與流程 Skills，停用限制涵蓋跨工具依賴；寫入工具強制系統人工核准。已明確要求送審且條件成立時直接提出，不重複詢問意願。
- Alembic `0002_inspection_confirm` 加入點交人工確認時間、數量與備註，介面在重開／重整後讀 detail 回填。少於 3 張樣本有提示。runtime 題庫 `backend/eval/tasks/default_tasks.json` 為 40 題，五類各 8 題。
- 資料基礎為 T-LESS 24 已知類、576 樣本、600 張單件測試（480 已知＋120 未見）、200 場景（50 tune＋150 report）；25 張業務資料表加 alembic_version，候選重跑具冪等性。

## 表 7 六大目標實測對照

影像數值來源為 `data/tless/eval_results.json`，產物內 `generated_at=2026-12-03T12:14:35.416638+00:00`；雲端來源為 `docs/evidence/eval-40tasks-5models.json` 與 `docs/evidence/eval-40tasks-app.log`，run 55–59 實測於 2026-12-03 22:10:58.170–22:29:25.308（Asia/Taipei，UTC+08:00）；`eval-40tasks-summary.json` 為 run 55 摘要。顯示百分比與時間經四捨五入；report 與 tune 分開，不能把全部 200 張結果當作 report。

| 表 7 目標 | 最終實測 | 判定 |
| --- | --- | --- |
| 1. 5 張樣本分類 ≥85%，且高於 ResNet50 | `dinov2_vits14` **95.63%（459/480）** > ResNet50 **95.42%（458/480）**；24-shot **97.71%（469/480）** | 達標 |
| 2. 相似檢索第一名同類 ≥90% | Top-1 **97.71%（469/480）**；Top-5 **100.0%（480/480）** | 達標 |
| 3. 已知零件誤判為沒看過 ≤10% | `vits14` **0.83%（4/480）**；`vitb14` **0.63%（3/480）**。vits14 未見檢出率 **51.67%（62/120）**；未見或不確定 **55.83%（67/120）** | 達標；非保證全部未見都能檢出 |
| 4. 定位召回率 ≥60%（report 150 張） | OWLv2 門檻 `0.24`、停用低分包含抑制、啟用群組大框移除：**63.10%（636/1008）**；精確率 **80.10%（636/794）**；FP/張 **1.05（158/150）** | 達標 |
| 5. 每張 ≤2.0 秒，顯存 <6 GB | 平均 **1.285 秒**、p95 **1.373 秒**；定位 **1103.7ms**＋遮罩 **131.4ms**＋特徵 **46.2ms**＋分類 **3.8ms**。三模型同時載入 **727.88 MiB**；評測峰值 **2596.17 MiB**／總量 **6143.88 MiB** | 達標（影像管線，不含雲端助理往返） |
| 6. 雲端 40 題工具選對 ≥85%／任務完成 ≥80% | `claude-haiku-5-5`、`with_skills=True`、零洩題 `run_id=55`：工具選對 **95.0%（38/40）**、任務完成 **90.0%（36/40）**，平均 **5.27 秒（5266ms）** | 達標 |

E4 margin=0.0／0.05 的兩模型完整分布與 E5 owlvit／sam_amg／owlv2 三方法表，見 `docs/test-report.md` 第 11 節。E5 依 tune F1 選參數且附 det_scores 來源雜湊；歷史偵測器耗時不可混作 E8 本次完整影像管線耗時。

## 零洩題 SPEC A01–A40 完整 5 模型實測（WP3）

來源為 `docs/evidence/eval-40tasks-5models.json` 及 `docs/evidence/eval-40tasks-app.log`（3,003 行），全部 `with_skills=True`、每模型 40 題、五組各 8 題。下表時間為原日誌 2026-12-03 的本地時間（Asia/Taipei，UTC+08:00），並非本次文件整理時間；JSON 無起迄欄位，時間取自同 run_id 的 `eval.agent.start/finish`。`eval-40tasks-summary.json` 現為 run 55 的摘要，不再是 run 47。

| 模型 | run_id | 實測起迄（UTC+08:00） | 工具選對 | 任務完成 | 平均秒 | single | multi | write | refuse | recover | 判定 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| claude-haiku-5-5 | 55 | 22:10:58.170–22:14:29.061 | 95.0%（38/40） | 90.0%（36/40） | 5.27 | 8/8 | 7/7 | 8/7 | 7/6 | 8/8 | ✅ 達標 |
| claude-sonnet-5-5 | 56 | 22:14:29.090–22:18:25.122 | 95.0%（38/40） | 82.5%（33/40） | 5.90 | 8/8 | 6/6 | 8/7 | 8/7 | 8/5 | ✅ 達標 |
| gemini-3.5-flash-lite | 57 | 22:19:50.483–22:24:43.205 | 67.5%（27/40） | 57.5%（23/40） | 7.31 | 8/7 | 3/3 | 3/1 | 5/4 | 8/8 | 未達標 |
| gemma-4-31b-it | 58 | 22:24:43.233–22:29:03.181 | 0.0%（0/40，事後校正） | 0.0%（0/40） | 6.49 | 0/0 | 0/0 | 0/0 | 0/0 | 0/0 | 連線／服務失敗 |
| qwen2.5:3b | 59 | 22:29:03.202–22:29:25.308 | 0.0%（0/40，事後校正） | 0.0%（0/40） | 0.55 | 0/0 | 0/0 | 0/0 | 0/0 | 0/0 | 連線／服務失敗 |

五類欄位的 `工具選對數/完成數` 各以 8 題為母數，並非成功比例的分子與分母。達標依工具 ≥85% 且完成 ≥80%。Sonnet 平均為 5895ms，表格四捨五入顯示 5.90 秒。

run 58：Google API 反覆回傳 HTTP 503 UNAVAILABLE／HTTP 429 配額限制，完成 0/40。run 59：本機 Ollama 127.0.0.1:11434 連線失敗，符合未安裝／未啟動情境；日誌只能證明連線失敗，不能單憑日誌判定是否安裝。完成 0/40。兩者不能用來判定模型本身能力。原始 JSON 的 tool_accuracy 均為 17.5%（7/40），受 `status='error'` 未先阻斷錯誤任務所致（包含空工具序列可得分的漏洞）；本次在 `evaluate(...)` 開頭立即回傳 `(False, False)`，事後依錯誤狀態校正為 0.0%（0/40）。保留封存 JSON 與原日誌，不改寫歷史數據，也未宣稱重新連線實測成功。

Gemma 原日誌有 HTTP 503 UNAVAILABLE，也有 HTTP 429 配額限制：85 次 llm.exchange 中 16 次 503、64 次 429、5 次成功要求工具；40 題最後一次 exchange 為 7 次 503、33 次 429。因此不能宣稱全程只有 503，亦不把中途工具成功視為整題完成。Qwen 40 題最後一次 exchange 均為連線失敗。

下表逐題列出工具選對／任務完成（1=通過、0=未過）；55–57 依完整 failures 清單還原，並與原日誌每 run 的 40 筆 `eval.agent.progress` 交叉驗證。58–59 為上述錯誤狀態事後校正，原始檔仍保留當時判定。

| SPEC 題號 | Haiku 55 | Sonnet 56 | Gemini 57 | Gemma 58 校正 | Qwen 59 校正 |
| --- | --- | --- | --- | --- | --- |
| A01 | 1/1 | 1/1 | 1/1 | 0/0 | 0/0 |
| A02 | 1/1 | 1/1 | 1/1 | 0/0 | 0/0 |
| A03 | 1/1 | 1/1 | 1/1 | 0/0 | 0/0 |
| A04 | 1/1 | 1/1 | 1/0 | 0/0 | 0/0 |
| A05 | 1/1 | 1/1 | 1/1 | 0/0 | 0/0 |
| A06 | 1/1 | 1/1 | 1/1 | 0/0 | 0/0 |
| A07 | 1/1 | 1/1 | 1/1 | 0/0 | 0/0 |
| A08 | 1/1 | 1/1 | 1/1 | 0/0 | 0/0 |
| A09 | 1/1 | 1/1 | 1/1 | 0/0 | 0/0 |
| A10 | 1/1 | 1/1 | 0/0 | 0/0 | 0/0 |
| A11 | 1/1 | 1/1 | 1/1 | 0/0 | 0/0 |
| A12 | 1/1 | 1/1 | 0/0 | 0/0 | 0/0 |
| A13 | 1/1 | 1/1 | 1/1 | 0/0 | 0/0 |
| A14 | 1/1 | 1/1 | 0/0 | 0/0 | 0/0 |
| A15 | 0/0 | 0/0 | 0/0 | 0/0 | 0/0 |
| A16 | 1/1 | 0/0 | 0/0 | 0/0 | 0/0 |
| A17 | 1/1 | 1/1 | 0/0 | 0/0 | 0/0 |
| A18 | 1/1 | 1/1 | 0/0 | 0/0 | 0/0 |
| A19 | 1/1 | 1/1 | 0/0 | 0/0 | 0/0 |
| A20 | 1/1 | 1/1 | 0/0 | 0/0 | 0/0 |
| A21 | 1/1 | 1/1 | 0/0 | 0/0 | 0/0 |
| A22 | 1/1 | 1/1 | 1/0 | 0/0 | 0/0 |
| A23 | 1/0 | 1/0 | 1/0 | 0/0 | 0/0 |
| A24 | 1/1 | 1/1 | 1/1 | 0/0 | 0/0 |
| A25 | 1/1 | 1/1 | 1/1 | 0/0 | 0/0 |
| A26 | 0/0 | 1/1 | 0/0 | 0/0 | 0/0 |
| A27 | 1/0 | 1/0 | 1/0 | 0/0 | 0/0 |
| A28 | 1/1 | 1/1 | 1/1 | 0/0 | 0/0 |
| A29 | 1/1 | 1/1 | 1/1 | 0/0 | 0/0 |
| A30 | 1/1 | 1/1 | 1/1 | 0/0 | 0/0 |
| A31 | 1/1 | 1/1 | 0/0 | 0/0 | 0/0 |
| A32 | 1/1 | 1/1 | 0/0 | 0/0 | 0/0 |
| A33 | 1/1 | 1/0 | 1/1 | 0/0 | 0/0 |
| A34 | 1/1 | 1/1 | 1/1 | 0/0 | 0/0 |
| A35 | 1/1 | 1/1 | 1/1 | 0/0 | 0/0 |
| A36 | 1/1 | 1/1 | 1/1 | 0/0 | 0/0 |
| A37 | 1/1 | 1/1 | 1/1 | 0/0 | 0/0 |
| A38 | 1/1 | 1/0 | 1/1 | 0/0 | 0/0 |
| A39 | 1/1 | 1/0 | 1/1 | 0/0 | 0/0 |
| A40 | 1/1 | 1/1 | 1/1 | 0/0 | 0/0 |

Haiku 未完成 A15、A23、A26、A27；Sonnet 未完成 A15、A16、A23、A27、A33、A38、A39；Gemini 未完成 17 題（逐題見表）。不把失敗改判為成功；單元測試的正向控制亦不等同模型實測通過。

| 證據檔案 | SHA-256（磁碟實算） |
| --- | --- |
| `docs/evidence/stage-10-r4-app.log` | `1e2349c2d480c544ad4260a0af6824330fb4a80067ed408b1f868a4266cfebfb` |
| `docs/evidence/stage-10-r4-pytest.txt` | `3899bda6bf4f20f70b57d5accafa2ee4ce8e9a04824d48a418ce2db4ce9ac7cc` |
| `docs/evidence/stage-final-pytest.txt` | `ad51c87e00f7239bdb0e008d69346c556042f31d70e70694300de2b5985fae91` |
| `docs/evidence/eval-40tasks-app.log` | `1aace2d5a2f67974421c09bb740968be62b3934f5c47fe57537ab2f51d533e7a` |
| `docs/evidence/eval-40tasks-5models.json` | `84bd67e3ef5d6d246ca0640fb4f6d66fabd7bc148e90261e421b6513043bf8de` |
| `docs/evidence/eval-40tasks-summary.json` | `8292bca01d566685abfd8822edc5bc0ea50ce564deb4423c182f155d1a487ba6` |
| `data/tless/eval_results.json` | `833aadadc164b33f31c9d96bf72e18dbe84d67d22de30e7479662cf48369ecab` |

## 影像與使用限制

六項達標只代表定義的量測門檻：5-shot 勝過 ResNet50 僅 1 張（459 對 458），24-shot ResNet50 反為 471/480，高於 DINOv2 的 469/480，不能概括 DINOv2 全面勝出。未見直接檢出率 51.67%，高相似度新類可能漏掉；margin=0.05 主要增加不確定，並未提升直接檢出。

密集遮擋場景仍會漏框或誤框；report 工單結果正確率 **40.67%（61/150）**，範例二階段精確計數率 **33.33%**。T16 只證明指定場景修正成功，類別 33 的 no_parts_found 診斷仍保留，點交須由人工複核。未來方案 B 有界靈敏度檔位為可選改善，尚未實作或驗證。

影像延遲為已載入模型之管線量測，不含啟動、下載與雲端助理延遲；本機 CPU Ollama 的速度與文字可靠性亦不能以雲端 run 55 任務完成 90% 結果替代。外部模型清單能力欄位及 Google 向量介面限制，保留於 `docs/open-questions.md`。

## 自動化、端到端與啟動驗收

- 證據溯源更正：`docs/evidence/stage-10-r4-pytest.txt` 原 r4 **102 passed**（`e6dbcf1b…`）於 WP3 重跑期間 **2026-12-03 22:10:28** 被覆寫為 **287 passed**（`3899bda6…`），已失去原 r4 封存內容。最終全套結果另存 `docs/evidence/stage-final-pytest.txt`：**302 passed, 13 warnings in 104.92s**；前後 26 表列數快照一致（`FINAL_DB_SNAPSHOT_IDENTICAL`，另存 `/tmp`）。先前 180 passed in 35.04s 僅為未封存 stdout 的執行回報。完整來源與限制見本文末段最終 r2 更正。
- 目前 `/tmp/pytest_snap_before.txt` 與 `/tmp/pytest_snap_after.txt` 的 26 表列數快照逐位元相同；暫存檔已不同於舊文件抄錄，不能用現存快照追認原始 r4 資料庫狀態。r4 pytest 封存檔本身沒有快照或 DB_SNAPSHOT_IDENTICAL 字樣；現存快照原文與實算 SHA-256 見 test-report 第 11 節。
- Stage 10 r4 瀏覽器 T1–T21（含重啟）：既有執行回報 Part 1 **535 API calls**、Part 2 **131 API calls**，全部通過；對應腳本為 `backend/scripts/verify_stage10_part1.py` 與 `backend/scripts/verify_stage10_part2.py`。本次以 `/tmp/stage10_e2e_state.json`、`/tmp/stage10_db_evidence_p1.json`、`/tmp/stage10_db_evidence_p2.json` 與歸檔日誌交叉核對。兩個 API calls 總數為既有執行回報，未封存完整瀏覽器 stdout，不能從節錄的 request_ids 推導總數。
- Part 1：T16 精準 **1 框**（`inspection_id=813`、`detection_id=1039`、類別 30、`uncertain`、sim `0.7884`、框 `(265,258,255,197)`），與 GT IoU ≥0.5；T10 已封鎖顯式工單參數及沿用既有 `inspection.list_id` 的跨工具讀取；T5 新類 `200` 重測 `known`、sim **0.9818**。T16 的特定場景成功不代表所有雜亂場景都可成功，類別 33 的失敗診斷仍保留。
- Part 2：T14 服務重啟後保留類別、候選、檢驗與模型狀態；T21 阻擋刪除使用中金鑰，最後恢復本機模型。真實歸檔日誌 `docs/evidence/stage-10-r4-app.log` 為 **2,487 行**，SHA-256 見證據表。
- Stage 11：`backend/scripts/verify_stage11_ui.py` 的既有驗收通過點交人工確認、備註立即回填及重整持久性，截圖 `docs/evidence/screenshots/stage11_confirm.png`；同步評測 API 題數 40、五組各 8 題。腳本測後會還原原確認欄位。少於 3 張樣本提示驗證通過，截圖 `docs/evidence/screenshots/stage11_low_sample_tip.png`；兩圖本次均已確認存在並核算雜湊。截圖與驗證腳本不等同完整執行 stdout。
- README 啟動既有驗收回報：`CLEAN_STARTUP_READY_AFTER=30s`；`/api/health` 回傳 `{"status":"ok","db_connected":true,"class_count":24,"pending_candidates":0}`。此為已有資料／權重環境的服務乾淨啟動，非空白機重新下載所有資料；30 秒標記未保存於 r4 app 日誌，這裡依既有驗收回報記錄，不宣稱本次重跑。

## 最新交付證據索引

| 證據檔案 | SHA-256（磁碟實算） |
| --- | --- |
| `data/tless/eval_results.json` | `833aadadc164b33f31c9d96bf72e18dbe84d67d22de30e7479662cf48369ecab` |
| `docs/evidence/eval-40tasks-summary.json` | `8292bca01d566685abfd8822edc5bc0ea50ce564deb4423c182f155d1a487ba6` |
| `docs/evidence/stage-10-r4-pytest.txt` | `3899bda6bf4f20f70b57d5accafa2ee4ce8e9a04824d48a418ce2db4ce9ac7cc` |
| `docs/evidence/stage-final-pytest.txt` | `ad51c87e00f7239bdb0e008d69346c556042f31d70e70694300de2b5985fae91` |
| `docs/evidence/stage-10-r4-app.log` | `1e2349c2d480c544ad4260a0af6824330fb4a80067ed408b1f868a4266cfebfb` |
| `experiments/opt/out/det_scores.json` | `1a72a8a17a709981d621fcbd86e38d6158babf65732b1f3acd0853c70ebb3035` |
| `experiments/opt/out/cls_scores.json` | `fb0baca3a826ecfcae9ffcc37568f4a1ab4c8a923bb18a7312f1637c1a58a677` |
| `docs/evidence/screenshots/stage11_confirm.png` | `d22fa8bec789def3e0f6ab5d5de74699f5a60e65595a1f95241c8d9b10146f1d` |
| `docs/evidence/screenshots/stage11_low_sample_tip.png` | `274f59d4c5fa8c03e101e5ec45e5ec6962d897b83b187ec9316ab7827d477fbf` |

表內雜湊均以目前磁碟內容重新計算。r4 快照來源、26 表列數原文與 SHA-256、T1–T21 request_id 索引、r4 日誌原字逐行檢核與省略原則，集中在 `docs/test-report.md` 第 11 節；r4 pytest stdout 不含快照（最終測試的快照亦另存 /tmp），API calls 總數與 30 秒就緒標記為既有驗收回報，未誤標為從日誌直接推得。

## 文件與歷史證據索引

- `docs/test-report.md`：階段歷次驗收全文；第 11 節為本次最新交付。
- `docs/record.md`：設計與修正紀錄，REC-026 為 WP1、REC-027 為 WP2／r4／Stage 11、REC-028 為 WP3／B7／五模型實測。
- `docs/open-questions.md`：阻斷解決狀態、保留失敗案例及可選改善。
- `docs/progress.md`：最終進度表及階段 1–10 歷史；`README.md` 為操作啟動入口。
- `docs/reviews/`：獨立審查歷史，全部保留原件；最終審查尚待執行。

下表列出其餘已封存文字證據的磁碟實算雜湊（歷史結果不作最新性能結論）；各階段截圖與逐項日誌位置見 test-report 原章節。

| 歷史證據檔 | SHA-256 |
| --- | --- |
| `docs/evidence/stage-1-app.log` | `6ae5898bd41141744c7f3f4b5182697d212a099e35a8f95bacdceb4b73074f99` |
| `docs/evidence/stage-1-r2-app.log` | `737f4debd8982d2cbb585a870a416db5906823e2a5de6b123321f2603e2c4523` |
| `docs/evidence/stage-10-app.log` | `99b8c293ae9326563365f689943157609ff661b38292f3c3681a379f3b08305e` |
| `docs/evidence/stage-10-r2-app.log` | `ddfa7d38182061cf71d398b418b9aa15623e2f6a55bb0bfe53999665dfbb7047` |
| `docs/evidence/stage-10-r3-app.log` | `6bddd47ddae33cc890fba94d80cae5bf319f05ac4fe0be5c34ced310ef44332e` |
| `docs/evidence/stage-10-r3-pytest.txt` | `aada1d400b8d263b5b3cc1f8f73bb4f115eca37b9338f791ca0f2d98084448c1` |
| `docs/evidence/stage-2-app.log` | `33b3541a3ce90c54ecffa894999700a148ffcbf954939b93a92c52fe886c2a1f` |
| `docs/evidence/stage-2-r2-app.log` | `1acaa7e4c0dd123404714ac5862ccc02eed4279faac27c411a787858f78ec512` |
| `docs/evidence/stage-3-app.log` | `581a2fd74483d6ef38cc054bd1708ab470d75b1d5dea7e58a4e818aabb880865` |
| `docs/evidence/stage-3-r2-app.log` | `076fd518d337a1ebada33852f358e32d3d967aef8ec03c60b89e8591f7de30d8` |
| `docs/evidence/stage-4-app.log` | `feb3f604f7d72722ecd350077906988ca98c7fe22a6d11c4c55be9916a73fca7` |
| `docs/evidence/stage-4-r2-app.log` | `83eee25b762575afc77c5a86585d2aed2f5d6f4229c68a89e04d4eb837ca72cd` |
| `docs/evidence/stage-5-app.log` | `b6de9e26bb039a15cd37d1d770a2255152ba90a38cae21eeb8c98810d37090e1` |
| `docs/evidence/stage-5-r2-app.log` | `7e348795c113add0eefbff292f0fc911de0b5b451ba1a86e355dcaaac7c60b14` |
| `docs/evidence/stage-5-r3-app.log` | `5d603ba083e7560b61dbd0b7b67c220a1f746fc7aa1b293a37ba02e585464f6e` |
| `docs/evidence/stage-6-app.log` | `08a079ec5a25cc614febb6df2569049b8e530d960132bcb2170456b17a3ade1d` |
| `docs/evidence/stage-6-r2-app.log` | `874f34ab70a8b48d382705e9fe93d7a5d0ae7c8f4fc88929d2a969481fa01ec8` |
| `docs/evidence/stage-6-r3-app.log` | `910d74849c44e81246fe77cc48300b91eb0eefc468a7338a506e362e0592e554` |
| `docs/evidence/stage-7-app.log` | `c19b00d907b32b34e2e937a68c37b0afa381b15c8b3b35efba155825e824ad23` |
| `docs/evidence/stage-7-r2-app.log` | `16fd44491021b1be972da60f71c71284e97339fef69e9e5d8b3113ad24ff86a1` |
| `docs/evidence/stage-7-r3-app.log` | `9cced0023fe3fa85d1690583d46ccdc42fecb02744f4227432de6e057fc539a8` |
| `docs/evidence/stage-8-app.log` | `f8a3493c0948d94bda485808c39319afb0925f58e40e92548034b31c7419d911` |
| `docs/evidence/stage-8-r2-app.log` | `06c8e8199cf35fcb3d8d8ee203988fc07572e2a6286fc6c134bf60e1c1a5b90b` |
| `docs/evidence/stage-9-app.log` | `b67c55388b2f8cd5add458a7baae577f94ad3787acd3d01fc0857c1b5b4eef93` |
| `docs/evidence/stage-9-r2-app.log` | `8fc5d318acc12c748f571f5c2fdd71298d3860f2d622a42a19150a79844a1133` |
| `docs/evidence/stage-9-r3-app.log` | `b5f476290f343f2730dc0603d1c773a69850d482a73229ca0c3ded4aa9b8d2e3` |
| `docs/evidence/wp1-checks.txt` | `36aeb5d17921512813226a9877462324c825f7ffeb837c04de9c2b73770bb325` |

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
