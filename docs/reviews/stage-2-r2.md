# 第 2 步 r2 複審報告（失敗日誌紀錄與附註）

**結論：上一輪 5-c 的不通過項已經修好，這次沒有新的不通過項。** 只有一項無法驗證：我沒有跑完整的 `pytest -v`，所以「12 passed」沒有親眼確認。原因是這次在 plan（唯讀）模式下執行，而完整測試會寫入 `logs/app.log`。我改跑 `pytest --collect-only`，確認共 12 項測試，而且跑完後日誌沒有變動。

我沒有修改任何專案檔案。比對用的暫存檔 `/tmp/claude_rv2_*.txt` 用完已刪除。依 plan 模式的要求寫了一份計畫檔，放在 `~/.claude/plans/` 底下，那是唯一寫入的檔案。

---

## 1. 匯入失敗的錯誤紀錄與 traceback（SPEC 3.3 規則 8）

SPEC 第 252 行原文：「8. 錯誤一律附 traceback；被接住並轉成白話訊息的錯誤也要記原始錯誤。」

### 1-a `import_tless.py` 外層的 `except`：**通過**
- `backend/scripts/import_tless.py:56`：`try:` 包住整段匯入流程，從第 57 行的 `start` 到第 194 行的 `return summary`。
- 第 195–198 行：
  ```python
  except Exception as exc:
      db.rollback()
      log_error("job.import_tless.error", {"data_dir": str(data_dir)}, exc, (time.perf_counter() - t0) * 1000)
      raise
  ```
- 第 199–201 行：`finally` 會關閉連線，並重設 `request_id`。
- `log_error` 的定義在 `backend/app/applog.py:201-213`，輸出格式是 `[stage]: input=…, error=類型: 訊息, elapsed=…`，用 `logger.error` 寫入。r2 日誌第 973–976 行有完整 traceback，證明它真的會印出 traceback（見 3-b）。
- 附註（不影響判定）：第 45–55 行的 `setup_logging()`、`get_settings()`、`get_session_factory()()` 在 `try` 外面。如果在這幾步就失敗，例如設定檔有錯，不會寫入 `ERROR`。

### 1-b 新增的測試 `test_import_tless_logs_error_with_traceback_on_failure`：**通過**（附 1 點說明）
- 位置：`backend/tests/test_stage2_data.py:102-121`。
- 測試先建立一個不存在的路徑 `tmp_path / "missing_data"`，再呼叫 `run_import(data_dir_override=missing_dir)`，預期會拋出 `FileNotFoundError`（第 108–112 行）。
- 這個例外在 `import_tless.py:59-60` 的目錄檢查就會拋出，位置在 `seed_initial_data` 和任何資料庫寫入之前，所以不會碰到資料庫。
- 第 119–121 行檢查日誌裡有 ` | ERROR | job-import-tless | [job.import_tless.error]: `、`FileNotFoundError:` 和 `Traceback (most recent call last):` 三段文字。
- **說明（測試不夠嚴謹，不是不通過）**：這三個檢查是對整個 `app.log` 做字串比對，沒有只看這次測試新增的行。現在日誌第 972 行已經有一筆舊的 ERROR，所以就算之後有人把第 195–198 行的 `except` 刪掉，這個測試在這台機器上還是會通過。建議改成記錄測試前的檔案大小或行數，只檢查新增的部分。另外，這個測試只驗證「寫日誌」，沒有驗證「已有待寫入資料時 `rollback` 會生效」。

### 1-c 親自執行 pytest 並確認 12 passed：**無法驗證**
plan 模式只允許唯讀操作，完整的 pytest 會寫入 `logs/app.log`（`test.redaction`、`/api/health`、`job.import_tless.error` 等），所以沒有執行。我改跑不會執行測試的收集指令：

```
$ wc -l < logs/app.log            → log lines before: 978
$ cd backend && PYTHONDONTWRITEBYTECODE=1 .venv/bin/pytest --collect-only -q -p no:cacheprovider
...
tests/test_stage2_data.py::test_import_tless_logs_error_with_traceback_on_failure
tests/test_stage2_unit.py::test_vision_layer_does_not_import_db_or_api
... (共 12 項)
12 tests collected in 19.05s
$ wc -l < logs/app.log            → log lines after: 978
$ sha256sum logs/app.log          → 1acaa7e4c0dd1234...c78ec512 (未變)
```

- 已確認：測試共 12 項，包含新增的這一項。
- 間接證據：r2 日誌第 960–978 行是 23:59:35 那次 pytest 的紀錄，可以看到階段 1 的測試和新測試的 `job.import_tless.error` 都有跑。
- 沒確認：12 項是不是全部 PASSED。要確認，請在退出 plan 模式後執行 `cd backend && .venv/bin/pytest -v -p no:cacheprovider`。

### 1-d 用 psql 確認資料庫沒被失敗測試破壞：**通過**
在 `BEGIN READ ONLY … ROLLBACK` 的唯讀交易裡執行：
```
 part_class_active | part_class_all | cid_range | sample_image | emb_vits14 | proto | expected_list | expected_item | lid_range
                24 |             24 | 25-48     |          576 |        576 |    24 |            20 |            82 | 2-21
-- 每類樣本數 ≠ 24 的類別：(0 rows)
-- max(part_class.created_at) = 2026-12-02 15:50:49 UTC（= 台北 23:50:49，正式匯入那次）
part_class seq|48    expected_list seq|21    sample_image seq|1152
```
- 筆數是 24 類、576 樣本、20 工單、82 工單品項，與上一輪相同。
- 序號停在 48、21、1152，失敗測試沒有多用掉任何序號。這也符合程式結構：例外發生在任何寫入之前。

---

## 2. 文件與附註

### 2-a `REC-007` 交代第 142–151 行那次中斷的原因：**通過**
- `docs/record.md:47`：「隨後排程腳本自動接續啟動的第二次執行（第 142–151 行，23:50:16）在取第 9 批特徵時因發現前述錯誤而遭手動取消中斷，故兩次未記錄 `ERROR` 或 `done`。」
- 第 48 行補充說明，當時 `import_tless.py` 還沒有用 `log_error` 接住例外。
- 我對照日誌第 142–151 行：1 行 `start`、1 行 `registry.load`、8 行 `extract_embeddings`，之後就沒有下文。這和「取第 9 批時中斷」的說法一致。
- 「手動取消」這件事本身在日誌裡沒有痕跡，只能採信紀錄的文字。

### 2-b `REC-008` 記錄 5-c 的修正：**通過**（附 1 點說明）
- `docs/record.md:52-56`：問題、原因、修正方式（外層 `try/except`、`rollback`、`log_error`、新測試、OQ-011、`mode=1` 用詞）、證據都有寫，內容和程式碼一致。
- **說明**：證據欄引用了 `docs/reviews/stage-2-r2.md`，但這個檔案現在是 **0 bytes**（`wc -c` 結果）。推測是要等本次審查的輸出寫進去。之後請確認它有填上內容。

### 2-c `OQ-009` 的 `mode=1` 用詞：**通過**
- `docs/open-questions.md:43` 已改成「`mode=0` 為零件正放拍攝 648 張 + `mode=1` 為零件翻面後拍攝 648 張」。
- 全文搜尋「下半球」沒有任何結果。

### 2-d `OQ-011` 的 `uncertain` 優先順序與 `visib_fract`：**通過**
- 第 55 行：說明 SPEC 5.7 沒有寫明 `undetermined` 和 `mismatch` 同時出現時的優先順序。
- 第 56 行：說明 `scene_gt.json` 包含被遮住、`visib_fract` 較低的零件。
- 第 57 行的預設做法：只要有 `uncertain` 就先判 `undetermined`；工單用全部實例，第 3 步評測時再留意遮擋的影響。
- 上一輪附註第 1、2、4 點都已補上。
- **還沒處理**（上一輪附註第 3 點，不在這次的檢查範圍內）：清單檔仍然是在 commit 之後才寫入（`import_tless.py:173` commit，第 178 行 `write_text`），而且 `open-questions.md` 和 `record.md` 都沒有記錄。用 `grep '清單檔\|eval_manifest\|commit 之後'` 搜尋，兩份文件都沒有結果。

---

## 3. 日誌證據與誠實度

### 3-a SHA-256：**通過**
```
$ sha256sum docs/evidence/stage-2-r2-app.log
1acaa7e4c0dd123404714ac5862ccc02eed4279faac27c411a787858f78ec512  docs/evidence/stage-2-r2-app.log
$ grep -n 'stage-2-r2-app.log' docs/test-report.md
14:| 階段 2（複審 r2） | `docs/evidence/stage-2-r2-app.log` | `1acaa7e4c0dd123404714ac5862ccc02eed4279faac27c411a787858f78ec512` |
$ sha256sum logs/app.log
1acaa7e4c0dd123404714ac5862ccc02eed4279faac27c411a787858f78ec512  logs/app.log
```
- 證據檔和 `test-report.md` 記載的值相同。
- 證據檔和目前的 `logs/app.log` 也完全相同（都是 978 行）。

另外確認證據檔的延續性：
```
$ cmp -n <size of stage-2-app.log> docs/evidence/stage-2-app.log docs/evidence/stage-2-r2-app.log
r2 log first 948 lines == stage-2-app.log
```
r2 日誌的前 948 行和上一輪的證據檔逐位元組相同，表示是在舊日誌後面接著寫，沒有改過舊內容。

### 3-b `sed -n '971,978p'` 與報告逐字比對：**通過**
```
$ sed -n '971,978p' docs/evidence/stage-2-r2-app.log > /tmp/claude_rv2_sed.txt
$ sed -n '176,183p' docs/test-report.md > /tmp/claude_rv2_rep.txt
   8 /tmp/claude_rv2_sed.txt
   8 /tmp/claude_rv2_rep.txt
IDENTICAL (byte-for-byte)
c96a33c6c977c7746468ac7e267e8841b8bb89de3ddcb50cf5adde83a2a0cdc0  /tmp/claude_rv2_sed.txt
c96a33c6c977c7746468ac7e267e8841b8bb89de3ddcb50cf5adde83a2a0cdc0  /tmp/claude_rv2_rep.txt
```
- 報告第 175 行和第 184 行是 ```` ```text ```` 和 ```` ``` ````，片段剛好落在兩者之間。
- 片段內容：
  - 第 971 行：`start`
  - 第 972 行：`ERROR … [job.import_tless.error] … FileNotFoundError …`
  - 第 973–976 行：完整 traceback，指向 `import_tless.py` 第 60 行
  - 第 977–978 行：冪等重跑的 `start`，以及 `done`（`skipped_already_imported=True, classes=24, samples=576`）
- 用 `grep -n 'job.import_tless\.\(start\|done\|error\)'` 確認，日誌裡新增的 import 相關紀錄只有這 4 行（971、972、977、978），沒有未說明的執行。

### 3-c 金鑰外洩：**通過**
```
$ grep -nEi 'sk-ant|sk-[A-Za-z0-9]{16,}|nvapi-|AIza[0-9A-Za-z_-]{20}|password=|api_key=.{8}|Bearer ' \
    docs/evidence/stage-2-r2-app.log docs/test-report.md docs/record.md docs/open-questions.md
→ 只命中 8 筆 test.redaction：input={api_key='[REDACTED]', payload='[REDACTED]'}（遮蔽測試的預期輸出）
```
我另外把 `.env` 裡的實際金鑰值拿來比對，畫面上不印出值，只計算命中次數：
```
ANTHROPIC_API_KEY len=106 hits=0
NVIDIA_API_KEY len=70 hits=0
GOOGLE_API_KEY len=39 hits=0
APP_ENCRYPTION_KEY len=44 hits=0
POSTGRES_PASSWORD len=24 hits=0
```
在 `stage-2-r2-app.log` 和 `test-report.md` 裡，所有實際金鑰值都是 0 次命中。

---

## 審查總結

| 結果 | 項目 |
| --- | --- |
| **通過** | 1-a `import_tless.py:195-198` 有外層 `except Exception` 加 `db.rollback()` 加 `log_error(...)`，並重新拋出例外<br>1-b `test_import_tless_logs_error_with_traceback_on_failure` 確實觸發 `FileNotFoundError`，且在任何資料庫寫入之前<br>1-d psql：24 類、576 樣本、576 特徵、24 代表特徵、20 工單、82 工單品項，序號 48、21、1152 沒有前進，資料庫沒被破壞<br>2-a REC-007 已交代第 142–151 行是手動取消的中斷（和日誌的 8 批特徵一致）<br>2-b REC-008 記錄了 5-c 的修正<br>2-c OQ-009 的 `mode=1` 改成「翻面後拍攝」，全文沒有「下半球」<br>2-d OQ-011 補上 `uncertain` 優先順序與 `visib_fract` 說明<br>3-a SHA-256 `1acaa7e4…c78ec512` 相符（和 `logs/app.log` 也相同；前 948 行和 stage-2-app.log 相同）<br>3-b `sed -n '971,978p'` 和報告第 176–183 行逐位元組相同<br>3-c 沒有金鑰外洩（`.env` 實際值 0 次命中） |
| **不通過** | 無 |
| **無法驗證** | 1-c 「pytest 12 passed」：plan 模式下不能跑會寫日誌的完整測試，只確認了 `12 tests collected`（跑完後日誌是 978 行、雜湊沒變）。請在非 plan 模式執行 `cd backend && .venv/bin/pytest -v -p no:cacheprovider` 補上這項確認。<br>2-a 「手動取消」的原因只能採信紀錄文字，日誌裡沒有痕跡 |

**附註（不影響判定）：**
1. 新測試是對整個 `app.log` 做字串比對，舊的 ERROR 紀錄會讓測試在修正被移除後仍然通過。建議只檢查測試期間新增的日誌行。
2. `import_tless.py:45-55`（設定、日誌初始化、建立連線）在 `try` 外面，這幾步失敗時不會寫入 ERROR。
3. `docs/reviews/stage-2-r2.md` 目前是 0 bytes，但 REC-008 已經把它列為證據，需要補上內容。
4. 上一輪附註第 3 點（清單檔在 commit 之後才寫入）還沒記入 `open-questions.md`。

依 SPEC 0.3，這次沒有不通過項。剩下 1-c 一項，建議在進入第 3 步之前補跑完整測試，確認 12 passed。
