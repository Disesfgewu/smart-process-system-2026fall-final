# 第 5 步複審（r3）：D4 最終查驗報告

**結論：D4 已完全修正，改判「通過」。** 本輪所有指定項目都通過，沒有「不通過」。唯一「無法驗證」的是「全套 25 passed」，因為那套測試會寫入資料庫，我沒有重跑。

我沒有修改任何專案檔案、資料庫業務資料、`logs/` 或 `docs/evidence/`。子程序與測試都在 `LOG_DIR=/tmp/s5r3_logs` 下執行。資料庫只在 `BEGIN TRANSACTION READ ONLY … ROLLBACK` 內查詢，`transaction_read_only=on`。`logs/app.log` 的修改時間停在 01:33:35，比我第一次執行（01:36）早，表示我沒有寫入它。

---

## 1. D4 完全修正驗證 — **通過**

**1a. `set_tool_enabled_service`（`backend/app/services/tool_audit.py:116-141`）— 通過**
- 檔案共 253 行，小於 300。
- 函式流程：先設定 `setting.enabled`，接著呼叫 `commit_and_log(db, [("tool_setting", tool_name, "update")])`（第 128 行），之後呼叫 `log_event("service.tool_audit.set_enabled", …)`。
- 找不到工具時丟出 `ERR_RECORD_NOT_FOUND`。
- `commit_and_log`（`inspection_classify.py:29-33`）會先 `db.commit()`，再逐筆呼叫 `log_db_write`。

**1b. 三個檔案已沒有直接 `db.commit()` — 通過**

| 檔案 | `.commit()` 數 | 寫入方式 |
|---|---|---|
| `tests/test_stage5_mcp.py` | 0 | `set_tool_enabled_service`（第 220、261 行）、`commit_and_log`（第 347 行） |
| `tests/stage5_helpers.py` | 0 | 全部改用 `commit_and_log`（第 88、128、180、216、231 行） |
| `scripts/verify_stage5_mcp.py` | 0 | `set_tool_enabled_service`（第 129、137 行） |

- 全專案搜尋 `.enabled =`，只剩 `tool_audit.py:127` 這一處。
- 其他 `db.commit()` 都在 D4 範圍外，有 `session.py:127`、`import_tless.py:173`、`test_stage3_vision.py:212` 三處。

**1c. 證據日誌內容 — 通過**
- **第 5111–5112 行**：`[db update tool_setting] pk='find_similar'`，接著 `[service.tool_audit.set_enabled] enabled=False`。
- **第 5116–5117 行**：同樣兩筆，`enabled=True`。
- 停用期間，第 5113 行 `tools_list count=7` 已經沒有 `find_similar`，第 5115 行出現 `tool.disabled`。
- pytest 那一段也有同樣的成對紀錄，在第 4905–4906 行與第 4927–4928 行。
- **第 5097–5110 行**逐筆記錄了以下刪除：
  - `detection_embedding_vits14`（pk 84、86、85）
  - `candidate_image pk='20:85'`
  - `detection`、`inspection`、`candidate 20`、`uploaded_image 45/46/47`
- **第 5169–5185 行**逐筆記錄了以下異動：
  - `sample_embedding_vits14` 與 `sample_image`（1172、1171）
  - `class_prototype_vits14`（30 為更新，61 為刪除）、`part_class 61`
  - `detection_embedding_vits14 87`、`candidate_image '21:87'`、`detection 87`、`inspection 71`
  - `approval 40/41/42` 更新、`candidate 21`、`uploaded_image 48`
- 以上與 r2 報告第 162 行的建議一致。

附帶觀察（不影響判定）：`stage5_helpers.py:199` 對 `sample_embedding_vits14` 的刪除日誌是無條件寫入，沒有先確認這筆向量列存在。`detection_embedding_vits14` 則有先用 `db.get` 檢查。以目前資料來看，每個樣本都有向量，所以紀錄內容是正確的。

## 2. `-m app.agent.mcp_server` 重複載入警告 — **通過**
- `backend/app/agent/__init__.py` 只剩 1 行 docstring，已沒有預先匯入。
- 我依指定的環境變數實際執行，送出 `initialize`、`notifications/initialized`、`tools/list` 三個請求，結束碼為 0。
  - **stderr**：只有 4 行日誌，`RuntimeWarning` 出現 0 次。
  - **stdout**：2 行，都是合法的 JSON-RPC 2.0。id=1 回傳 `serverInfo.name='part-inspector'`；id=2 回傳 8 個工具。
  - **`/tmp/s5r3_logs/app.log`**：依序記錄 `mcp.stdio.start`、`mcp.initialize`、`mcp.tools_list (count=8)`、`mcp.stdio.stop`，request_id 為 `opus-s5r3-stdio`。

## 3. SHA-256、162 行逐字比對、資料庫三方一致 — **通過**

**SHA-256**
- `sha256sum` 的結果是 `5d603ba083e7560b61dbd0b7b67c220a1f746fc7aa1b293a37ba02e585464f6e`。
- 與 `test-report.md` 第 21 行一致。
- **更正：第 578 行沒有這個雜湊**，那一行寫的是 r2 的內容。r3 的雜湊實際在 **第 742 行**，也一致。

**162 行逐字比對**
- 我取出 5.4 節的 ```` ```text ```` 區塊，共 162 行，與 `sed -n '5025,5186p'` 的輸出做 `cmp` 比對，完全相同。
- 日誌檔總共 5186 行，最後一行與 `logs/app.log` 的最後一行相同。

**前 4682 行**
- `head -4682 stage-5-r3-app.log` 與 `stage-5-r2-app.log`（4682 行）做 `cmp` 比對，完全相同。

**資料庫（唯讀交易）**

| 項目 | 實查結果 | 報告數值 | 是否一致 |
|---|---|---|---|
| `part_class` | active=24 | 24 | ✓ |
| `sample_image` | 576 | 576 | ✓ |
| `candidate` | 0 | 0 | ✓ |
| `inspection` | 1 | 1 | ✓ |
| `tool_setting` | 8 個工具全是 `t` | 8 個全是 `t` | ✓ |
| `tool_call` 狀態 | ok=99、error=116、denied=16 | 同左 | ✓ |
| `call_id` 225..249 | 存在 24 筆，只缺 240，max=249 | 240 在回滾交易內執行 | ✓ |
| `approval` 狀態 | approved=16、rejected=16 | 同左 | ✓ |
| `approval_id` 40..43 | 40、41 rejected，42、43 approved；40–42 的 `candidate_id` 為 NULL；max=43 | 同左 | ✓ |

**唯讀執行檢查（3 項）**
1. stdio 實測：通過，見第 2 點。
2. `pytest tests/test_stage5_mcp.py -k architecture`：**1 passed**，4 deselected。
3. `pytest tests/test_stage2_unit.py`：**5 passed**。

---

## 複審總結（r3）

- **通過**：
  - D4：`tool_setting` 的切換與連鎖刪除的子表都有日誌，三個檔案沒有任何直接 `db.commit()`。
  - stdio 已沒有 `RuntimeWarning`，stdout 只有合法 JSON-RPC。
  - SHA-256 與報告第 21、742 行一致。
  - 162 行逐字相同；前 4682 行與 r2 相同。
  - 資料庫與報告一致。
  - 3 項唯讀執行檢查都通過。
  - 加上 r2 已通過的 D1、D2、D3、D5，**第 5 步 D1–D5 全數通過**。
- **不通過**：無。
- **無法驗證**：報告寫的全套 pytest「25 passed in 72.52s」。這套測試會寫入並清理資料庫，與唯讀規則衝突，所以我沒有重跑，只確認了日誌裡有對應紀錄。
- **文件小問題（不影響判定）**：檢查清單說雜湊在 `test-report.md` 第 578 行，實際是在第 742 行。
