**審查結論：不通過**

Stage 10 r3 指定的兩個阻斷項已修正，但本專案仍未完整達成規格書與正式計畫書：主要缺口為跨工具停用防護、指定 40 題題庫與評分有效性、人工更正功能，以及驗收證據的對應完整性。

本次全程唯讀，未修改任何檔案。已直接閱讀 SPEC、15 頁 PDF、相關實作與證據，重新計算 SHA-256、行數及評測加總，並以原始函式搭配記憶體替身驗證部分行為。資料庫唯讀連線失敗；未執行會寫入資料庫、影像或日誌的完整 pytest、瀏覽器驗收及安裝流程。

## 阻斷項（Blocking）

### B1．報告工具仍可繞過已停用的工單功能

`classify_parts` 的指定漏洞已補上，但防護未涵蓋 `generate_report`：

- MCP 執行器只檢查 `generate_report` 本身是否啟用。
- [reports.py:178](/mnt/c/Users/martin/smart-process-system-2026fall-final/backend/app/services/reports.py:178) 呼叫 `fetch_context_maps`。
- [reports_helpers.py:78](/mnt/c/Users/martin/smart-process-system-2026fall-final/backend/app/services/reports_helpers.py:78) 直接讀取 `ExpectedList`、`ExpectedItem`，沒有檢查 `get_expected_list`。

本次以原始報告函式、記憶體資料與記憶體 CSV 重現：工單工具設為停用，仍成功產生含「W-0007、類別 30 少 2 個」的報告。

這違反 SPEC 7.6 的跨工具依賴阻斷規則，也是指定題庫 A29 應驗證的情境。

### B2．實際題庫不是 SPEC 明訂的 A01–A40

[規格書第 9.4.1 節](/mnt/c/Users/martin/smart-process-system-2026fall-final/實驗用%20Prompt%20SPEC：零件檢驗助理第一版.md:925) 明確規定具體 40 題，並要求實際載入器及資料檔涵蓋全部情境。

目前 JSON 雖然確實為五類各八題，但主要內容是：

| 類型 | 實際內容 |
|---|---|
| single | 六題查工單、一題不存在的 `list_classes`、一題定位 |
| multi | 八題相同工具組合的場景／工單比對 |
| write | 八題定位、分類、提出新類別 |
| refuse | 八題未附照片 |
| recover | 八題同一張超大照片的縮小重試 |

缺少指定的範例查詢、相似檢索、補樣本、停用依賴、索取金鑰、小框、空白圖、不存在樣本、重算中、連續失敗上限等情境。

因此，**「40 筆、五類各八筆」已達成；「完整指定題庫」未達成**。run 47 不能視為指定 A01–A40 的實跑結果。

### B3．評測器無法證明任務完成率

[evaluate_task_outcome:109](/mnt/c/Users/martin/smart-process-system-2026fall-final/backend/app/services/eval_tasks.py:109) 未核對 `expected_outcome`、工具參數、實際數量及人工確認狀態，多種類型只要求工具成功與回答非空。

本次直接執行原始函式，得到以下錯誤判定：

| 輸入情況 | 評測結果 |
|---|---|
| 查工單成功，回答虛構「需要 999999 個」 | 工具正確、任務完成 |
| 寫入遭拒，回答「已成功建立新類別」 | 工具正確、任務完成 |
| 定位重試成功，回答「仍然失敗」 | 工具正確、任務完成 |
| 題目要求 `propose_class`，實際呼叫遭拒的 `add_sample` | 工具正確、任務完成 |

此外，多工具順序僅檢查定位先於分類，沒有完整核對題目指定順序。表 7 的 **90% 任務完成率目前只能視為現有評分器的輸出**。

### B4．人工更正介面無法補登完全漏檢的類別

[InspectionConfirmPanel.tsx:35](/mnt/c/Users/martin/smart-process-system-2026fall-final/frontend/src/components/InspectionConfirmPanel.tsx:35) 只從偵測及既有確認資料建立輸入欄位，沒有新增類別的操作，也沒有納入工單中完全漏檢的類別。

例如工單需要類別 29，但偵測完全沒有類別 29，使用者無法透過介面補登其實際數量。另初始化時會計入所有非空 `class_id`，包含 `uncertain`；後端預設確認卻只計 `known`，兩條操作路徑不一致。

時間戳、備註及保存功能存在，但不能宣稱已完整提供逐類人工更正。

### B5．使用者新增樣本的前處理仍不一致

[inspection.py:149](/mnt/c/Users/martin/smart-process-system-2026fall-final/backend/app/services/inspection.py:149) 的全部定位流程會再次緊密裁切；但：

- [sample_ops.py:56](/mnt/c/Users/martin/smart-process-system-2026fall-final/backend/app/services/sample_ops.py:56) 儲存使用者樣本時只遮罩、依偵測框裁切及補正方形。
- [model_activation.py:116](/mnt/c/Users/martin/smart-process-system-2026fall-final/backend/app/services/model_activation.py:116) 與重算腳本只對 `source=dataset` 做前景緊密裁切。
- 新增樣本當下可能複製緊密裁切後的 detection 向量；之後重算卻從另一種尺度的保存影像取特徵。

本次以原始裁切函式驗證，同一遮罩內容可產生 **100×100 的保存樣本與 20×20 的推論裁圖**。因此「樣本與現場影像採完全相同前處理」尚未全面成立。

### B6．「找出一樣的」按鈕路徑會漏掉遺漏提醒

[ChatPhotoCard.tsx:141](/mnt/c/Users/martin/smart-process-system-2026fall-final/frontend/src/components/ChatPhotoCard.tsx:141) 只依原檢驗偵測的 `find_mode` 決定是否顯示提醒。

從 `all` 檢驗點選零件，再按「找出一樣的」時，[useChatSession.ts:231](/mnt/c/Users/martin/smart-process-system-2026fall-final/frontend/src/hooks/useChatSession.ts:231) 只更新搜尋框及數量，原檢驗仍為 `all`，因此不會顯示「可能有遺漏」。該按鈕操作也沒有產生新的助理回答來補上提醒。

提示文字與 prompt 已存在，但尚未涵蓋所有範本搜尋操作。

### B7．最新 r4 證據索引不符合 SPEC 0.3／10.4

[最新驗收索引](/mnt/c/Users/martin/smart-process-system-2026fall-final/docs/test-report.md:3672) 多個 request_id 實際指向健康檢查：

| 測試 | 文件所列 ID | 實際內容 | 實際流程 ID |
|---|---|---|---|
| T2 | `3d5ae419` | `/api/health` | `dc01770e` |
| T7 | `076e0a23` | `/api/health` | `df57aba9` |
| T16 | `2082394a` | `/api/health` | `97c01d60` |

最新節錄的 **23 行全部逐字吻合原日誌**，但其中沒有工具呼叫、資料庫寫入或 ERROR，且未按規定逐項標明省略數量。不能用這些健康檢查片段支持最新 T1–T21 全部通過。

另 run 47 的開始、40 筆進度及結束紀錄目前存在 `logs/app.log`，未封存在 `docs/evidence/`。完整紀錄不應只依賴會輪替且被 Git 排除的日誌。

## 建議改善項（Non-blocking）

1. **嚴格零中文規則未完全符合。** `i18n/` 外仍有 `tokens.css` 的七行中文註解；未發現元件內直接寫入中文顯示文字。
2. **評測五類結果只保留各類最後一題。** [evaluation.py:258](/mnt/c/Users/martin/smart-process-system-2026fall-final/backend/app/services/evaluation.py:258) 以字典覆蓋同類結果，API／介面無法呈現每類八題的完整分布；總體 36/40 加總則正確。
3. **E5 備援實跑分支仍使用暗底保底預設值。** 標準場景評測已明確停用，但 [eval_detectors.py:42](/mnt/c/Users/martin/smart-process-system-2026fall-final/backend/scripts/eval_detectors.py:42) 在缺少既有產物時沒有傳入 `fallback_single_dark_bg=False`。本次既有結果不受此分支影響。
4. **乾淨環境啟動仍待驗證。** 現有文件已誠實揭露為已有資料及權重環境的重啟，不能據此證明空白環境完整安裝成功。若「完整達成計畫書」包含繳交成果，本工作區亦未見 Word 報告、簡報及展示影片。

## 已驗證項目清單

### Stage 10 r3 指定修復

| 項目 | 查核結果 |
|---|---|
| 明傳工單參數時阻擋停用功能 | 原始 guard 的記憶體驗證通過 |
| 省略、空字串或空白參數並繼承 `inspection.list_id` | 均阻擋；無綁定工單時允許純分類，八種組合符合預期 |
| 回歸測試 | 明確斷言明傳及繼承路徑失敗，且不回傳 `expected_counts` |
| 候選重跑冪等性 | 既有關聯直接回傳，不再次新增關聯或累加向量；符合循序重跑需求 |
| T16 框數 | 封存 SQL 與原日誌支持恰一框：inspection `813`、detection `1039` |
| T16 真值 | 原始標註只有一個物件 7；類別 30 對應正確 |
| T16 IoU | 框 `(265,258,255,197)` 對 `bbox_obj` 為 **0.958794**，對 `bbox_visib` 為 **0.944043** |
| 空白圖 | 原始前景函式對五種均勻底色均不產生保底框；定位程式保留 `no_parts_found` |
| E5 標準路徑 | 明確設定 `fallback_single_dark_bg=False` |

T16 的類別 30 特定場景修復成立；類別 33 未召回仍被如實保留。

### WP1 與表 7 數據

以下是對封存產物、逐圖資料及計算方式的核對，並非本次重新執行 GPU 推論。

| 指標 | 獨立核對 |
|---|---|
| 5-shot | DINOv2 **459/480＝95.63%**；ResNet50 **458/480＝95.42%** |
| Top-1 檢索 | **469/480＝97.71%**；Top-5 為 480/480 |
| 已知誤判未見 | **4/480＝0.83%** |
| report 定位 | 逐圖重加總：150 張、GT 1008、TP 636、FP 158；召回 **63.10%**、精確率 **80.10%** |
| 速度 | 產物為平均 **1285.144ms**、p95 **1373.325ms**；腳本有暖機及 CUDA 同步 |
| 顯存 | 三模型 **727.88 MiB**；峰值 **2596.17 MiB** |
| 雲端評測 | 原日誌確有 run 47 的 40 筆不同題次；兩項判定各 **36/40**，平均 **6507.65ms**，與摘要一致；有效性受 B2、B3 限制 |

另確認：

- OWLv2 預設 `0.24`、停用低分包含抑制、啟用群組框移除。
- 分類使用逐類最大樣本相似度的 1-NN；LOO 使用排除自身後的最近鄰，第五百分位、上限 `0.90`、單樣本 `0.75`。
- tune／report 場景互斥，單件測試 600 張且路徑不重複。
- 專案自有原始碼未發現訓練、反向傳播或最佳化器更新；模型採凍結及推論模式。
- 未見直接檢出率僅 **51.67%**、report 工單正確率 **40.67%**、範例二階段精確計數率 **33.33%**，文件有揭露。

### WP2、工程規範及證據

- migration `0002_inspection_confirm` 正確接續 `0001_initial`，新增含時區時間、JSONB 數量及備註；確認服務保留原始偵測與系統結果。
- 已親自檢視兩張 Stage 11 截圖，確認畫面存在確認時間、備註回填及少於三張樣本提示。
- 40 題同步程式保留既有 task ID；題檔確為五類各八題，引用影像均存在。
- 四題失敗 `[7,18,20,24]` 與原始進度日誌一致；摘要如實區分不存在工具、`known` 與 `uncertain`。
- **152 個受限來源檔全部 `<300` 行，最大 298 行**；Python AST 檢查無語法錯誤。
- 視覺層零禁止依賴；前端零 inline `style=`、`tokens.css` 外零十六進位色碼。
- TypeScript 本次以 `--noEmit --incremental false` 檢查通過。
- pytest 封存檔確有 **102 筆 PASSED** 及指定結尾；app 歸檔確為 **2487 行**。
- 測試報告中 **2540 行時間戳日誌全部能在歸檔找到逐字相同原文**。
- `/tmp` 前後快照各 26 行、雜湊相同；這只證明列數快照一致。
- 282 個文字檔及兩份執行日誌，對七個機密欄位實值掃描零命中；格式掃描命中的是測試用探針。
- `git check-ignore` 確認排除 `.env`、`data/`、`logs/`、`experiments/opt/out/emb_cache/`，保留 `.env.example`。

### SHA-256 實算結果

以下均與文件記載吻合：

| 檔案 | SHA-256 |
|---|---|
| `data/tless/eval_results.json` | `833aadadc164b33f31c9d96bf72e18dbe84d67d22de30e7479662cf48369ecab` |
| `stage-10-r4-pytest.txt` | `e6dbcf1bffce9d8fc2ac1ddf865408a523729e4d6eb59473109ccea849a0608f` |
| `stage-10-r4-app.log` | `1e2349c2d480c544ad4260a0af6824330fb4a80067ed408b1f868a4266cfebfb` |
| `eval-40tasks-summary.json` | `e8767d0e734999def5ca06d792cc53c2cc647e4603c55bd3487231cb2444128d` |
| `stage11_confirm.png` | `d22fa8bec789def3e0f6ab5d5de74699f5a60e65595a1f95241c8d9b10146f1d` |
| `stage11_low_sample_tip.png` | `274f59d4c5fa8c03e101e5ec45e5ec6962d897b83b187ec9316ab7827d477fbf` |

`det_scores.json`、`cls_scores.json` 及歷史證據索引亦核對吻合。雜湊一致可確認目前檔案與引用一致，不能取代題庫覆蓋、評分正確性及流程證據對應的查核。