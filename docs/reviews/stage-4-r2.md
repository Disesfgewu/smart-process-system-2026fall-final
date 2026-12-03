# 第 4 步複審（r2）獨立審查報告

**結論：第 4 步這次可以通過。** 上次的 2 項不通過和 4 項小問題，這次都已修正，而且都是我自己讀程式碼或執行指令確認的。本次沒有修改任何專案檔案，也沒有寫入資料庫、`data/` 或 `logs/`。我只在 `/tmp` 放了兩個暫存檔：`s4r2_marker` 和 `s4r2_snip.txt`。

---

## 1.（原不通過 #1）SPEC 3.2.2：檢驗清單改為純結構化回傳 —— **通過**

**後端**
- `backend/app/services/reports_helpers.py:100-144`：`build_inspection_breakdown` 現在只回傳結構化的 `details`，內容為：
  - `has_expected_list`
  - `matched_class_ids`
  - `shortages[{class_id,count}]`
  - `extras[{class_id,count}]`
  - `unseen_count`
  - `uncertain_count`
  - `total_detections`
- 這段程式沒有產生任何中文句子。
- `backend/app/services/reports.py:60-70`：每一筆清單資料的欄位只有 `inspection_id`、`created_at`、`list_id`、`expected_code`、`result`（代碼）、`detection_count`、`unseen_count`、`details`。已經沒有 `summary` 字串。
- 中文句子只剩 `reports_helpers.py:147-166` 的 `format_csv_summary`。它只被 `reports.py:193` 寫入 CSV 報表檔時使用，不會出現在 JSON API 回應裡。`reports.py:202` 的 `"summary"` 是統計數字物件，不是展示用字串。
- `backend/app/api/inspections.py:32-48`：路由直接把 service 的結果原樣回傳。

**前端**
- `frontend/src/api/inspections.ts:11-30`：新增 `InspectionDetails` 型別，`InspectionRowItem.details` 用的就是這個型別，已經沒有 `summary` 欄位。
- `frontend/src/i18n/zh-TW.ts:114-152`：由 `formatDetails(details)` 在前端組出中文句子。
- `frontend/src/pages/InspectionsPage.tsx:211`：畫面顯示用的是 `{copy.formatDetails(row.details)}`。

```
$ grep -rn "summary" frontend/src --include=*.ts --include=*.tsx | grep -v "Summary\b"
→ 只找到 summaryAria / CSS class / summary 統計物件，沒有任何 row.summary
```

---

## 2.（原不通過 #2）`test_stage4_readonly.py` 與執行日期無關 —— **通過**

- `backend/tests/test_stage4_readonly.py:62-66`：today、week、month 三個期間現在只檢查回應狀態碼是 200，不再要求一定要有資料。
- `:69-79`：改用 `start_date=2020-01-01&end_date=2099-12-31` 查詢，再檢查以下幾點：
  - `total >= 1`
  - 回應中**沒有** `summary` 欄位（`assert "summary" not in row0`）
  - `details` 的欄位型別正確
- `:85-90`：報表下載也改用同一段固定日期區間。
- `:92-94`：用 2020-01-01～2020-01-02 驗證「這段期間沒有紀錄」時回傳 404 和 `no_inspections_in_range`。
- r2 日誌第 3038–3142 行確實有這次新測試的執行紀錄：

```
$ sed -n '3038,3142p' docs/evidence/stage-4-r2-app.log | grep -E "2099-12-31|reports.generate"
... [API GET /api/inspections]: input={query={start_date='2020-01-01', end_date='2099-12-31', ...}} ... status_code=200
... [service.reports.list_inspections]: input={period='2020-01-01_2099-12-31', page=1}, output={total=1, returned=1}
... [service.reports.generate]: ... filename='inspection_report_2020-01-01_2099-12-31_20261203_004706.csv', total_rows=1
```

- 我沒有自己重跑 pytest。這個測試會啟動 lifespan，也會寫入真實的 `data/reports/` 和 `logs/`，違反本次「不得寫入」的規則。所以「20 passed」這個結果只有日誌可以佐證，我沒有親自重現。
- 補充觀察（不算不通過）：第 90 行的 `"W-0002" in csv_text` 依賴資料庫裡現有的資料，但和執行日期無關。

---

## 3. 4 項小問題與靜態規則

**3-a `InspectionsPage.tsx` 已無全形括號，靜態檢查也涵蓋全形標點：通過**

```
$ grep -rnP '[\x{3000}-\x{303F}\x{4E00}-\x{9FFF}\x{FF00}-\x{FFEF}]' frontend/src --include=*.tsx frontend/src/api
grep exit=1   （無任何符合）
$ grep -n '[（）]' frontend/src/pages/InspectionsPage.tsx
exit=1        （無符合）
```

- 分頁文字已移到 `zh-TW.ts:109-110` 的 `formatSummary`，`InspectionsPage.tsx:220` 改為呼叫它。
- 測試裡的檢查規則在 `test_stage4_readonly.py:104`：`re.compile(r"[\u3000-\u303F\u4e00-\u9fff\uFF00-\uFFEF]")`，已包含全形標點。

**3-b tsc 型別檢查：通過**
- 先確認了兩件事，代表這條指令不會寫檔：
  - `tsconfig.json` 設有 `"noEmit": true`，也沒有 `incremental`。
  - 既有的 `tsconfig.tsbuildinfo` 修改時間在執行前後都相同。

```
$ stat -c '%y' frontend/tsconfig.tsbuildinfo   → 2026-12-03 00:46:31.2055437（執行前後相同）
$ npx --prefix frontend tsc --noEmit -p frontend/tsconfig.json; echo "tsc exit=$?"
tsc exit=0
$ find frontend -path frontend/node_modules -prune -o -newer /tmp/s4r2_marker -print
（無輸出 → 沒有產生新檔案）
```

**3-c 所有檔案都少於 300 行：通過**

```
$ find backend/app frontend/src -type f \( -name '*.py' -o -name '*.ts' -o -name '*.tsx' -o -name '*.css' \) -exec wc -l {} + | sort -n | tail -6
   240 frontend/src/pages/InspectionsPage.tsx
   244 backend/app/services/inspection.py
   258 backend/app/vision/locate.py
   262 backend/app/applog.py
   294 backend/app/db/migrations/versions/0001_initial_schema.py
```

- 最大的檔案是 294 行，全部都少於 300 行。
- 本次相關檔案的行數：

| 檔案 | 行數 |
|---|---|
| `reports.py` | 210 |
| `reports_helpers.py` | 166 |
| `api/inspections.ts` | 118 |
| `zh-TW.ts` | 212 |
| `ClassesPage.tsx` | 214 |
| `errors.py` | 138 |
| `test_stage4_readonly.py` | 123 |

**3-d 樣本照片標題：通過**
- `zh-TW.ts:55` 為 `samplesTitle: "樣本照片"`，由 `ClassDetailCard.tsx:77` 使用。
- 另外一處 `zh-TW.ts:168` 的「代表照片」是佔位頁的副標題，不是樣本照片格的標題，所以不受影響。

**3-e 沙箱錯誤提示：通過**
- `backend/app/errors.py:122-125`：`invalid_file_path` 的提示是 `hint="僅允許讀取系統資料目錄內的檔案"`，HTTP 403。
- 全專案搜尋「僅允許讀取」只找到這一處。

**3-f `ClassesPage.tsx` 防止舊請求覆蓋新結果：通過**
- `ClassesPage.tsx:33` 宣告 `const detailReqSeq = useRef<number>(0);`。
- `:65` 每次載入時遞增：`const reqId = ++detailReqSeq.current;`。
- `:70`、`:74`、`:81` 分別在寫入詳情、寫入錯誤、清除載入中之前，都先確認 `reqId === detailReqSeq.current`。
- 所以舊請求晚回來時不會再覆蓋新的詳情。

---

## 4. 證據檔 r2：SHA-256、逐字比對與秘密檢查

**4-a SHA-256：通過**

```
$ sha256sum docs/evidence/stage-4-r2-app.log
83eee25b762575afc77c5a86585d2aed2f5d6f4229c68a89e04d4eb837ca72cd  docs/evidence/stage-4-r2-app.log
```

- 這個值與 `docs/test-report.md:18`（總表）和 `:390`（4.3 節）記錄的完全相同。
- 第一版證據檔 `stage-4-app.log` 的雜湊仍是 `feb3f604…3fca7`，與 `:17`、`:331` 一致，沒有被改動。

**4-b 前 3,037 行與第一版證據檔一致：通過**

```
$ wc -l docs/evidence/stage-4-r2-app.log docs/evidence/stage-4-app.log logs/app.log
   3148 stage-4-r2-app.log   3037 stage-4-app.log   3148 logs/app.log
$ cmp <(head -n 3037 docs/evidence/stage-4-r2-app.log) docs/evidence/stage-4-app.log; echo $?
0
$ cmp docs/evidence/stage-4-r2-app.log logs/app.log; echo $?
0
```

- r2 證據檔與目前真實的 `logs/app.log` 完全相同，表示證據檔就是真實的日誌。

**4-c sed 片段與 4.3 節逐字比對：通過**

```
$ sed -n '3143,3148p' docs/evidence/stage-4-r2-app.log
2026-12-03 00:47:27.141 | INFO | - | [startup versions_and_config]: input={config={... app_encryption_key_configured=True, anthropic_env_configured=True, ...}}, output={python='3.11.18', ...}, elapsed=0ms
2026-12-03 00:47:27.479 | INFO | - | [startup db_ready]: ... elapsed=337.8ms
2026-12-03 00:47:31.549 | INFO | 9217567d | [API GET /api/inspections]: input={query={period='today'}}, output={phase='enter'}, elapsed=0ms
2026-12-03 00:47:31.569 | INFO | 9217567d | [service.reports.list_inspections]: input={period='today', page=1}, output={total=1, returned=1}, elapsed=9.2ms
2026-12-03 00:47:31.570 | INFO | 9217567d | [API GET /api/inspections]: input={query={period='today'}}, output={status_code=200}, elapsed=21.7ms
2026-12-03 00:47:31.735 | INFO | - | [shutdown]: input=(), output={status='stopped'}, elapsed=0ms
```

- 我把 test-report 4.3 節「日誌片段（原樣貼上）」的程式碼區塊取出成 `/tmp/s4r2_snip.txt`（6 行），再與上面的輸出比對：

```
$ diff <(sed -n '3143,3148p' docs/evidence/stage-4-r2-app.log) /tmp/s4r2_snip.txt; echo $?
0   （逐字完全相同）
```

- 報告裡 Live 檢查的 `X-Request-Id: 9217567d`，與日誌第 3145–3147 行的請求編號一致。

**4-d 金鑰與密碼外洩檢查：通過**

```
$ grep -nEi "sk-ant-|nvapi-|AIza…|hf_…|password=|postgres://user:pw@|Bearer …|(api_key|token|secret)=['\"][^'\"\[]" \
    docs/evidence/stage-4-r2-app.log docs/test-report.md | grep -v REDACTED | wc -l
0
```

- 原始搜尋找到的 `api_key=` 全都是 `[REDACTED]`，例如 `[test.redaction]` 測試列。
- 我也拿 `.env` 裡的真實值直接比對。腳本只印出變數名稱、長度和出現次數，不印出值本身：

```
ANTHROPIC_API_KEY  len=106 r2log=0 test-report=0
NVIDIA_API_KEY     len=70  r2log=0 test-report=0
GOOGLE_API_KEY     len=39  r2log=0 test-report=0
APP_ENCRYPTION_KEY len=44  r2log=0 test-report=0
POSTGRES_PASSWORD  len=24  r2log=0 test-report=0
HF_TOKEN           （空值，不適用）
```

- 日誌裡只記錄 `*_configured=True` 這類旗標，沒有任何秘密值。

---

## 補充觀察（不影響判定）

1. `test_stage4_readonly.py` 仍然會寫入真實的 `data/reports/` 和 `logs/`。產生的 CSV 會在 `finally` 區塊裡清掉，但日誌留著。上次審查已提過這點，這次沒有變。
2. `test_stage4_readonly.py:122` 用 `line.split("//")[0]` 排除註解。如果同一行前面有 `http://` 這類字串，該行後半段就不會被檢查到。目前沒有造成漏判。
3. CSV 報表的「說明」欄仍由後端組成中文（`format_csv_summary`）。CSV 是報表產物，不是 API 回應，所以不違反 SPEC 3.2.2 對 API 的要求。

---

## 審查總結

| # | 項目 | 判定 |
|---|---|---|
| 1 | （原不通過 #1）`/api/inspections` 回傳純結構化 `details`，由前端 `zh-TW.ts` 組字 | **通過** |
| 2 | （原不通過 #2）`test_stage4_readonly.py` 改用固定起訖日期，與執行日期無關 | **通過** |
| 2' | r2 版 pytest「20 passed」由我親自重跑 | **無法驗證**（會寫入 `logs/` 和 `data/reports/`，違反唯讀規則；日誌第 3038–3142 行可佐證） |
| 3-a | `InspectionsPage.tsx` 無全形括號，靜態檢查規則含全形標點 | **通過** |
| 3-b | `tsc --noEmit` 通過（exit 0，沒有產生新檔） | **通過** |
| 3-c | 全部檔案少於 300 行（最大 294） | **通過** |
| 3-d | 樣本照片格標題改為「樣本照片」 | **通過** |
| 3-e | `errors.py` 沙箱提示改為「僅允許讀取系統資料目錄內的檔案」 | **通過** |
| 3-f | `ClassesPage.tsx` 加上 `detailReqSeq`，防止舊請求覆蓋新結果 | **通過** |
| 4-a | r2 證據檔 SHA-256 與 test-report 記錄一致 | **通過** |
| 4-b | r2 前 3,037 行與 `stage-4-app.log` 相同，且與 `logs/app.log` 完全一致 | **通過** |
| 4-c | `sed -n '3143,3148p'` 與 4.3 節逐字相同 | **通過** |
| 4-d | 沒有金鑰或密碼外洩 | **通過** |

**不通過：0 項。無法驗證：1 項**（親自重跑 pytest，因為受唯讀規則限制）。
