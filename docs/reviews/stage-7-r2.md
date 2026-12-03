# 第 7 步複審 r2 審查報告（新類別核准）

**結論：上次的兩個問題都修好了，資料庫也確實沒留下任何東西，指定的檢查全部通過。但我重跑測試時發現一個新的清理漏洞：每跑一次，`data/uploads/` 就會多一個測試圖檔，不會被刪掉。這不是資料庫殘留，但同樣屬於「測試清理」的範圍。**

我沒有修改任何專案檔案或資料庫資料。日誌、建置產物和我寫的唯讀腳本都放在 `/tmp/rev7r2_*`。`docs/reviews/stage-7-r2.md` 目前是空檔（0 位元組），我沒有寫入，完整報告只印在這裡。

---

## 1. `4-5` 第 7 步測試清理與覆蓋完整度

### 1-1 檔案行數：通過
- `wc -l backend/tests/test_stage7_candidates.py` 輸出 `287`，小於 300。

### 1-2 `finally:` 刪除自建的 `Approval` 與 `ToolCall`：通過
- 自建位置在 `test_stage7_candidates.py:148-167`：兩筆 `ToolCall(status="held")` 和兩筆 `Approval(status="pending")`，ID 記在 `syn_calls` 和 `syn_approvals`。
- 刪除位置在 `finally:` 區段 `:228-243`。
  - 先刪 `Approval`（`:231-235`），接著 `db.flush()`（`:236`）。
  - 再刪 `ToolCall`（`:237-241`）。
  - 最後呼叫 `commit_and_log(db, pending_audit_logs)`（`:242-243`）。順序正確。
- 我的執行日誌 `/tmp/rev7r2_logs/app.log` 證實了這個順序：
  ```
  10:18:12.999 [db insert tool_call] pk=478 / pk=479
  10:18:12.999 [db insert approval]  pk=98  / pk=99
  10:18:13.345 [db delete approval]  pk=98  / pk=99
  10:18:13.345 [db delete tool_call] pk=478 / pk=479
  ```

### 1-3 覆蓋補齊：通過

| 要求 | 位置 | 判定 |
|---|---|---|
| 動態 `before_active_cls` | `:127-129` 先查使用中類別數，`:198` 斷言 `class_count == before_active_cls + 1`。舊的寫死 `== 25` 已移除。 | 通過 |
| 指定 `class_id` 合併 | `:181` `json={"class_id": active_cid}`；`:185` 檢查 `class_id`；`:186` 檢查 `sample_count == before_samples + 1`；`:209-210` 檢查原型的 `sample_count`。 | 通過 |
| 「不建立」不改變類別與樣本數 | 「不建立」按鈕對應 reject（`i18n/candidates.ts:76`）。`:189-191` 先取類別與樣本總數，`:193` 呼叫 reject，`:200-202` 斷言兩個總數都沒變。 | 通過 |
| `no_merge_target` | `:212-227` 用 `make_rollback_session_factory(conn)` 在可回滾的交易中清空原型表，斷言 `exc.code == "no_merge_target"` 且 `status_code == 400`，最後 `tx.rollback()`。 | 通過 |
| reject 同步關閉 | `:207-208` 斷言 `approval.status == "rejected"`、`tool_call.status == "denied"`，且 `error_reason == ERR_APPROVAL_DENIED.message`。這就是 `approved=False` 那條路徑。 | 通過 |

### 1-4 重跑前後雙重查庫：資料庫零殘留，通過

查庫一律在唯讀交易中進行（`SET TRANSACTION READ ONLY` 後 `ROLLBACK`），腳本是 `/tmp/rev7r2_scripts/counts.py`。

**重跑前：**
```
sha256: logs/app.log                     16fd44491021b1be972da60f71c71284e97339fef69e9e5d8b3113ad24ff86a1
sha256: docs/evidence/stage-7-r2-app.log 16fd44491021b1be972da60f71c71284e97339fef69e9e5d8b3113ad24ff86a1
active_cls=24 samples=576 cands=0 convs=0 msgs=0 insps=1 tool_calls=449 approvals=82
(另查) max_call_id=473 max_approval_id=93 uploaded_imgs=1 detections=1
```

**執行指令：**
```
mkdir -p /tmp/rev7r2_logs && LOG_DIR=/tmp/rev7r2_logs PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=backend backend/.venv/bin/python -m pytest -p no:cacheprovider backend/tests/test_stage7_candidates.py -v
→ test_stage7_candidates_list_filter_detail_and_validation PASSED
→ test_stage7_approve_merge_reject_and_approval_sync PASSED
→ test_stage7_line_limits_and_frontend_rules PASSED
→ 3 passed, 1 warning in 28.15s   pytest_rc=0
```

**重跑後：**
```
sha256 兩檔皆為 16fd4449…ff86a1（不變）
diff before.txt after.txt → COUNTS_IDENTICAL
active_cls=24 samples=576 cands=0 convs=0 msgs=0 insps=1 tool_calls=449 approvals=82
```

- 8 項計數完全一樣，`tool_calls` 和 `approvals` 都沒有新增。
- 另外 4 項輔助計數也沒變，包括最大 ID。
- `logs/app.log` 的雜湊沒變，表示 `LOG_DIR` 確實把日誌導到了別處。

### 1-5 新發現：每次執行都在磁碟留下一個圖檔，不通過

- **原因：** `test_stage7_candidates.py:217` 在可回滾的交易中呼叫 `create_temp_candidate(...)`。這個輔助函式（`stage5_helpers.py:136-140`）會實際把 `data/uploads/test_cand_<hex>.png` 寫到磁碟。回滾只撤銷資料庫，不會刪檔。回傳的路徑被丟給了 `_pn`，之後沒有 `unlink`。
- **實測：** 比較上傳目錄重跑前後的清單：
  ```
  diff uploads_before uploads_after
  > test_cand_7a077ea3.png   (640707 B, mtime 10:18:13.329，正是我這次執行)
  ```
- 目錄裡原本就有 `test_cand_4aa9803f.png`（10:15:42）和 `test_cand_e3fa9aa7.png`（10:16:33）。時間分別對上開發者的全套測試和隔離重跑。另外還有一個較早的 `test_s5_c5cdec63.png`（01:01）。
- **影響：** 每跑一次就多約 640 KB 的孤兒檔。資料庫裡沒有對應紀錄，所以不影響資料庫計數，但測試清理並不完整。
- **建議修法：** 在 `:225` 的內層 `finally:` 加上 `_pn.unlink(missing_ok=True)`，把 `_pn` 改成具名變數，並刪除既有的孤兒檔。
- 型別附註：`:217` 傳入 `near_class_id=None`，但輔助函式的型別標註是 `int`。執行沒問題，只是標註不一致。
- 我這次產生的 `test_cand_7a077ea3.png` 依「不得修改」規則**沒有刪除**。

**`4-5` 判定：**
- 資料庫清理、刪除順序、覆蓋補齊：**通過**。
- 新發現 `4-5a` 磁碟檔案殘留：**不通過**。

---

## 2. `4-3` 前端型別與建置：通過

```
./frontend/node_modules/.bin/tsc --noEmit -p frontend/tsconfig.json
→ tsc_rc=0（無輸出）

npm --prefix frontend exec vite build -- frontend --outDir /tmp/rev7r2_dist --emptyOutDir
→ ✓ 62 modules transformed.
→ /tmp/rev7r2_dist/index.html 0.75 kB；assets/index-DMjgmlMH.css 26.99 kB；assets/index-DRxAYrYd.js 201.17 kB
→ ✓ built in 764ms   vite_rc=0
```

- 專案內 `frontend/dist` 的修改時間仍是 `09:59:17`，沒有被改到。
- `tsconfig.tsbuildinfo` 也沒變。
- `frontend/` 目錄本身的修改時間有更新，那是 vite 執行時暫存的設定檔造成的；目錄裡沒有多出任何檔案。

---

## 3. 報告、雜湊、逐字比對與 REC-018

### 3-1 報告頂部清單：通過
- `docs/test-report.md:26` 寫著 `| 階段 7（複審 r2 清理修補） | docs/evidence/stage-7-r2-app.log | 16fd44491021b1be972da60f71c71284e97339fef69e9e5d8b3113ad24ff86a1 |`。
- `:1424` 記載的 SHA-256 也相同。

### 3-2 雜湊：通過
- `sha256sum docs/evidence/stage-7-r2-app.log` 輸出 `16fd44491021b1be972da60f71c71284e97339fef69e9e5d8b3113ad24ff86a1`，和報告一致。
- 證據檔有 `9221` 行。

### 3-3 第 7.4 節逐字比對：通過
- 日誌取 `sed -n '9134,9221p'`，報告取 7.4 節程式碼區塊的內容 `:1430-1517`（框線在 `:1429` 和 `:1518`）。
- 兩邊都是 88 行，`diff` 顯示 `DIFF_IDENTICAL`，`cmp` 顯示 `CMP_IDENTICAL`。

### 3-4 6 個 request_id：通過，0 遺漏、0 多餘
- 片段內各 ID 的行數：`pytest-s7-actions` 61、`92250b77` 10、`47caa859` 7、`021d1357` 6、`a4b05be6` 2、`acf47de0` 2。
- 和 `:1427` 列出的清單比對，遺漏 0、多餘 0。
- 這 5 個隨機 ID 在整個證據檔裡的行數和片段內完全相同，所以沒有截掉任何一行。
- 附註：`pytest-s7-actions` 在整個證據檔中共有 111 行。另外 50 行在 `8283-8304`、`8330-8357`，時間是 `10:00:59`，是修補前那次執行留下的，不屬於 r2 這次。

### 3-5 `.env` 金鑰洩漏：通過
- 用 `/tmp/rev7r2_scripts/leak.py`（`python -I` 執行）取出 6 個機密值，分別到證據檔、`test-report.md`、`record.md` 和我的 `/tmp` 日誌中搜尋，全部 `hits: 0`。
- 6 個機密是 ANTHROPIC/NVIDIA/GOOGLE 的 API 金鑰、`EMBEDDING_API`、`APP_ENCRYPTION_KEY` 和 `POSTGRES_PASSWORD`。
- 另用 `grep -cE "sk-ant-|nvapi-|AIza"` 搜尋常見金鑰前綴，結果是 0。

### 3-6 `REC-018`：通過，但有一處記載不完整
- 位置在 `docs/record.md:127-138`。
- 記載的 16 個檔案行數全部和實測一致：
  - 前端：`useCandidatesPage.ts` 173、`CandidatesPage.tsx` 203、`CandidateDetailPanel.tsx` 238、`api/candidates.ts` 121、`i18n/candidates.ts` 114、`zh-TW.ts` 217、`candidates.css` 286、`tokens.css` 109、`App.tsx` 110、`main.tsx` 17。
  - 後端：`errors.py` 234、`services/candidate.py` 290、`candidate_queries.py` 297、`api/candidates.py` 56、`verify_stage7_browser.py` 263、`test_stage7_candidates.py` 287。
- 記載的符號都存在：`errors.py:217/223`；`candidate.py:62/202/268`。
- `:138` 說「資料庫前後零殘留（`tool_call=449, approval=82` 不變）」，就資料庫而言屬實。但沒有提到每次執行都會在磁碟留下一個上傳檔（見 1-5）。

---

## 審查總結

**通過**
- 4-5：測試檔 287 行，少於 300。
- 4-5：`finally:` 先刪 `Approval`、`flush`，再刪 `ToolCall`，最後 `commit_and_log`（`:228-243`）。
- 4-5：覆蓋補齊，包括動態 `before_active_cls`、指定 `class_id` 合併、「不建立」不改變類別與樣本數、`no_merge_target`（`make_rollback_session_factory`）、reject 同步關閉。
- 4-5：重跑前後 8 項資料庫計數完全不變，`tool_calls`/`approvals` 零新增；`logs/app.log` 雜湊不變；`pytest` 3 passed。
- 4-3：`tsc_rc=0`；照原指令的 vite build `vite_rc=0`（62 modules）。
- 報告頂部清單收錄 `stage-7-r2-app.log` 與正確 SHA-256。
- 證據檔雜湊一致。
- 第 7.4 節 88 行逐字比對一致，6 個 request_id 0 遺漏、0 多餘。
- 沒有洩漏 `.env` 金鑰。
- `REC-018` 的行數與符號記載和實測相符。

**不通過**
- 4-5a（新發現）：`test_stage7_candidates.py:217` 的 `no_merge_target` 測試每跑一次就留下一個 `data/uploads/test_cand_*.png`，資料庫回滾刪不到它。目前已累積 3 個，其中 `test_cand_7a077ea3.png` 是我這次執行產生的，依規則沒有刪除。另有一個較早的 `test_s5_c5cdec63.png`。建議在內層 `finally:` 加上 `_pn.unlink(missing_ok=True)`，並清掉既有的孤兒檔。

**無法驗證**
- 無。
