**結論：不通過**

r2 已修正日誌逐字引用、刪除測試覆蓋及多項穩定性問題，但仍有 T16 驗收不足、T3／T4／T5／T11／T20 證據不一致，以及停用工單工具後可經其他工具讀取工單的缺口。依 SPEC 10.4、12.5、12.6，尚不能宣告第 10 步完成。

本次全程唯讀，未修改專案檔案、報告、日誌或資料庫。

**一、審查範圍與實際檢查**

已直接閱讀：

- SPEC 0.2、0.3、3.2、3.3、4.8、5–8、10、11.1、12 節。
- 前次初審 `docs/reviews/stage-10.md`。
- `docs/test-report.md:2575` 起全部 r2 紀錄及其引用日誌。
- `classify.py`、`sample_ops.py`、聊天服務與 SSE 路由、MCP 註冊與執行器、工單服務、金鑰服務、資料表外鍵及刪除相關前端。
- `backend/tests/test_stage10_delete.py` 全部四項測試及共用 fixture。
- README、`.env.example`、`.gitignore`、Compose、啟動／下載腳本、OQ-025、OQ-026、REC-024。
- **全部 23 張指定截圖**：`t01.png`–`t21.png`、`t13_models.png`、`t14_classes.png`。

實際唯讀檢查結果：

| 檢查 | 結果 |
|---|---|
| r2 日誌 SHA-256 | 與指定值完全一致 |
| 日誌行數 | **7,243** |
| 報告貼出的日誌逐行比對 | **591 行全部逐字一致** |
| 省略標記檢查 | **79 處**，同 request ID 的省略數量吻合；未發現省略受保護的 API、工具、DB 寫入或 ERROR 行 |
| 各測試實際 `grep -F` 指令 | **46 條全部成功取出紀錄** |
| T14、乾淨啟動 `sed` 範圍 | 分別 19、11 行，全部與報告一致 |
| 指定來源檔行數 | **111 檔，全部 `< 300`；最大 297 行** |
| Python 語法解析 | 61 個 `backend/app` Python 檔通過 |
| 前端 TypeScript | `tsc --noEmit --incremental false` 通過 |
| 機密實值掃描 | 278 個檔案，**0 命中** |

機密掃描包含 `.env` 非空金鑰、加密主密鑰、密碼、資料庫 URL，以及 shell 的 NVIDIA 金鑰；未輸出機密內容。`.env`、`data/`、`logs/` 均受 Git ignore 排除，`git ls-files` 未列出它們。

主要重現指令包括：

```bash
grep -F '| c230a09b |' docs/evidence/stage-10-r2-app.log
grep -F '| 5235edbd |' docs/evidence/stage-10-r2-app.log
grep -F '| 5c6bdd01 |' docs/evidence/stage-10-r2-app.log
grep -F '| a6763003 |' docs/evidence/stage-10-r2-app.log
sed -n '5054,5072p' docs/evidence/stage-10-r2-app.log
sed -n '7233,7243p' docs/evidence/stage-10-r2-app.log
node frontend/node_modules/typescript/bin/tsc \
  --noEmit --incremental false -p frontend/tsconfig.json
```

**執行限制須明確揭露：**

- PostgreSQL 連線指定 `default_transaction_read_only=on`，但連線失敗；Docker socket 也回覆 `permission denied`。因此**沒有成功查詢目前資料庫**，不能認證其當下為乾淨 24 類基準。
- 嘗試停用 conftest、cache 與位元組碼寫入的純函式 pytest；仍因唯讀環境不能建立暫存檔，在收集階段失敗，**未執行資料庫 fixture**。
- 隨後在記憶體中載入原始 AST 函式，執行五項既有純函式測試及三項補充斷言，**8 項通過**：分層、補正方形、LOO、三種判定、工單比對、重複向量上限 0.90、單張門檻 0.75、範例確認。
- 這八項**不能替代完整 pytest**。原始碼確有 45 個測試函式，但報告所稱 **45/45、87.04 秒及完整快照一致，本次無法獨立認證**。

**二、B1–B6 複審判定**

| 項目 | 判定 | 實證 |
|---|---|---|
| **B1：T16 範例尋物** | **不通過** | 原始日誌確實執行 class 模式、類別 30、三張範例，產生 `count=1`；但截圖是幾乎整張場景的橘色框與「不確定的零件」。不足以證明正確框出指定零件。詳見問題 1。 |
| **B2：T5 LOO 夾限** | **程式修正通過；驗收證據不通過** | `classify.py:16,38–39` 確實夾限 0.90；記憶體驗算通過。截圖為類別 155 藍框，SQL 記載 `known`、門檻 0.9000。但相似度與候選編號仍不一致。 |
| **B3：日誌原文與省略** | **通過** | 591 行逐字一致；79 處省略標記數量吻合；未發現日誌行被改成 `...}}` 等截斷內容。摘要中談及舊問題的字樣不算日誌截斷。 |
| **B4：逐條證據** | **不通過** | T1–T21 均有截圖、grep、SQL 與回傳文字，形式已補齊；但多條數字／編號不一致，且 T20 SQL 查錯對話，不能滿足三方一致。 |
| **B5：T1 筆誤** | **通過** | `test-report.md:2601,2626` 均為 `obj 29 -> 48`；實際輸入為 `000029/rgb/000000.png`。 |
| **B6：刪除測試覆蓋** | **通過（靜態覆蓋）；執行結果無法驗證** | 四項測試已包含指定斷言，詳列如下。 |

B6 的具體覆蓋：

- `test_stage10_delete.py:57–82`：補入 vitb14 向量與原型，刪除後檢查所有 `VECTOR_TABLES_BY_MODEL` 向量消失、vitb14 殘留原型清除、vits14 單張門檻回到 0.75。
- `:90–124`：重複向量門檻為 0.90；`source='dataset'` 刪除後磁碟檔仍存在。
- `:127–155`：最後一張回 409，樣本、向量與原型仍保留。
- `:158–185`：八個 MCP 工具不含三種刪除工具；刪除對話後，訊息消失而檢驗與工具稽核保留、`message_id` 為空。
- `:193–211`：使用中服務金鑰刪除回 409；缺 Anthropic 前提時明確 `pytest.skip`，已消除原本靜默略過問題。

**三、不通過（Blocking）問題**

**1. T16 仍不足以判定尋物成功，失敗診斷也缺乏可重現原始證據**

位置：

- [測試報告](/mnt/c/Users/martin/smart-process-system-2026fall-final/docs/test-report.md:3355)
- [OQ-026](/mnt/c/Users/martin/smart-process-system-2026fall-final/docs/open-questions.md:145)
- [原始日誌](/mnt/c/Users/martin/smart-process-system-2026fall-final/docs/evidence/stage-10-r2-app.log:3774)
- [T16 截圖](/mnt/c/Users/martin/smart-process-system-2026fall-final/docs/evidence/screenshots/t16.png)

日誌證明 `query_count=3`、`class_id=30`、`count=1`，這部分成立。報告所稱 `matched_count=1`，在此操作原文實際是 `count=1`。

然而框為 `(0,4,718,536)`，幾乎覆蓋整張 720×540、多物件照片；畫面顯示「不確定的零件」，助理也提醒可能框住多個零件，並錯稱「沒有使用範例樣本的比對方式」。因此不能把「產生一個框」直接視為正確尋物完成。

此外，OQ-026 確有誠實揭露類別 33 未命中，但封存日誌沒有該次 `class_id=33` 操作及可對應的確認分數／門檻診斷，無法獨立驗證 `0.446 < 0.634`。成功案例的 `0.731` 確認分數也未附可辨識的原始診斷輸出。

`services/inspection.py:153–155` 丟棄確認分數，`:179–183` 將定位結果初始存成 `class_id=None`、`uncertain`、`similarity=0`；這與報告 `:3382` 的 SQL 相符，但無法證明所宣稱的確認分數。

**應修正：**先把此結果記為未通過／尚待確認，保留現有真實紀錄；補上能正確框出目標的重測，以及兩個場景具輸入識別、分數與門檻的原始診斷證據。

**2. T3／T4／T5 的候選編號及 T5 相似度不一致**

位置：

- [T3](/mnt/c/Users/martin/smart-process-system-2026fall-final/docs/test-report.md:2720)
- [T4](/mnt/c/Users/martin/smart-process-system-2026fall-final/docs/test-report.md:2759)
- [T5](/mnt/c/Users/martin/smart-process-system-2026fall-final/docs/test-report.md:2826)
- [T5 SQL](/mnt/c/Users/martin/smart-process-system-2026fall-final/docs/test-report.md:2865)
- [核准原始日誌](/mnt/c/Users/martin/smart-process-system-2026fall-final/docs/evidence/stage-10-r2-app.log:3951)

實際對照：

| 項目 | 報告敘述 | 截圖／原始證據 |
|---|---|---|
| T3 新零件候選 | `280` | `t03.png` 顯示 **282** |
| T4 核准卡 | `N-0280` | `t04.png` 顯示 **N-0282**；SQL 也是 282 |
| T5 核准來源 | `N-0280` | 日誌為 **candidate_id=282 → class_id=155** |
| T5 相似度 | `0.9885` | 該段 SQL 回傳 **0.9877** |

T5 的 `known` 與藍框 155 有證據支持；問題是報告未達 SPEC 10.4 的編號、數字一致要求。`OQ-025:142`、`REC-024:190` 也重複了 `0.9885`。

**應修正：**依同一次實測證據統一候選編號與相似度；不能只把摘要中的數值當成已驗證結果。

**3. T20 SQL 查錯對話，且缺工具稽核保留的 SQL 回傳**

位置：

- [T20 敘述](/mnt/c/Users/martin/smart-process-system-2026fall-final/docs/test-report.md:3451)
- [T20 SQL](/mnt/c/Users/martin/smart-process-system-2026fall-final/docs/test-report.md:3494)
- [刪除原始日誌](/mnt/c/Users/martin/smart-process-system-2026fall-final/docs/evidence/stage-10-r2-app.log:4720)

日誌刪除的是 **conversation 282**，但 SQL 查：

```sql
SELECT count(*) AS conv_cnt
FROM conversation
WHERE conversation_id = 281;
```

回傳 **`conv_cnt=1`**。這是另一段仍存在的對話，不能證明 282 已刪除。

日誌另記錄 inspection 590、tool_call 1314／1315 的更新；報告只附 inspection 的 SQL，沒有這兩筆工具紀錄保留且 `message_id IS NULL` 的查詢結果。

**應修正：**補同一次操作、明確鎖定 282、590、1314、1315 的查詢證據。現有程式與單元測試可支持設計，但不能替代這次流程的資料庫證據。

**4. T11 模型數量不一致，且漏列實際更新清單的 request ID**

位置：

- [T11 敘述](/mnt/c/Users/martin/smart-process-system-2026fall-final/docs/test-report.md:3054)
- [T11 SQL](/mnt/c/Users/martin/smart-process-system-2026fall-final/docs/test-report.md:3064)
- [清單更新日誌](/mnt/c/Users/martin/smart-process-system-2026fall-final/docs/evidence/stage-10-r2-app.log:4876)

報告寫 **35 個模型**，SQL 與原始更新日誌均為 **34**。

T11 僅列儲存金鑰的 `1acb4d94`；真正更新清單的是 **`16577694`**，其 `service.models.refresh_provider` 回報 `count=34`。該操作未附在 T11 的完整取出指令與片段中。

**應修正：**更正數量，補上模型清單更新操作的 request ID、原文片段及取出指令。

**5. 停用工單工具後，仍可透過分類工具讀取工單**

位置：

- [MCP 分類工具](/mnt/c/Users/martin/smart-process-system-2026fall-final/backend/app/agent/mcp_server.py:124)
- [工具啟用檢查](/mnt/c/Users/martin/smart-process-system-2026fall-final/backend/app/agent/mcp_runner.py:125)
- [分類回傳工單數量](/mnt/c/Users/martin/smart-process-system-2026fall-final/backend/app/services/inspection_classify.py:135)
- [T10 實際回答](/mnt/c/Users/martin/smart-process-system-2026fall-final/docs/test-report.md:3041)

`classify_parts(expected_list_code=...)` 會直接呼叫 `get_expected_list_service`。工具執行器只檢查目前的 `classify_parts` 是否啟用，沒有檢查 `get_expected_list` 是否已停用；分類結果仍包含 `expected_counts`。

T10 截圖／日誌甚至提出：「提供檢驗編號後，直接進行工單比對」。現有測試未附照片或檢驗編號，因此未走到這條路徑。

這是可由程式碼確認的權限缺口，違反 SPEC 6.2.4「助理不可用其他工具繞過」。本次未對真實資料庫執行繞過操作。

**應修正：**在 MCP 的跨工具依賴入口一致檢查停用狀態，並補上「停用工單工具＋有效檢驗編號＋分類工具帶工單編號」的測試。

**四、SPEC 與工程規則檢查表**

| 規格／規則 | 判定與依據 |
|---|---|
| 0.2：六畫面、八工具、兩 Skill | 原始碼結構均存在；未重新操作所有畫面，完整互動驗收無法驗證 |
| 0.3、10、11.1 步驟 10 | **不通過**：上述流程與證據缺失尚未結清 |
| 4.8：樣本刪除 | 實作符合：`sample_ops.py:174` 類別列鎖；`:187–221` 全模型向量與原型處理；`:224–225` 僅刪 user 檔 |
| 4.8：最後一張保護 | 實作、T19 截圖與 409 日誌一致；`errors.py:91–95` |
| 4.8：對話刪除、稽核保留 | 外鍵與服務實作符合；**T20 流程證據不通過** |
| 4.8：使用中金鑰拒刪 | `credentials.py:162–173`、T21 截圖與 409 日誌支持 |
| 4.8：刪除二次確認、不暴露 MCP | 相關前端與八工具註冊符合 |
| 5：門檻、三判定、工單比對 | 純函式驗算通過；0.90 夾限已實作並記於 OQ；T16 定位驗收不足 |
| 6：核准與停用限制 | 核准等待有證據；**停用工具跨工具繞過不通過** |
| 7：SSE 連線生命週期 | `api/chat.py:95–96` 短 session；`:108–114` 斷線檢查及取消訂閱，靜態符合 |
| 7：輕量存在檢查 | `services/chat.py:43–46` 使用 `db.get`，符合 |
| 8：前端規則 | 無元件中文字串、inline style、非 tokens 色碼的掃描命中；23 張指定截圖已檢視 |
| 工程：分層、行數、無訓練 | 靜態檢查通過；未發現訓練呼叫 |
| 工程：金鑰安全 | 檔案實值掃描通過；Fernet 實作存在；DB 密文與全部 API 回應本次無法現場驗證 |
| 10.4：日誌逐字引用 | **通過** |
| 10.4：三方一致 | **不通過**：問題 1–4 |
| README 乾淨啟動 | 路徑、埠號與腳本可核對；日誌證明既有環境啟動並 health 200，**不能據此認證從全新環境完整安裝成功** |
| 12：獨立、唯讀、親自查證 | 本次遵守唯讀並親自核對；未能完成真實整合／瀏覽器重跑的項目均已揭露 |

僅憑日誌可還原的兩條主要流程為：

- **T2**：上傳 → 定位四個框 → 查 W-0006 → 分類及建立候選 → 工單比對為 `undetermined` → 回答需求與偵測結果。
- **T7**：上傳 → 第一次定位因照片過大失敗 → 第二次帶 `allow_downscale=True` 成功 → 分類 → 回覆已縮小重試。

**五、建議事項（Non-blocking）與待補驗證**

- `test_stage10_delete.py:43–65` 的建類與資料準備在 `try/finally` 之外；若準備階段斷言失敗，清理不一定執行。建議讓整個建立階段也受清理保護。
- T21 測試最後恢復模型的 API 回應未斷言成功（`:211`）；建議補上狀態與恢復結果檢查。
- 流程 SQL 多用 `ORDER BY ... DESC LIMIT 1`，容易取到其他操作資料；建議改用這次 API 回傳的明確主鍵。
- 保留完整 pytest 原始輸出及可比較的前後快照檔，讓 **45/45** 與「快照完全一致」能獨立查核。
- OQ-025、OQ-026、REC-024 均已更新，但應同步修正本報告指出的數字與驗收判定。

**最終審查結論：不通過。** 應完成上述五項 Blocking 修正及對應證據補齊後，再進行複審。