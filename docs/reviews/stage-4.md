# 第 4 步獨立審查報告（唯讀 API＋「零件類別」「檢驗紀錄」畫面）

**結論：第 4 步大致可接受，但有 2 項不通過需要修正。** 這 2 項是：檢驗紀錄「說明」欄的中文由後端組成（違反 SPEC 3.2.2），以及階段 4 的測試只有在「今天」有檢驗紀錄時才會通過。其餘大多數檢查項目都通過。這次審查沒有修改任何專案檔案，沒有寫入資料庫、`data/` 或 `logs/`；暫存檔只放在 `/tmp/s4review.4eWe`。

---

## 1. 程式結構、行數與樣式／i18n 規範

**1-a 後端行數＜300：通過**
```
$ wc -l backend/app/api/{classes,inspections}.py backend/app/services/{catalog,reports,reports_helpers}.py
   42 classes.py   66 inspections.py   238 catalog.py   209 reports.py   142 reports_helpers.py
```

**1-b 路由只做參數驗證並呼叫 services：通過**
- `backend/app/api/classes.py:20-42`：只用 `Query(ge=1, le=200)` 驗證參數，再呼叫 `catalog.*_service` 與 `resolve_safe_data_file`。
- `backend/app/api/inspections.py:20-66`：同樣只驗證參數後呼叫 `reports.*_service`。
- 唯一多出的邏輯在 `inspections.py:61`：路由自己組出 `data_path / file_path` 再回傳 `FileResponse`。這屬於回應組裝，沒有業務邏輯，可以接受。

**1-c 前端行數＜300：通過**
```
85 tokens.css  239 pages.css  152 inspections.css  175 zh-TW.ts  60 api/classes.ts  103 api/inspections.ts
154 ClassDetailCard.tsx  47 ShortagesCard.tsx  206 ClassesPage.tsx  240 InspectionsPage.tsx
```

**1-d `tokens.css` 只含 `:root` 變數：通過**
- 用 awk 過濾掉 `--var:`、註解與空行之後，剩下的只有 `:root {`、`}`，以及 `--bg-page-gradient` 這個跨多行的變數值。
- `grep -nE '^[^ -].*\{'` 只找到第 1 行 `:root {`。

**1-e `tokens.css` 以外沒有寫死色碼、`.tsx` 沒有 `style=`：通過**
```
$ grep -rnEi '#[0-9a-f]{3,8}\b|rgba?\(' src --include=*.ts --include=*.tsx --include=*.css | grep -v tokens.css   → （無輸出）
$ grep -rn 'style=' src --include=*.tsx                                                                 → （無輸出）
```

**1-f `.tsx` 沒有寫死中文：大致通過，有 1 個小問題**
```
$ grep -rnP '[\x{3000}-\x{303F}\x{4E00}-\x{9FFF}\x{FF00}-\x{FFEF}]' src --include=*.tsx src/api
src/pages/InspectionsPage.tsx:220: ...${copy.pagination.pageSuffix}（${copy.pagination.totalPrefix} ... ${copy.pagination.totalSuffix}）`}
```
- 全形括號「（」「）」直接寫在元件裡，應該移到 `zh-TW.ts`。
- 專案自己的靜態測試抓不到這個問題，因為 `test_stage4_readonly.py:99` 的檢查範圍只有 `\u4e00-\u9fff`，不包含全形標點。

**1-g 沒有固定業務清單或示意數字，畫面上也沒有 API 路徑等程式代號：前端本身通過**
- 搜尋數字陣列、`W-` 工單代號、24／576／16／0.85 等數字、元件內的英文文字節點，都沒有結果。
- `/api/files/...` 只出現在 `<img src>`，不會顯示成畫面文字。
- 但「說明」欄的內容來自後端，見 2-b。

**1-h 型別檢查：通過**
- 先確認 tsconfig 設有 `noEmit: true`，而且沒有 incremental 或 tsbuildinfo，所以這條指令不會寫入任何檔案。
```
$ npx --prefix frontend tsc --noEmit -p frontend/tsconfig.json ; echo "tsc exit=$?"
tsc exit=0
```
- 指令執行前後各跑一次 `find frontend -newer docs/test-report.md`，兩次都沒有輸出，代表沒有產生新檔案。

## 2. 兩個畫面的區域與 UX 規格

**2-a 零件類別畫面：通過**

| 區域 | 位置 | 結果 |
|---|---|---|
| 4 個摘要數字卡（已建立類別、樣本照片、新類別待核准、容易混淆的組合） | `ClassesPage.tsx:117-140`、`zh-TW.ts:43-48` | 通過；「待核准」那張卡用警示色，同時有文字 |
| 左側類別格（代表圖、「類別 N」、張數，可點選） | `ClassesPage.tsx:157-187` | 通過；使用 `<button aria-pressed>` |
| 清單下方固定說明句 | `ClassesPage.tsx:188`、`zh-TW.ts:63`「類別只有編號，沒有名稱。編號不會重複使用。」 | 通過 |
| 右側大圖、類別編號、樣本張數 | `ClassDetailCard.tsx:51-74` | 通過 |
| 「請助理在照片中找這一類」導到問助理 | `ClassDetailCard.tsx:67-73` | 通過 |
| 樣本照片格 | `ClassDetailCard.tsx:76-115` | 通過；但標題文字是「代表照片」（`zh-TW.ts:55`），應改為「樣本照片」 |
| 容易混淆類別（照片、編號、長條、說明文字） | `ClassDetailCard.tsx:117-151` | 通過；用 `<progress>` 加「很像／外觀相近」文字，沒有顯示百分比數字 |
| 三種狀態：載入中、沒有資料、失敗可重試 | `ClassesPage.tsx:101-152`、`ClassDetailCard.tsx:25-47` | 通過 |

- 刪除樣本功能延到後面的階段，`zh-TW.ts:56` 已註明。第 4 步只要求唯讀，所以不算缺失。

**2-b 檢驗紀錄畫面：有 1 項不通過**
- **通過的部分：**
  - 期間切換（今天、本週、本月）與「下載報表」：`InspectionsPage.tsx:105-133`。
  - 4 個摘要數字卡：`158-175`。
  - 表格的時間、工單、結果標籤（文字加顏色）與分頁：`188-230`。
  - 最常短少的類別（長條、次數、請助理說明的連結）：`ShortagesCard.tsx`。
  - 三種狀態：`142-185`。
  - 無紀錄時下載會顯示白話錯誤：`api/inspections.ts:73-91` 加上 `InspectionsPage.tsx:136-140`，會顯示「這段期間沒有檢驗紀錄」。
- **不通過：「說明」欄的中文由後端組成，違反 SPEC 3.2.2。** SPEC 寫明「後端回傳的是代碼與資料，由前端轉成文字；唯一例外是 errors.py」。
  - 後端 `reports_helpers.py:122-141` 自己組出「類別 28 少 1 個」「多出 N 個沒看過的零件」「未指定工單，共找到…」這類句子。
  - 前端 `InspectionsPage.tsx:211` 直接把 `{row.summary}` 顯示出來。
  - 建議改成後端回傳結構化資料（例如 `shortages`、`extras`、`unseen_count`），由前端用 i18n 組句子。CSV 檔是報表產物，可另外判斷是否適用這條規定。
- **偏差，但已記錄在案：**「本週」實作為含今天共 7 天、「本月」為含今天共 30 天（`reports_helpers.py:54-57`），不是日曆週／日曆月。這個做法已寫在 `docs/open-questions.md:84`，可以接受。
- **小問題：**快速切換類別時，舊請求可能晚回來而覆蓋新的詳情。`ClassesPage.tsx:63-77` 沒有取消舊請求，也沒有比對請求編號。

**2-c 與示意稿逐區比對：無法驗證**
- `零件檢驗助理 前端示意稿.html`（2.4 MB）是壓縮打包過的檔案。把 `\uXXXX` 轉回中文之後，仍然找不到任何畫面標籤，所以只能對照 SPEC 8.5／8.7 的表格。
- 這次沒有開瀏覽器實際檢視畫面，也沒有截圖。

## 3. API 功能、錯誤碼與 `/api/files` 沙箱

**3-a 讀程式碼：通過**
- `catalog.py:24-59` 的檢查：
  - 擋掉空字串、`\x00`、反斜線、開頭是 `/` 的路徑。
  - 擋掉含 `.` 或 `..` 的路徑段。
  - 用 `resolve()` 把符號連結展開後，再用 `is_relative_to(data_root)` 確認還在 `data/` 裡面，符號連結跳出也會被擋下。
- 錯誤碼定義（`errors.py`）：

| 代碼 | HTTP 狀態碼 | 位置 |
|---|---|---|
| `invalid_file_path` | 403 | `errors.py:121-125` |
| `class_not_found` | 404 | `errors.py:77-81` |
| `no_inspections_in_range` | 404 | `errors.py:65-69` |
| `invalid_period` | 400 | `errors.py:127-131` |

**3-b 我自己跑的唯讀 TestClient 實測：通過**
- 環境設定：`DATA_DIR` 指到 `/tmp` 的沙箱，裡面放一個指向外部的目錄連結 `escape -> outside/` 和一個檔案連結 `leak.txt`；`LOG_DIR` 也指到 `/tmp`。
- 沒有用 `with` 開 TestClient，所以不會跑 lifespan，不會寫資料庫。也沒有呼叫有資料的報表下載，所以不會產生 CSV。
```
200 /api/files/sub/ok.png
403 /api/files/escape/leak.txt          ← 目錄符號連結跳出被擋
403 /api/files/leak.txt                 ← 檔案符號連結跳出被擋
403 /api/files/..%2Fouside
403 /api/files/%2e%2e/%2e%2e/etc/passwd
403 /api/files//etc/passwd              ← 絕對路徑
200 /api/files/sub/../sub/ok.png        ← HTTP 用戶端先把 URL 正規化了，最終仍在 data/ 內
403 /api/files/sub%5Cok.png             ← 反斜線
403 /api/files/                         ← 空路徑
404 /api/files/sub/missing.png  {"code":"record_not_found",...}
404 /api/classes/999999          {"code":"class_not_found","message":"沒有這個類別編號",...}
200 /api/classes/summary         {"class_count":24,"sample_count":576,"pending_candidates":0,"confusing_pair_count":16,...}
400 /api/inspections?period=yesterday          {"code":"invalid_period",...}
400 /api/reports?period=bogus                  {"code":"invalid_period",...}
404 /api/reports?start_date=2020-01-01&end_date=2020-01-02  {"code":"no_inspections_in_range","message":"這段期間沒有檢驗紀錄",...}
400 /api/reports?start_date=2020-13-01         {"code":"invalid_period",...}
400 /api/inspections?start_date=2026-12-05&end_date=2026-12-01 {"code":"invalid_period",...}
```
- 跑完後確認真實目錄沒被動到：`logs/app.log` 的修改時間仍是 `00:40:23.501`，`data/reports/` 仍然只有原本那一個 CSV。

**3-c 觀察（不算不通過）**
- `/api/files` 沒有限制副檔名，`data/` 底下的 `.pt` 權重、`eval_results.json`、報表 CSV 都能下載。SPEC 7.3 只要求「`data/` 底下」，所以符合規定。但錯誤提示寫的是「僅允許讀取影像檔案」，與實際行為不一致。

**3-d `test_stage4_readonly.py` 的測試設計：不通過**
- 第 64-67、70-72、80-85 行要求 `period=today` 一定有至少 1 筆檢驗。唯一的一筆檢驗建立於 2026-12-03 00:12，所以這個測試從 2026-12-04 起就會失敗，結果取決於執行日期。
- 另外，這個測試會寫入真實的 `data/reports/` 與 `logs/`，雖然有在結束時清掉新產生的 CSV。

## 4. 實機執行、資料庫與日誌三方一致及 SHA-256

**4-a SHA-256：通過**
```
$ sha256sum docs/evidence/stage-4-app.log
feb3f604f7d72722ecd350077906988ca98c7fe22a6d11c4c55be9916a73fca7  docs/evidence/stage-4-app.log
```
- 與 `docs/test-report.md:330` 記錄的值完全相同。
- `logs/app.log` 共 3037 行，前 3037 行與證據檔 `cmp` 結果完全相同，證明證據檔就是當次的真實日誌。

**4-b 用報告寫的 sed 指令逐字比對：通過**
```
$ sed -n '3012,3037p' docs/evidence/stage-4-app.log > /tmp/log_4_2.txt
$ （從 test-report.md 第 357 行之後的 ```text 區塊取出） > /tmp/rep_4_2.txt
$ diff /tmp/rep_4_2.txt /tmp/log_4_2.txt && echo IDENTICAL
IDENTICAL            （兩者都是 26 行）
211a5737ec7a2d6acbd901d4d7da7b9e1995b3bb144ae06d9da735025ccbb7e9  rep_4_2.txt
211a5737ec7a2d6acbd901d4d7da7b9e1995b3bb144ae06d9da735025ccbb7e9  log_4_2.txt
```
- 報告 4.2 節列出的 8 個 request_id 都有 API 進入與離開兩筆紀錄。

**4-c 資料庫實查：通過**
```
part_class: active=24 (class_id 25..48)     sample_image: 576     candidate: 0 筆（pending 0）
inspection: 1 | image 1 | list 3 | W-0002 | mismatch | 2026-12-02 16:12:59+00（等於 +08 時區的 00:12:59）
expected_item(list 3): 28×1, 29×1, 30×1     detection: id 1 → class 30, known
→ 短少 28、29 各 1 個，與 API 回傳及日誌一致
prototype 兩兩相似度 ≥0.85 的組合數 = 16；class 25 → 26 為 0.8910、35 為 0.8516（第三名 37 為 0.8395，低於門檻）
→ 與報告的「2 個混淆類別：26 (89%)、35 (85%)」以及日誌 confusing_count=2 一致
```

**4-d CSV 報表：通過**
```
$ xxd ... | head -1  → efbbbf 開頭（UTF-8 BOM），換行為 \r\n
﻿檢驗時間,工單編號,結果,說明
2026-12-03 00:12:59,W-0002,不符,類別 28 少 1 個；類別 29 少 1 個
```
- 檔案大小 121 bytes，修改時間 00:40:23.338。這與報告 4.1 第 8 點，以及日誌 `4906b0bb` 的 `filename=…_004023.csv, total_rows=1` 都一致。

**4-e 日誌沒有明文金鑰或密碼：通過**
- 把 `.env` 裡 5 個 KEY／PASSWORD／TOKEN／SECRET 的值逐一在日誌全文搜尋，5 個的出現次數都是 0。
- 再用 `sk-ant-`、`nvapi-`、`AIza`、`Bearer`、`password=` 等樣式搜尋，只找到 `/etc/passwd` 這段穿越測試的路徑，不是密碼。
- 日誌中的 17 筆 ERROR 全部來自測試刻意觸發的失敗：`tstlog01` 與 `job.import_tless.error` 指向 `/tmp/pytest…` 的不存在目錄。

**4-f 報告中其他無法親自重現的說法：無法驗證**
- `npm run build`（50 modules、645ms）：會寫入 `dist/`，依規則沒有執行。
- `pytest` 20 passed：會寫入真實的 `logs/` 與 `data/reports/`，沒有執行。
- 「關掉後端後回傳 500」：需要啟動與停止服務，沒有執行。
- SPEC 10.4 要求的畫面截圖：報告中沒有提供，我也沒有開瀏覽器。

---

## 審查總結

**通過**
1. 後端 5 個檔案與前端 10 個檔案的行數全部小於 300。
2. 路由只驗證參數並呼叫共用的 services 函式。
3. `tokens.css` 只有 `:root` 變數；其他檔案沒有寫死色碼；`.tsx` 沒有 inline `style=`。
4. `tsc --noEmit` 結束碼為 0。
5. 零件類別畫面的各區域、固定說明句、三種狀態都符合規格。
6. 檢驗紀錄畫面的標題列、4 個摘要卡、表格與分頁、最常短少卡、三種狀態、無紀錄下載的錯誤處理都符合規格。
7. 錯誤碼正確：查無類別 404、非法期間 400、無紀錄 404 `no_inspections_in_range`、沙箱拒絕 403。
8. `/api/files` 沙箱擋住空路徑、`..`、絕對路徑、反斜線，以及目錄和檔案兩種符號連結跳出。
9. SHA-256 與報告一致；sed 取出的 3012–3037 行與報告 4.2 節逐字相同；證據檔等於 `logs/app.log`。
10. 資料庫、API 回傳、日誌與 CSV 四方一致：24 類、576 張、0 個候選、16 組混淆、1 筆檢驗 W-0002 不符、短少 28 與 29。
11. 日誌中沒有明文金鑰或密碼。

**不通過**
1. **SPEC 3.2.2**：檢驗清單「說明」欄的中文句子由後端組成（`reports_helpers.py:122-141`），前端直接顯示（`InspectionsPage.tsx:211`）。
2. **測試會隨日期失效**：`test_stage4_readonly.py:64-85` 要求「今天」一定有檢驗紀錄，2026-12-04 起就會失敗。

**小問題（不影響本步驟判定，建議修正）**
1. `InspectionsPage.tsx:220` 在元件裡寫死全形括號，而且靜態測試的檢查範圍漏掉全形標點。
2. 樣本照片格的標題用了「代表照片」（`zh-TW.ts:55`），應改為「樣本照片」。
3. `/api/files` 的錯誤提示寫「僅影像」，但實際上 `data/` 底下任何檔案都能下載。
4. 快速切換類別時，舊的詳情請求可能覆蓋新的結果。

**無法驗證**
1. 與示意稿逐區比對（HTML 是壓縮打包過的）。
2. 實際畫面截圖，以及畫面與其他證據的一致性。
3. `npm run build` 的結果（會寫入 `dist/`）。
4. `pytest` 20 passed（會寫入 `logs/` 與 `data/`）。
5. 關閉後端後 Vite 代理回傳 500 的實測。
