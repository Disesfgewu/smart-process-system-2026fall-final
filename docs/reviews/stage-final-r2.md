# Stage Final r2 獨立審查報告（唯讀）

## **審查結論：不通過**

前輪的 B1、B2、B3、B4、B6、B7（索引部分）及 Non-blocking #1–#3 都已確實修好。助理評測 A01–A40 沒有洩題，五個模型的分數都能從原始日誌逐筆重算出來。

不通過的原因有三項：
1. B5 只修了一部分。
2. 有一份證據檔被覆寫，文件卻寫「未改動」。
3. 視覺評測的分類設定是直接在評測集上挑出來的，文件沒有揭露。

本次只讀取檔案、做靜態計算，以及在記憶體內直接呼叫評分函式。沒有連線資料庫，沒有重跑 pytest，也沒有啟動瀏覽器或 GPU 推論。除了審查程序規定的計畫檔之外，沒有修改任何檔案。

---

## 一、阻斷項

### F1．B5 只修了一部分：「找某類」與「依範例找」兩種模式沒有做緊密裁切
- `sample_ops.py:61`、`model_activation.py:116`、`recompute_tight_samples.py:41`、`import_tless.py:124` 都已改用 `tight_crop_foreground`。
- 但 `backend/app/services/inspection.py:149` 寫的是 `if find_mode == "all":`，只有「找全部」這條路徑會緊密裁切。用 `class` 或 `example` 模式產生的偵測，特徵向量來自**沒有緊密裁切**的影像，之後會被拿來：
  - 和緊密裁切過的類別原型比對（`class` 模式的確認步驟，以及之後的 `classify_parts`）；
  - 在 `add_sample` 時直接複製成樣本向量（`sample_ops.py:76-78`）。然而保存下來的樣本圖是緊密裁切過的，之後一重算，同一個樣本的向量就會換成另一種尺度。
- 這正是前輪 B5 指出的那種「新增當下複製偵測向量、重算時改用另一種尺度的保存影像」，在這兩種模式下仍然存在。所以「全面統一」並未成立。

### F2．證據溯源：r4 的 pytest 封存檔被覆寫，文件卻寫「未改動」
- 前輪審查記錄的 `docs/evidence/stage-10-r4-pytest.txt` 是 SHA-256 `e6dbcf1b…`、102 筆 PASSED。
- 現在這個檔案是 `3899bda6…`，修改時間 2026-12-03 22:10:28，內容為 287 passed，其中有 **171 筆 `test_wp3_eval_unit.py`、9 筆 `test_wp3_runtime_unit.py`**。這些都是 r4 之後才新增的測試，所以檔案內容已不是 r4 當時的結果。
- 但下列文件仍寫「原始證據檔未改動」或「本次未重跑整合測試」：`docs/summary.md:113`、`docs/record.md:254`、`docs/record.md:271`、`docs/open-questions.md:40`、`docs/progress.md:31`。這和 SPEC 0.3／10.4 對證據忠實對應的要求衝突。
- 文件提到的「180 passed in 35.04s」隔離實跑，也沒有封存原始輸出。

### F3．分類設定是在評測集上挑選的，且未揭露（洩漏專章第 1 點詳述）

---

## 二、資料／答案洩漏稽核專章

### 1. 視覺評測 E1–E8

| 查核項 | 結果 |
|---|---|
| tune／report 場景互斥 | ✅ tune `[1,4,8,9,17]`；report 為其餘 15 個；交集為空；200 張的 `split` 標記全部和場景清單一致 |
| OWLv2 `0.24`、停用包含抑制、移除群組大框 | ✅ `det_score.py:93` 只用 tune F1 挑選。在 tune 上 group=True 的 0.8189 勝過 group=False 的 0.8096，最後選出 thr=0.24、contain=False、group=True；`eval_detectors.py:113` 同樣依 `tune_f1` 挑選 |
| 600 張單件測試與 576 張資料庫樣本 | ✅ 我自行重現 `evenly_spaced_pick`，得到 576 張樣本；與 600 張測試（480 已知＋120 未見）**完全重疊 0 張**，路徑也沒有重複 |
| 未見 6 類 `[2,8,18,22,28,30]` | ✅ 沒有出現在樣本中，也沒有建立類別 |
| 是否有訓練程式碼 | ✅ 找不到 `backward`、`optim`、`.train()`、`zero_grad`、`fit(` 等任何訓練寫法；視覺推論全部包在 `torch.inference_mode()` 內 |
| **分類設定的挑選方式** | ❌ **有洩漏**。`experiments/opt/cls_bench.py:159-178` 在**全部 600 張單件測試**與**全部 200 張場景**（`scene_crops()` 沒有依 split 過濾，含 report 150 張）上比較 64 組設定（裁切方式、分類器、骨幹）。時間順序：`cls_scores.json` 19:39 產出 → `classify.py` 19:56 改成 1-NN → SPEC 21:37 補寫「緊密裁切＋1-NN」。挑出的 tight＋1nn 組合，單件正確率 0.9771、場景 0.7006，原本 raw＋proto 只有 0.8938／0.4736。各組差距大且一致，挑選本身造成的虛高應該不大，但 E1–E4 的數字已不能算乾淨的保留集結果，文件也沒有說明 |

### 2. 助理評測 A01–A40

| 查核項 | 結果 |
|---|---|
| 題庫覆蓋 | ✅ 40 題和 SPEC 9.4.1 的 A01–A40 逐題對應，五類各 8 題；題號、題數有誤時載入器會直接拒絕（`eval_checks.py:16`） |
| 是否把答案傳給 LLM | ✅ `evaluation.py:96` 只把 `task_meta["prompt"]`、`image_id` 組進 `userPrompt`；`expected_tools`、`expected_outcome`、`check`、`fixture` 都沒有送進去。每題都新建 client，`recent_turns=[]` |
| 去洩題 | ✅ A22 只寫「送審建立新類別」，沒提 48 或併入；A04、A13 沒有提示遺漏；A33 沒有提示縮小；A40 沒有提示 3 次 |
| `prompts/*.md`、`skills/*.md` | ✅ 只有通用產品規則，沒有題號、類別 48 或工單答案；工具 schema 只用 `W-0002` 當格式範例 |
| 評分器的對抗案例（我在記憶體內實際執行） | ✅ 回答虛構 999999 → (T,F)；工單數量造假 → (T,F)；寫入遭拒卻說已成功 → (T,F)；重試成功卻說仍失敗 → (T,F)；該用 `propose_class` 卻呼叫 `add_sample` → (F,F)；離線時 `status="error"` → (F,F) |
| run 55／56／57 分數 | ✅ 從 `eval-40tasks-app.log` 的 200 筆 progress 逐筆重算：Haiku 38／36（95.0%／90.0%，平均 5266ms）、Sonnet 38／33（95.0%／82.5%，5895ms）、Gemini 27／23（67.5%／57.5%，7312ms），失敗題號與 JSON 完全一致 |
| Haiku／Sonnet 有沒有靠錯誤狀態拿到假分 | ✅ 兩個 run 的 80 題全部正常結束（`stop_reason='end'`），LLM 錯誤 0 次 |
| run 58／59 | ✅ Gemma 有 503／429，Qwen 共 40 次連線失敗；原始 JSON 的 17.5% 是舊評分漏洞造成，文件已揭露並校正為 0% |

### 3. 工程規範
✅ 160 個受限檔全部少於 300 行（最大 298）。✅ `vision/` 沒有引入 sqlalchemy、fastapi、db 或 services。✅ 前端 `i18n/` 以外零中文、零 inline style、`tokens.css` 以外零色碼。✅ 用金鑰格式掃描只命中測試用探針（`sk-ant-invalid…`、`nvapi-never-leak…`）。✅ `.gitignore` 確實排除 `.env`、`data/`、`logs/`、`emb_cache/`，並保留 `.env.example`。

---

## 三、建議改善項（Non-blocking）
1. `eval_checks.py` 在五模型評測跑完後（22:32）又改過一次，而且沒有留存當時的版本。已確認 Haiku／Sonnet 不受影響，但建議每次 run 都記錄評分器與題庫的 SHA-256。
2. Gemini run 57 的 **A14–A21 共 8 題是因 HTTP 429 失敗**（共 18 次 LLM 錯誤），文件沒有說明。67.5%／57.5% 不能直接當成模型能力。
3. A03、A11、A15 的 `check` 是空的，只核對工具順序和回答非空。`answer_any` 的關鍵字（遺漏、上限）和系統 Prompt 規定的用語相同，屬於產品規則，不算洩題，但評分偏寬，建議揭露。
4. 單件測試圖和最近的樣本取自同一段拍攝序列，視角差中位數約 15°、最小 3.9°，屬於同分布的近鄰視角；未見類 28、30 是依 SPEC 挑選「最獨特」的類別。這兩點會讓相關分數偏樂觀，建議揭露。
5. 「移除群組大框」的構想來自 T16 在 report 場景 000002 的失敗。最終仍以 tune F1 選定，可以接受，但建議揭露這段來源。
6. A07 會在提問後附上「昨天日期」，屬於合理的情境資訊，不是洩題。

---

## 四、已驗證項目摘要

| 項目 | 結果 |
|---|---|
| B1 跨工具停用防護 | ✅ `reports.py:180-181` 會在讀取工單之前先檢查；`expected_list.py:18-28` 對明傳工單和沿用既有工單兩種情況都會檢查；並有服務層與 MCP 兩層測試（`test_stage11_proposal.py:195,208`） |
| B2／B3 題庫與評分器 | ✅ 夾具使用真實 ID，並在 finally 中清理；`status=="error"` 會直接回傳 `(False,False)` |
| 評測結果彙總（Non-blocking #2） | ✅ `aggregate_task_types` 依五類分組累計，不再互相覆蓋 |
| B4 人工補登 | ✅ 後端回傳 `expected_counts`；面板只計入 `known`，並納入工單中被漏檢的類別、提供手動補登欄位 |
| B6 遺漏提醒 | ✅ 按「找出一樣的」後會更新 `matchedCount`，進而顯示「可能有遺漏，請人工複核」（`ChatPhotoCard.tsx:141`） |
| B7 r4 證據索引 | ✅ 327 行逐字吻合原檔，加上省略行數合計正好 2487 行，其中沒有任何 `/api/health`；T1–T21 共 31 個 request_id 全部是業務請求，行號範圍和原檔一致 |
| 證據 SHA-256 | ✅ `stage-10-r4-app.log`、`eval-40tasks-app.log`、`eval-40tasks-5models.json`、`eval-40tasks-summary.json`、`eval_results.json` 的實算值都和文件記載一致 |
| `tokens.css` 中文、E5 暗底保底、Prompt 組裝 | ✅ `tokens.css` 零中文；`eval_detectors.py:44` 已傳入 `fallback_single_dark_bg=False`；系統 Prompt 由 `load_system_prompt()` 依檔名順序動態讀取 `prompts/01–03`，程式中沒有寫死的系統 Prompt |

**要通過，至少需要：**
1. 讓 `class`／`example` 兩種模式也做緊密裁切（或在 `add_sample` 時一律從保存影像重新取特徵）。
2. 恢復或改名 r4 的 pytest 封存檔，並更正「未改動」的說法。
3. 改用只含 tune 的資料重新挑選分類設定，或在文件中明確揭露 E1–E4 受到評測集挑選的影響。
