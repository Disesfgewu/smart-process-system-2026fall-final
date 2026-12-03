# 第 8 步複審 r2 報告（兩個流程 Skill、NVIDIA Embedding、「助理能做的事」畫面）

**結論：上次唯一不通過的 `add-class.md` 規範已補齊，4 個複審項目全部通過。** 重跑測試前後，資料庫 9 項計數、3 個檔案雜湊、`data/uploads/` 檔案數都沒變。

全程唯讀：
- 資料庫查詢都加上 `SET default_transaction_read_only=on`。
- 測試日誌導到 `/tmp/rev8r2_logs`，建置產物導到 `/tmp/rev8r2_dist`，其他暫存也都在 `/tmp/rev8r2_*`。
- 建置前後我對 `frontend/`（不含 `node_modules`）的 50 個檔案做了雜湊比對，完全一致。
- 我沒有修改任何專案檔案。

---

## 項目 1：`add-class.md` 規範補齊與 Skill 完整度 — **通過**

- **行數**：`wc -l backend/skills/add-class.md` → `22`，小於 300。
- **新規範已補入**：`backend/skills/add-class.md:22` 的原文是「回覆中只用「類別 N」稱呼零件，不可出現英文工具程式名稱，工具回報不確定時必須照實說。」三條要求都在：
  - 只用「類別 N」稱呼零件
  - 不可出現英文工具程式名稱
  - 不確定時照實說
- **與另一個 Skill 一致**：`scene-inspection.md:21` 有同樣的規定，所以上次「兩個 Skill 都要有」的要求現在已滿足。
- **SPEC 6.4 的 5 個步驟都在**：
  - 開頭設定區 `:7-11` 列出 5 步。
  - 內文 `:18-22` 逐步展開，依序是：照片張數 → 是否和既有類別太像 → 太像就建議併入 → 送審並等核准 → 核准後重新辨識。
- **不繞過核准**：
  - `:14` 標題寫明「不可跳過人工核准」。
  - `:21` 寫明「必須等待使用者按下核准」，若被拒絕或逾時「如實回報未建立任何資料，不可假裝已完成建立」。
- **附註（不影響判定）**：內文仍用反引號寫了 `propose_class`、`classify_parts` 這類英文名稱。這是給助理看的操作指示，不是給使用者的回覆；`scene-inspection.md` 也是同樣寫法，所以不違反新規範。

## 項目 2：`i18n/tools.ts` 跨日顯示與前端編譯 — **通過**

- **行數**：`wc -l frontend/src/i18n/tools.ts` → `60`，小於 300。
- **程式邏輯**：`formatCallTime` 在 `tools.ts:38-54`。
  - 日期無法解析時顯示 `--:--`（`:40-42`）。
  - 時間用 24 小時制 `HH:mm`（`:43-47`）。
  - 只有年、月、日都和今天相同才算「當日」（`:48-52`）。
  - 非當日時顯示 `` `${getMonth()+1}/${getDate()} ${hhmm}` ``（`:53`），也就是 `M/D HH:mm`。
- **實際執行驗證**：我用 esbuild 把 `tools.ts` 編譯到 `/tmp/rev8r2_tools.mjs`，在 `TZ=Asia/Taipei` 下呼叫，結果如下：
  ```
  today   -> "09:05"
  2026-01-07 14:03 -> "1/7 14:03"
  invalid -> "--:--"
  ```
- **編譯與建置**：
  ```
  $ ./frontend/node_modules/.bin/tsc --noEmit -p frontend/tsconfig.json
  tsc exit=0
  $ npm --prefix frontend exec vite build -- frontend --outDir /tmp/rev8r2_dist --emptyOutDir
  ✓ 68 modules transformed. ... ✓ built in 823ms
  vite exit=0
  ```
  建置後 `diff` 前後雜湊清單，輸出「frontend tree unchanged」。

## 項目 3：重跑測試前後的唯讀對帳 — **通過**

| 檢查點 | 重跑前 | 重跑後 |
|---|---|---|
| `logs/app.log` sha256 | `06c8e819…1a5b90b` | `06c8e819…1a5b90b` |
| `docs/evidence/stage-8-r2-app.log` sha256 | `06c8e819…1a5b90b` | `06c8e819…1a5b90b` |
| `backend/skills/skills.json` sha256 | `6c7c208b…f8eee4` | `6c7c208b…f8eee4` |
| `data/uploads/` 檔案數 | 0 | 0 |
| `part_class` | 24 | 24 |
| `sample_image` | 576 | 576 |
| `candidate` | 0 | 0 |
| `conversation` | 0 | 0 |
| `message` | 0 | 0 |
| `inspection` | 1 | 1 |
| `tool_call` | 517 | 517 |
| `approval` | 96 | 96 |
| `tool_setting`（`enabled`） | 8 | 8 |

- **資料庫計數比對**：`diff` 前後兩次輸出 → `DB counts IDENTICAL`。
- **測試執行**：
  ```
  $ mkdir -p /tmp/rev8r2_logs && LOG_DIR=/tmp/rev8r2_logs PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=backend backend/.venv/bin/python -m pytest -p no:cacheprovider backend/tests/test_stage8_tools_skills.py -v
  ...test_stage8_tools_list_toggle_and_mcp_enforcement PASSED
  ...test_stage8_tool_calls_filter_and_validation PASSED
  ...test_stage8_skills_api_and_live_nvidia_embedding_match PASSED
  ...test_stage8_line_limits_and_frontend_rules PASSED
  ======================== 4 passed, 1 warning in 36.52s =========================
  ```
  - 唯一的警告是第三方套件 Starlette 的棄用提示，與本專案無關。
  - 測試日誌只寫到 `/tmp/rev8r2_logs/app.log`（8878 bytes），沒有寫進專案的 `logs/`。
- **test-report 的數字對得上**：第 8.5 節記錄的 `tool_call=517`、`approval=96`，和我的實測一致。

## 項目 4：報告、雜湊、逐字比對、金鑰檢查與 `REC-019` — **通過**

**報告清單與雜湊**
- `docs/test-report.md:29` 列出 `docs/evidence/stage-8-r2-app.log`，記錄的 SHA-256 是 `06c8e8199cf35fcb3d8d8ee203988fc07572e2a6286fc6c134bf60e1c1a5b90b`。
- 這和我實際算出的雜湊相同。

**逐字比對**
- 第 8.5 節的程式碼區塊在 `test-report.md:1779`（開頭 ` ```text `）到 `:1819`（結尾 ` ``` `），中間 `1780-1818` 共 39 行。
- 我把它和 `sed -n '10579,10617p' docs/evidence/stage-8-r2-app.log` 的輸出做 `diff`：兩邊都是 39 行，0 處差異，輸出「DIFF: identical」。
- 日誌總行數 `10617`，所以這 39 行正好是檔尾。前一行 `10578` 屬於 `pytest-s7-actions`，不在範圍內。

**request_id 對帳**
- 從日誌的 39 行依出現順序取出不重複的 ID，共 11 個：`pytest-s8-tools 73115989 e68bd010 7d93a16f a216142b pytest-s8-calls 459c17d9 d92bbdcb 35f353c4 pytest-s8-skills 3418b602`。
- 和 `test-report.md:1777` 列出的 11 個比對：遺漏 0 個，多餘 0 個。
- 第一次比對時我自己的指令多刪了一行，所以出現「遺漏 1」。修正指令後重算是 0／0，這不是文件的問題。

**金鑰外洩檢查：0 外洩**
- 我逐一取出 `.env` 裡 7 個機密值（`ANTHROPIC_API_KEY`、`NVIDIA_API_KEY`、`GOOGLE_API_KEY`、`EMBEDDING_API`、`APP_ENCRYPTION_KEY`、`POSTGRES_PASSWORD`、`DATABASE_URL`），用完整字串比對以下檔案，每一項都是 `hits=0`：
  - `stage-8-r2-app.log`、`stage-8-app.log`
  - `logs/app.log`、`test-report.md`、`record.md`
  - `docs/reviews/stage-8*.md`
  - 本次的 `/tmp` 測試日誌
- `HF_TOKEN` 在 `.env` 裡是空值，所以跳過。
- 另外用常見金鑰格式掃描（`nvapi-…`、`sk-ant-…`、`AIza…`），各檔案也都是 0 筆。

**REC-019 行數核對**（`docs/record.md:140-146`）
- 以下檔案的行數，REC-019 記錄的數字和我 `wc -l` 的結果完全相同：

  | 檔案 | 行數 |
  |---|---|
  | `scene-inspection.md` | 22 |
  | `add-class.md` | 22 |
  | `client.py` | 264 |
  | `errors.py` | 240 |
  | `tools_mgmt.py` | 242 |
  | `api/tools.py`（後端） | 55 |
  | `tokens.css` | 110 |
  | `tools.css` | 239 |
  | `api/tools.ts`（前端） | 83 |
  | `i18n/tools.ts` | 60 |
  | `zh-TW.ts` | 219 |
  | `ToolActionsPanel.tsx` | 134 |
  | `RecentFailuresPanel.tsx` | 68 |
  | `SkillsWorkflowPanel.tsx` | 64 |
  | `ToolsPage.tsx` | 139 |
  | `main.tsx` | 18 |
  | `test_stage8_tools_skills.py` | 160 |
  | `verify_stage8_browser.py` | 114 |

- `:146` 記錄的 `stage-8-r2-app.log` 雜湊也和實測相同。
- `:145` 寫明已依 `stage-8.md` 在 `add-class.md`（22 行）補上規範。

**附註（不影響判定）**
- 「全套 36 passed（83.70s）」不在這次指定範圍內，我沒有重跑，也沒有驗證。
- 建置耗時 884ms 對 823ms 屬於每次執行的正常差異。
- 第 8.4 節的 `tool_call=483`／`approval=89` 是較早的狀態；第 8.5 節已更新為 517／96。

---

## 審查總結

**通過：**
1. `add-class.md`（22 行）：第 22 行已補上「只用類別 N 稱呼零件、不可出現英文工具程式名稱、不確定時照實說」，SPEC 6.4 的 5 步與不繞過核准原則都保留。上次唯一的不通過項目已修正。
2. `i18n/tools.ts`（60 行）：`formatCallTime` 非當日顯示 `M/D HH:mm`，已實際執行驗證；`tsc --noEmit` 和 `vite build` 都是 exit=0，且沒有改動 `frontend/`。
3. 唯讀對帳：重跑測試 4 passed；重跑前後 3 個雜湊、`data/uploads/` 的 0 個檔案、PostgreSQL 9 項計數完全不變。
4. `test-report.md:29` 雜湊正確；第 8.5 節 39 行與日誌逐字相同（0 差異），11 個 `request_id` 0 遺漏、0 多餘；`.env` 機密 0 外洩；`REC-019` 的行數與雜湊和實測相符。

**不通過：** 無。

**無法驗證：** 無。全套 36 passed 不在本次範圍內，我沒有重跑。
