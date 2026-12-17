# 第 7 步（新類別核准）獨立審查報告

**結論：所有程式碼、建置、截圖與日誌檢查都通過。有 1 項不通過：第 7 步的測試每執行一次，就會在資料庫留下一筆 `tool_call` 和一筆 `approval`，不會清掉。另有 1 項無法照原樣驗證：指定的 vite 建置指令本身跑不起來，改用同等指令後才通過。**

全程沒有修改任何專案檔、日誌或資料庫。測試日誌和建置產物都放在 `/tmp/rev7_*`。不過照您指定的指令跑 pytest 時，測試本身會寫入資料庫，這點在第 4 項說明。

---

## 1. 後端 API 與服務層

**錯誤定義（`backend/app/errors.py`）：通過**
- `errors.py:217-222` 定義了 `ERR_INVALID_CANDIDATE_STATUS`（`invalid_candidate_status`，400）。
- `errors.py:223-228` 定義了 `ERR_NO_MERGE_TARGET`（`no_merge_target`，400）。

**路由掛載（`main.py`）：通過**
- `main.py:18` 匯入 `candidates`，`main.py:164` 以 `app.include_router(candidates.router)` 掛上。
- SPEC 7.4 列的五條路由都在 `api/candidates.py:24-56`，合併另外可帶 `class_id`。

**API 層不直接寫資料庫：通過**
- 我執行 `grep -nE "db\.(add|delete|commit|flush|execute)|session\.|\.commit\(" backend/app/api/candidates.py`，沒有任何符合（`rc=1`）。
- 路由只呼叫 service 函式。

**回應不含寫死的中文描述：通過**
- 我用 CJK 字元範圍掃了三個後端檔，排除 docstring 後沒有任何符合。
- 回應只有編號、狀態碼、`level`（`very_similar`／`somewhat_similar`／`not_similar`）、網址和 bbox 這類結構化欄位。

**核准（`approve_candidate_service`，`candidate.py:157-199`）：通過**
- 會新增一筆 `PartClass(status="active")`，見 `:166-169`。
- 每張照片透過 `save_detection_crop_as_sample` 存成樣本，`sample_ops.py` 裡寫的是 `source="user"`，並寫入對應的特徵向量。
- 呼叫 `recompute_class_prototype` 計算代表特徵與門檻。
- 狀態改為 `approved`，並記下 `result_class_id`。

**併入（`merge_candidate_service`，`:202-265`）：通過**
- 照片存成 `user` 樣本，放進目標類別，再重算代表特徵與門檻。
- 狀態改為 `merged`，全程沒有新增 `PartClass`。
- 找不到目標類別時回 `ERR_NO_MERGE_TARGET`；目標類別不存在或不是使用中則回 404。

**不建立（`reject_candidate_service`，`:268-290`）：通過**
- 只把狀態改成 `rejected` 並記下決定時間，不寫樣本，也不建類別。

**同步關閉待審紀錄（`_sync_pending_approvals_for_candidate`，`:62-87`）：通過**
- 會把該候選所有 `pending` 的 `approval` 一起關閉，對應的 `held` 工具呼叫改成 `ok` 或 `denied`。
- 附註：「併入」也被當成拒絕處理（`approved=False`），工具呼叫會帶上「使用者拒絕」的原因。這屬於設計上的選擇，不算錯誤。

**每筆寫入都經 `commit_and_log()`：通過**
- 核准、併入、不建立三條路徑分別在 `:184`、`:250`、`:279` 呼叫它。
- 它的內容（`inspection_classify.py:29-33`）是先 `db.commit()`，再逐筆寫資料庫日誌。

**檔案行數都小於 300：通過**
- 我實測 `wc -l`：`errors` 234、`api` 56、`candidate.py` 290、`candidate_queries.py` 297、測試檔 238、`verify_stage7_browser.py` 263。

## 2. 前端畫面與規範

**行數與寫法規範：通過**
- 10 個前端檔加 `tokens.css` 都小於 300 行，最大的是 `candidates.css` 286 行。
- 我直接掃描檔案的結果：
  - 沒有任何 `style=`。
  - 除了 `tokens.css` 以外沒有 `#hex` 色碼。
  - `candidates.css` 也沒有寫死的 `rgb()`／`hsl()`。
  - `.tsx` 和 hook／api 檔裡沒有中文字串。
- 我另外確認 `candidates.css` 用到的 59 個 `var(--*)` 全部都有定義。

**四個狀態分頁：通過**
- 「待核准、已建立、未建立」三個分頁有數字，「全部」沒有數字，見 `CandidatesPage.tsx:33-38`。
- 這和示意稿一致：我從示意稿解出第 3 頁，裡面是 `{ k: 'all', label: '全部' }`。
- 附註：SPEC 8.6 的原文是「各自顯示數量」，與示意稿有出入，目前實作跟著示意稿。

**待核准橘框與已決議一般框切換：通過**
- 依狀態切換，見 `CandidateDetailPanel.tsx:105-109`。
- `.candidate-detail-pending` 使用 `--border-warn-card`。

**多張照片 SVG 裁切：通過**
- 見 `CandidateDetailPanel.tsx:121-138`，以 `viewBox` 等於 bbox 的方式裁切。
- 小問題：bbox 不是正方形時，旁邊的畫面也會露出來。從截圖可以看到這種情況，但不影響使用。

**最相近類別的進度條與白話程度詞：通過**
- `<progress>` 在 `:164`，程度詞在 `:165`。
- 門檻 0.85 和 0.65（`candidate_queries.py:32-37`）與示意稿的 85/65 一致。

**三個按鈕與送出前確認：通過**
- 按鈕在 `:178-207`，確認框 `role="alertdialog"` 在 `:209-231`。

**側欄待核准數字即時刷新：通過**
- 處置成功後呼叫 `onRefreshHealth()`（`useCandidatesPage.ts:130`），在 `App.tsx:97` 接到 `loadHealth(true)`。
- 附註：這個刷新走 `/api/health?poll=1`，而 `main.py:101-114` 刻意不記錄這種請求。所以角標刷新在日誌裡看不到。

**載入中、空狀態、失敗重試：通過**
- 清單的處理在 `CandidatesPage.tsx:69-115`，詳情的處理在 `CandidateDetailPanel.tsx:37-67`。

## 3. 截圖逐張檢視：5 張都通過

| 截圖 | 我看到的畫面 | 與日誌的對照 |
|---|---|---|
| `pending-list` | 分頁是「待核准 3／已建立 0／未建立 0／全部」，側欄角標 3；N-0058 是橘框；最相近類別 29（有點像）、30（不太像）、28（不太像）；按鈕「核准，建立為類別 82」 | 列表查詢記錄 `total=3`、`pending=3` |
| `confirm-dialog` | 確認框文字「確定要核准並建立為「類別 82」嗎？」，有「確定建立」與「取消」 | 一致 |
| `approved` | 「待核准 2／已建立 1」，角標 2；卡片變成一般框；「已核准，建立為類別 82」 | 日誌有 `part_class` pk=82、`class_id=82, sample_count=1` |
| `merged` | N-0057 有 2 張照片；「待核准 1／已建立 1／未建立 1」，角標 1；「已併入類別 82，沒有建立新類別」 | 日誌是 `target_class_id=82, sample_count=3, added_samples=2` |
| `rejected-empty` | 「待核准 0／已建立 1／未建立 2」，角標消失；空狀態有說明文字和兩個按鈕 | 日誌是 `total=0`；「未建立」分頁查詢 `total=2` |

- 5 張都沒有破版，也沒看到假資料。
- 驗證腳本裡沒有 `route`、`fulfill`、`evaluate` 或 `innerHTML` 這類攔截請求或竄改畫面的寫法。
- 附註：核准後 N-0058 的最相近類別裡出現「類別 82 很像」，也就是它自己剛建立的類別。這是即時重算的真實結果，但使用者看了可能會覺得奇怪。

## 4. 測試、建置與資料庫對帳

**審查前後的日誌雜湊：通過**
- 開始前與結束時，`logs/app.log` 和 `docs/evidence/stage-7-app.log` 都是 `c19b00d9…ad23`，行數都是 8644。
- 兩次完全相同。pytest 的日誌寫到了 `/tmp/rev7_logs/app.log`。

**pytest：通過**
- 結果是 `3 passed, 1 warning in 29.08s`。

**tsc：通過**
- `tsc_rc=0`。

**vite 建置：照原指令無法驗證，同等指令通過**
- 您指定的指令失敗，錯誤是 `Could not resolve entry module "index.html"`。原因是 `npm --prefix` 在專案根目錄執行，那裡沒有 `index.html`。
- 我改用 `npm --prefix frontend exec vite build -- frontend --outDir /tmp/rev7_dist --emptyOutDir`，結果 `62 modules`、`built in 772ms`、`rc=0`。
- 專案內的 `frontend/dist` 時間戳沒有改變。

**資料庫唯讀對帳（`BEGIN READ ONLY … ROLLBACK`）：基準數字通過**
- 使用中類別 24、樣本 576（全部是 `dataset`）、`source='user'` 0、候選 0、對話 0、訊息 0、檢驗 1。
- `class_id>=82` 的類別有 0 筆，沒有殘留的測試類別。

**測試殘留資料：不通過**
- `test_stage7_approve_merge_reject_and_approval_sync`（`test_stage7_candidates.py:142-157`）會建立一筆 `ToolCall` 和一筆 `Approval`，但 `finally` 區段（`:193-202`）沒有刪掉它們。
- 我跑完後新增了 `call_id=438`、`approval_id=86`（我的日誌第 61-62 行 `db insert tool_call pk=438`、`approval pk=86`）。
- 開發者先前執行留下的是 436、437 和 84、85。
- 因此報告 7.4 記載的 `tool_call=414`、`approval=74`，現在已經變成 415 和 75。每跑一次測試，這兩個數字就各多 1。

**我自己的執行對資料庫造成的影響（如實說明）**
- 上面那兩筆殘留，是我依指示跑 pytest 時由測試產生的。我沒有刪除它們，以遵守不得修改資料庫的規則。
- 同一次執行也讓類別編號序列前進到 `last_value=83`。類別編號本來就不會重複使用，所以這是預期中的副作用。

**測試覆蓋不足（附註）**
- 沒有驗證「不建立」不會寫入其他資料。
- 沒有測到合併時明確指定 `class_id`、`no_merge_target` 錯誤，以及同步關閉在 `approved=False` 這條路徑。
- `:184` 寫死 `class_count == 25`，資料庫基準一變就會失敗。

## 5. 報告、日誌雜湊、逐字比對與 REC-018

**報告頂部清單：通過**
- `test-report.md:25` 收錄了 `stage-7-app.log`，記載的 SHA-256 與我實算的一致。
- 第 7 步章節 7.1 到 7.4 都在（`:1244-1427`）。

**逐字比對：通過**
- 我用 `sed -n '8498,8644p'` 取出日誌區間，和報告 7.3 的程式碼區塊比較，兩邊都是 147 行。
- `diff` 輸出 `IDENTICAL`，`cmp` 也確認逐位元組相同。

**30 個 request_id：通過**
- 日誌區間和報告清單各有 30 個，`comm` 比對結果是 0 遺漏、0 多餘。
- `stage7-browser-r1` 在區間外另有 47 行，是先前中斷的那次執行，報告 7.1 第 5 點已經說明。

**金鑰外洩檢查：通過**
- 我把 `.env` 裡五個金鑰類變數的值，拿去日誌區間、完整日誌、測試報告和我的 pytest 日誌比對，全部沒有命中。`HF_TOKEN` 是空值，所以略過。
- 常見金鑰格式（`sk-ant-`、`nvapi-`、`AIza`、`hf_`）也都是 0 筆。
- 日誌區間內 ERROR 與 WARNING 都是 0 筆。
- 全程沒有印出任何金鑰值。

**REC-018 行數記載：通過**
- 裡面列的 16 個檔案行數，和我實測的 `wc -l` 逐一相符。

---

## 審查總結

**通過**
- 1-1 錯誤碼定義與路由掛載
- 1-2 API 層不直接寫資料庫、回應不含寫死的中文
- 1-3 核准、併入、不建立、同步關閉待審紀錄的邏輯，以及每筆寫入都經 `commit_and_log`
- 1-4 後端 6 個檔都小於 300 行
- 2-1 前端行數、無 `style=`、無 hex 色碼、`.tsx` 無中文
- 2-2 畫面元素齊全：分頁與數字、橘框切換、SVG 裁切、進度條與程度詞、確認框、角標刷新、三種清單狀態
- 3 五張截圖與日誌數字一致
- 4-1 審查前後 `logs/app.log` 雜湊完全相同
- 4-2 pytest 3 passed、tsc 通過
- 4-4 資料庫基準數字與無殘留測試類別、無 `user` 樣本
- 5-1 到 5-4 報告清單、逐字比對、30 個 request_id、金鑰檢查、REC-018

**不通過**
- 4-5 第 7 步測試每次執行都會留下一筆 `tool_call` 和一筆 `approval`（`test_stage7_candidates.py:142-157` 建立，`:193-202` 沒清）。報告 7.4 的 414／74 因此已經變成 415／75。
  - 建議修法：在 `finally` 裡刪除這兩筆。
  - 建議同時補上缺少的測試：「不建立」不寫其他資料、合併指定 `class_id`、`no_merge_target`、同步關閉的拒絕路徑。

**無法驗證**
- 4-3 照您指定的 vite 指令會因工作目錄問題失敗，所以無法照原樣驗證。同等指令建置通過；建議改用 `npm --prefix frontend run build`。

**附註（不影響判定）**
- SPEC 8.6 寫「全部」也要顯示數量，但示意稿沒有數字，目前實作跟著示意稿。
- 側欄角標刷新走不記錄的 `?poll=1`，所以日誌無法證明這一步有發生。
- bbox 不是正方形時，裁切圖會露出旁邊的畫面。
- 已決議的候選，最相近類別裡會出現它自己剛建立的類別。
- `data/samples/` 裡有兩個 01:0x 留下的孤兒檔（`user_c49_*`、`user_c50_*`），是第 7 步之前留下的，與本步驟無關。
