# 第 7 步複審 r3 審查報告：新類別核准

**結論：上次唯一不通過的 `4-5a` 已修好，這次 5 項全部通過。** 重跑前後資料庫、`data/uploads/` 和 `logs/app.log` 都沒有變化。我沒有改動任何專案檔、上傳檔或資料庫資料。查庫一律在唯讀交易中進行（`SET TRANSACTION READ ONLY` 後 `ROLLBACK`），測試日誌與自寫腳本都放在 `/tmp/rev7r3_*`。

---

## 項目 1：`4-5a` 磁碟暫存檔清理與前後一致性

### 1-1 程式碼檢查：通過

`wc -l backend/tests/test_stage7_candidates.py` 的結果是 **295**，小於 300。`:268` 的行數檢查也涵蓋這個檔案本身。

`no_merge_target` 回滾測試在 `backend/tests/test_stage7_candidates.py:212-235`：

| 要求 | 位置與內容 | 結果 |
|---|---|---|
| 具名接回 `temp_upload_path` | `:216` 先設 `temp_upload_path: Path \| None = None`；`:218-220` 寫成 `cand_nm, _dn, _in, temp_upload_path = create_temp_candidate(rb_db, similarity=0.3, near_class_id=active_cid)` | 通過 |
| `rb_cand.nearest_class_id` 設為 `None` | `:221-223` 用 `rb_db.get(Candidate, cand_nm)` 取出，斷言不是 `None`，再設 `rb_cand.nearest_class_id = None` | 通過 |
| 內層 `finally:` 刪檔 | `:231-235` 是內層 `finally:`，依序做 `if temp_upload_path is not None: temp_upload_path.unlink(missing_ok=True)`、`rb_db.close()`、`tx.rollback()` | 通過 |

補充說明：
- 檔案確實寫進這個專案的 `data/uploads`。`create_temp_candidate` 在 `backend/tests/stage5_helpers.py:131-140` 把 PNG 寫到 `settings.data_path / "uploads/test_cand_*.png"`，我實際解析出的 `data_path` 是 `/mnt/c/Users/martin/smart-process-system-2026fall-final/data`。
- 資料庫不會留下紀錄。`make_rollback_session_factory`（`stage5_helpers.py:234-240`）的 `commit()` 只做 `flush()`，資料最後由 `tx.rollback()` 整筆退回。

### 1-2 重跑前後雙重查驗：通過

**重跑前：**
```
$ ls -la data/uploads/
total 0
drwxr-xr-x 1 martin martin 4096 Dec  3 10:21 .
drwxr-xr-x 1 martin martin 4096 Dec  3 01:01 ..
$ find data/uploads -type f | wc -l
0
$ sha256sum logs/app.log docs/evidence/stage-7-r3-app.log
9cced0023fe3fa85d1690583d46ccdc42fecb02744f4227432de6e057fc539a8  logs/app.log
9cced0023fe3fa85d1690583d46ccdc42fecb02744f4227432de6e057fc539a8  docs/evidence/stage-7-r3-app.log
$ ... python /tmp/rev7r3_scripts/counts.py   # 唯讀交易
active_cls=24 samples=576 cands=0 convs=0 msgs=0 insps=1 tool_calls=449 approvals=82
(extra) max_call_id=473 max_approval_id=93 uploaded_imgs=1 detections=1 cand_imgs=0
```

**執行測試：**
```
$ mkdir -p /tmp/rev7r3_logs && LOG_DIR=/tmp/rev7r3_logs PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=backend backend/.venv/bin/python -m pytest -p no:cacheprovider backend/tests/test_stage7_candidates.py -v
test_stage7_candidates_list_filter_detail_and_validation PASSED [ 33%]
test_stage7_approve_merge_reject_and_approval_sync PASSED       [ 66%]
test_stage7_line_limits_and_frontend_rules PASSED               [100%]
======================== 3 passed, 1 warning in 28.51s =========================
pytest_rc=0
```
唯一的警告是 Starlette 的 `httpx` 棄用提示，與本次修補無關。測試日誌寫到 `/tmp/rev7r3_logs/app.log`，共 130 行。

**重跑後：**
```
active_cls=24 samples=576 cands=0 convs=0 msgs=0 insps=1 tool_calls=449 approvals=82
(extra) max_call_id=473 max_approval_id=93 uploaded_imgs=1 detections=1 cand_imgs=0
$ diff /tmp/rev7r3_before.txt /tmp/rev7r3_after.txt → COUNTS_IDENTICAL
$ ls -la data/uploads/
total 0
drwxr-xr-x 1 martin martin 4096 Dec  3 10:22 .
drwxr-xr-x 1 martin martin 4096 Dec  3 01:01 ..
files=0
$ sha256sum (兩檔) → 9cced002…c539a8，diff 結果 SHA_IDENTICAL
$ find data -name 'test_cand_*' -o -name 'test_s5_*'     → 無輸出
$ find data -newer <基準檔> -type f                       → 無輸出
$ git status --porcelain                                  → 與對話開始時的快照相同
```

- **資料庫**：8 項計數完全相同，額外比對的 `max_call_id`、`max_approval_id`、`uploaded_imgs`、`detections`、`cand_imgs` 也相同。
- **磁碟**：`data/uploads/` 重跑前後都是 **0** 個檔案，整個 `data/` 底下也找不到殘留的 `test_cand_*` 或 `test_s5_*`。
- **日誌**：`logs/app.log` 雜湊不變。
- 唯一的變化是 `data/uploads/` 目錄的修改時間從 10:21 變成 10:22。原因是測試建檔後又刪除，這是預期行為，不是殘留。

---

## 項目 2：報告、雜湊、逐字比對與 `REC-018`

### 2-1 `docs/test-report.md` 頂部清單：通過

`docs/test-report.md:27`：
```
| 階段 7（複審 r3 磁碟清理） | `docs/evidence/stage-7-r3-app.log` | `9cced0023fe3fa85d1690583d46ccdc42fecb02744f4227432de6e057fc539a8` |
```
第 7.5 節 `:1524` 寫的是同一個雜湊。

### 2-2 雜湊與逐字比對：通過

- `sha256sum docs/evidence/stage-7-r3-app.log` 的結果是 `9cced0023fe3fa85d1690583d46ccdc42fecb02744f4227432de6e057fc539a8`，和報告一致。這個檔案共 9351 行。
- 第 7.5 節的取出指令在 `:1525`，程式碼區塊在 `:1528`–`:1659`，內容是第 1529–1658 行，共 130 行。

```
$ sed -n '9222,9351p' docs/evidence/stage-7-r3-app.log > /tmp/rev7r3_evi.txt
$ sed -n '1529,1658p' docs/test-report.md > /tmp/rev7r3_rep.txt
$ wc -l → 130 / 130
$ diff /tmp/rev7r3_evi.txt /tmp/rev7r3_rep.txt → VERBATIM_IDENTICAL
```

- **範圍正確**：取出段的時間從 `10:21:02.557` 到 `10:21:04.008`，第 9351 行就是檔尾。前一行（9221）屬於 10:15 那次舊執行，所以這段剛好是完整的一次 r3 執行。
- **request_id 無遺漏、無多餘**：取出段裡實際出現 12 個不同的 `request_id`，和 `:1526` 列出的 12 個逐一比對，缺少 0 個、多出 0 個。
- **10 個 HTTP request_id 都完整收錄**：它們在整份證據檔中的所有行都在取出段內，例如 `33d1f0b7` 共 10 行，取出段也是 10 行。
- `pytest-s7-query` 和 `pytest-s7-actions` 是固定的 request_id，以前幾次執行也用過。所以它們在全檔的行數（87、172）比取出段多（29、61），屬於正常情況。

**`.env` 金鑰洩漏檢查：通過。** 我用 `/tmp/rev7r3_scripts/secretscan.py`（以 `-I` 執行，不印出任何值）讀取 `.env` 中名稱含 KEY、PASSWORD、TOKEN、API、SECRET 或 DATABASE_URL 的 8 個實際值，以及連線字串中的密碼，逐一比對三個檔案：
```
docs/evidence/stage-7-r3-app.log checked_keys=8 LEAKS=none
docs/test-report.md              checked_keys=8 LEAKS=none
docs/record.md                   checked_keys=8 LEAKS=none
```
另外用常見金鑰格式（`sk-ant`、`nvapi-`、`AIza`、`hf_`、含密碼的 DSN）搜尋，0 筆命中。日誌裡的 startup 行只寫了 `*_configured=True`，以及不含密碼的 `database_target='127.0.0.1:28432/part_inspector'`。

### 2-3 `docs/record.md` `REC-018`：通過

- 標題在 `docs/record.md:127`。
- `:137`（解決方式第 4 點）寫的是：「改寫 `backend/tests/test_stage7_candidates.py`（295 行）……並於 `finally:` 刪除……`no_merge_target` 回滾測試產生的 `data/uploads/test_cand_*.png`（同時清除殘留孤兒上傳檔，確保資料庫與磁碟皆零殘留）」。295 行與我實測的行數一致。
- `:138`（證據）寫的是：「獨立修補重跑 `test_stage7_candidates.py` **3 passed** (`29.15s`) 且資料庫前後零殘留……與 `data/uploads/` 0 個檔案」，並列出 `stage-7-r3-app.log`。

兩個小建議，不影響判定：
- `REC-018` 的「問題」段只寫到 `stage-7.md` 的審查，沒有另外列出 `stage-7-r2.md` 的 `4-5a`。修正內容已寫在解決方式中。
- 第 7.5 節 `:1523` 的 `pytest` 指令沒有 `LOG_DIR`。這和證據檔是從 `logs/app.log` 產生的情況相符。

---

## 審查總結

| 項目 | 結果 |
|---|---|
| 1-1 `test_stage7_candidates.py` 為 295 行（小於 300）；`temp_upload_path` 具名接回、`nearest_class_id = None`、內層 `finally:` 執行 `unlink(missing_ok=True)` | **通過** |
| 1-2 重跑前後：資料庫 8 項計數不變（24/576/0/0/0/1/449/82）、`data/uploads/` 前後都是 0 個檔案、`logs/app.log` 雜湊不變、`pytest` 3 passed | **通過** |
| 2-1 `test-report.md:27` 收錄 `stage-7-r3-app.log` 與正確的 SHA-256 | **通過** |
| 2-2 證據檔雜湊相符、第 7.5 節 130 行逐字比對一致、12 個 `request_id` 無遺漏無多餘、無 `.env` 金鑰洩漏 | **通過** |
| 2-3 `REC-018`（`record.md:137-138`）已寫明 295 行與磁碟零殘留 | **通過** |

- **不通過**：無
- **無法驗證**：無
