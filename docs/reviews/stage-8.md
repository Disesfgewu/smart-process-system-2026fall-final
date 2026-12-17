# 第 8 步獨立審查報告（兩個流程 Skill、NVIDIA Embedding、「助理能做的事」畫面）

**結論：唯一不通過的是 `backend/skills/add-class.md` 缺少「不出現英文工具名」規範。** 其餘項目我都親自重跑或讀過程式，全部通過。另有 1 項（全套 36 passed）因未授權執行而列為無法驗證。

審查全程唯讀：
- 資料庫查詢都加上 `default_transaction_read_only=on`。
- 測試日誌導到 `/tmp/rev8_logs`，建置產物導到 `/tmp/rev8_dist`。
- 執行前後的資料庫計數、日誌雜湊、`skills.json` 雜湊與 `git status` 都完全相同（見第 5 項）。

---

## 1. 兩個 Skill、`skills.json`、`AgentClient` 與 NVIDIA Embedding（SPEC 6.4）

| 子項 | 判定 | 依據 |
|---|---|---|
| `scene-inspection.md` 的 5 個步驟 | **通過** | `scene-inspection.md:7-11` 依序為：找出零件 → 辨識類別 → 查詢工單 → 比對並回答 → 有沒看過的零件時問要不要送審。與 SPEC 6.4 一致。 |
| `add-class.md` 的 5 個步驟 | **通過** | `add-class.md:7-11` 依序為：確認照片張數 → 檢查是否太像 → 太像就建議併入 → 通過才送審並等待核准 → 核准後重新辨識。與 SPEC 6.4 一致。 |
| 檔頭有 `description`（套件用它比對問題） | **通過** | 兩檔第 5 行都有。套件在 `skillLoader.py:101` 讀取 `frontmatter.get("description")`。 |
| 不繞過核准規範 | **通過** | `scene-inspection.md:22`：「絕不可未經核准就寫入資料」。`add-class.md:14`：「不可跳過人工核准」，`:21`：「必須等待使用者按下核准」。 |
| 不出現英文工具名規範 | **不通過（一個檔案）** | `scene-inspection.md:21` 有「不可出現工具程式名稱」。**`add-class.md` 完全沒有這條**，`grep -nE "程式名稱\|工具名\|英文"` 0 筆。系統提示 `prompt.py:20` 有全域規定，所以實際影響小，但不符合本項「兩個 Skill 都要有」的要求。 |
| `skills.json` 已快取向量 | **通過** | 我自己解析 JSON：兩項 `embedding` 都是 2048 維，`embeddingModel='nvidia/nemotron-3.5-embed-1b'`。 |
| `skills_empty.json` | **通過** | 內容為 `{}`，測試中 `empty_loader.load() == []` 通過。 |
| `with_skills` 參數 | **通過** | `client.py:102`、`:108` 依參數切換 `skills.json` 或 `skills_empty.json`，`:176` 寫進 `agent.run.start` 日誌。 |
| `ensure_embedding_env()` | **通過** | `client.py:155` 有呼叫。實作在 `tools_mgmt.py:53-63`，只設定環境變數，不記錄金鑰。 |
| `matched_skills` 日誌 | **通過（附註）** | `client.py:226` 讀取 `client._matchedSkillCount`。我確認套件 `agent.py:335/353` 確實有這個屬性，但它是**私有屬性**，套件升級時可能失效。 |
| 真實 NVIDIA 語意比對 | **通過** | 我重跑測試後 `/tmp/rev8_logs/app.log` 內容：`[stage8.skills.embedding_search] ... scene_top='scene-inspection', scene_score=0.5126, add_top='add-class', add_score=0.7049`，與報告數字一致。 |

附註：`add-class.md:19` 允許用「直接執行 `propose_class`」當作相似度檢查，這會把第 2 步與第 4 步合在一起。由於 `propose_class` 仍然要等人核准，不構成繞過權限，所以只記為觀察。

## 2. 後端 API 與服務層（SPEC 3.2.2、7.6）

| 子項 | 判定 | 依據 |
|---|---|---|
| `ERR_INVALID_TOOL_CALL_STATUS` | **通過** | `errors.py:229-233`：`code="invalid_tool_call_status"`，白話中文訊息與提示，`status_code=400`。測試中 `?status=bogus` 實際回傳 400 且代碼正確。 |
| 4 條路由與 SPEC 7.6 一致 | **通過** | `api/tools.py:24/29/34/53`：`GET /api/tools`、`PATCH /api/tools/{tool_name}`、`GET /api/tool-calls`、`GET /api/skills`。 |
| `main.py` 掛載 | **通過** | `main.py:18` 匯入 tools，`main.py:166` 執行 `app.include_router(tools.router)`。 |
| API 層無直接寫庫 | **通過** | `api/tools.py` 共 55 行，我逐行讀過，沒有 `db.add`、`db.delete`、`db.commit`，只呼叫 services。 |
| `toggle_tool_service` 透過 `commit_and_log()` | **通過** | `tools_mgmt.py:102`。`commit_and_log` 的實作在 `inspection_classify.py:29-33`，先 commit 再寫 `log_db_write`。我的測試日誌出現 `[db update tool_setting]` 兩次（51af9f01、c174d8fe）。 |
| 執行紀錄 API 不回傳敏感參數或金鑰 | **通過** | `tools_mgmt.py:158-170` 只回傳 10 個欄位：`call_id`、`tool_name`、`display_name`、`effect`、`attempt_no`、`status`、`error_reason`、`fix_hint`、`duration_ms`、`created_at`，沒有輸入參數。測試也比對了所有機密值都不在回應中。 |
| 停用的工具真的不提供給助理（SPEC 6.2-4） | **通過** | 測試停用 `find_similar` 後，MCP `tools/list` 只剩 7 個且不含它。對應實作在 `mcp_server.py:51/59`。 |
| 檔案 `< 300` 行 | **通過** | 我執行 `wc -l` 的結果：`errors.py` 240、`tools_mgmt.py` 242、`api/tools.py` 55、`main.py` 172、`client.py` 264、`test_stage8_tools_skills.py` 160、`verify_stage8_browser.py` 114、兩個 `.md` 各 22。 |

## 3. 前端 UI、設計還原與規範（SPEC 8.2、8.8、示意稿第 5 頁）

| 子項 | 判定 | 依據 |
|---|---|---|
| 10 個檔案 `< 300` 行 | **通過** | `wc -l`：`tokens.css` 110、`tools.css` 239、`api/tools.ts` 83、`i18n/tools.ts` 54、`i18n/zh-TW.ts` 219、`ToolActionsPanel.tsx` 134、`RecentFailuresPanel.tsx` 68、`SkillsWorkflowPanel.tsx` 64、`ToolsPage.tsx` 139、`main.tsx` 18。 |
| 無 `style=` | **通過** | 對上述檔案 `grep -n "style="`：0 筆。 |
| 無 `#hex`（`tokens.css` 以外） | **通過** | `grep -nE "#[0-9a-fA-F]{3,8}\b"`：0 筆。色彩都用 `var(--color-warn-*)`、`--color-error-*`、`--color-primary-*`、`--border-write-tool`。 |
| `.tsx` 無中文 | **通過** | 用 `grep -P "[\x{4e00}-\x{9fff}]"` 掃 4 個 `.tsx` 與 `main.tsx`：0 筆。 |
| 畫面不出現 8 個英文工具名 | **通過** | 英文名只出現在 `i18n/tools.ts:12-19`，而且只當作物件鍵。顯示的名稱來自資料庫 `display_name`，我查到的 8 筆都是中文。三張截圖上也沒有任何英文工具名。 |
| 左欄：8 個動作、寫入列橘框與標籤、切換按鈕 | **通過** | `ToolActionsPanel.tsx:71`（`tool-row-write`）、`:77-79`（只讀／修改標籤）、`:80-96`（`aria-pressed` 切換按鈕）。橘框由 `tools.css:57-58` 的 `--border-write-tool` 提供。 |
| 二次確認（`alertdialog`） | **通過** | `ToolActionsPanel.tsx:99` 有 `role="alertdialog"`，並有「確定停用／確定允許」與「取消」按鈕。 |
| 右欄：最近失敗，紅色原因、綠色處理 | **通過** | `RecentFailuresPanel.tsx:55-62`，搭配 `tools.css:176/183`。取資料用 `listToolCalls("failed", 1, 8)`。 |
| 下方「做事流程」：2 張卡、`<ol>` 5 步 | **通過** | `SkillsWorkflowPanel.tsx:48-58`，內容全部來自 API。 |
| 載入中／沒有資料／載入失敗＋重試 | **通過** | 三個面板都同時有 `loadingData` 文字、空狀態說明，以及 `error-banner` 加「重試」按鈕（例如 `ToolActionsPanel.tsx:38-56`）。 |
| 與示意稿第 5 頁比對 | **通過（附註）** | 我從 `/tmp/mockup_pages/page_5.html` 抽出文字：區塊標題、副標、8 項說明、兩組 5 步文字、按鈕「已允許／已停用」、兩種標籤，都與實作逐字一致。**但這個檔案是別人放在 `/tmp` 的**，而且我無法在原始 bundle（內容有編碼）中直接找到相同文字，所以它的來源只能算部分可信。 |

觀察（不影響判定）：
- **工具說明寫了兩份。** `i18n/tools.ts:11-20` 與後端 `TOOL_DESCRIPTIONS` 內容重複，而且元件優先使用前端那份（`ToolActionsPanel.tsx:63`）。這接近 SPEC 3.2-3「前端不放業務資料」的界線。
- **失敗卡片只顯示時分，沒有日期**（`i18n/tools.ts:38-48`），較早的失敗會分不出是哪一天。
- **「助理怎麼處理」顯示的是修正提示，不是實際結果。** 內容來自 `fix_hint`；示意稿則是實際處理結果，例如「自動縮小照片後重試，成功」。

## 4. 實機截圖逐張檢視（我用 Read 親自看過）

| 截圖 | 判定 | 我看到的內容 |
|---|---|---|
| `stage-8-tools-overview.png` | **通過** | 左欄 8 列全部「已允許」。「提出新類別」與「把照片加入既有類別」兩列是橘框，加上「會修改資料，需要核准」橘色標籤；其餘 6 列是「只讀取，不需核准」。右欄 8 張失敗卡，紅字「發生了什麼」、綠字「助理怎麼處理」，內容是真實資料（例如「找不到這個工單編號」配上最接近的工單 W-0010、W-0012、W-0013；「等待核准超過 10 分鐘…」）。下方兩張流程卡各有 1–5 步。左下角顯示「資料最後更新 10:33」。全畫面沒有英文工具名。 |
| `stage-8-toggle-confirm.png` | **通過** | 「找相似的零件」下方出現橘框確認區：「確定要停用「找相似的零件」嗎？停用後助理將無法使用這項能力。」，有「確定停用」與「取消」按鈕。 |
| `stage-8-tool-disabled.png` | **通過** | 「找相似的零件」按鈕變成灰字「已停用」，其他 7 列不變。 |

截圖、日誌、資料庫三方一致：
- 截圖的 10:33，對上日誌 `10:33:54`–`10:33:56` 的請求順序：GET tools、tool-calls、skills，接著 PATCH `enabled=False`（f59f3c69）與 PATCH `enabled=True`（2d1dd962）。
- 日誌中 `service.tools.list_calls` 的 `total=268`，與我查到的資料庫中 error 加 denied 筆數 `268` 相同。

## 5. 自動化測試、前端建置與前後唯讀對帳

**重跑前基準**（`/tmp/rev8_db_before.txt`、`/tmp/rev8_hash_before.txt`）：

```
tool_setting_total|8      tool_setting_enabled_true|8   tool_call|483   approval|89
part_class|24             candidate|0                   inspection|1    message|0
uploaded_image|1          （8 個工具逐筆 enabled = t；max_tool_call_id = 518）
f8a3493c…d911  logs/app.log
f8a3493c…d911  docs/evidence/stage-8-app.log
6c7c208b…eee4  backend/skills/skills.json
uploads files: 0
```

**執行結果：**

```
$ mkdir -p /tmp/rev8_logs && LOG_DIR=/tmp/rev8_logs PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=backend backend/.venv/bin/python -m pytest -p no:cacheprovider backend/tests/test_stage8_tools_skills.py -v
test_stage8_tools_list_toggle_and_mcp_enforcement PASSED
test_stage8_tool_calls_filter_and_validation PASSED
test_stage8_skills_api_and_live_nvidia_embedding_match PASSED
test_stage8_line_limits_and_frontend_rules PASSED
4 passed, 1 warning in 36.00s

$ ./frontend/node_modules/.bin/tsc --noEmit -p frontend/tsconfig.json
tsc exit=0

$ npm --prefix frontend exec vite build -- frontend --outDir /tmp/rev8_dist --emptyOutDir
✓ 68 modules transformed. … ✓ built in 823ms   exit=0
```

**重跑後對帳：**
- `diff` 資料庫計數：**完全相同**（DB: IDENTICAL）。
- `diff` 四個雜湊：**完全相同**（HASH: IDENTICAL）。
- `data/uploads` 檔案數：**0**。
- `git status --porcelain | md5sum`：前後都是 `c1e2dddd…`。
- `frontend/dist` 的修改時間是 10:30:53，早於我的執行，不是我寫入的。

| 子項 | 判定 |
|---|---|
| pytest 4 項 | **通過** |
| tsc | **通過** |
| vite build | **通過** |
| 前後唯讀對帳 | **通過** |
| 報告所稱「全套 36 passed」 | **無法驗證**（見下方說明） |

- **全套 36 passed：** 全套包含第 5、6 步會寫入 `tool_call` 與 `approval` 的測試，不在本次授權範圍內，所以我沒有執行。
- **測試會短暫寫入資料庫：** `test_stage8_tools_list_toggle_and_mcp_enforcement` 會把 `find_similar` 停用再恢復（日誌中有兩次 `db update tool_setting`）。`tool_setting` 沒有時間戳欄位，最終狀態沒有變化。

## 6. 報告、雜湊、逐字比對、金鑰外洩與 `REC-019`

| 子項 | 判定 | 依據 |
|---|---|---|
| 報告頂部清單收錄 `stage-8-app.log` 與正確 SHA-256 | **通過** | `test-report.md:28`。我實測 `sha256sum docs/evidence/stage-8-app.log` 是 `f8a3493c0948d94bda485808c39319afb0925f58e40e92548034b31c7419d911`，與 `logs/app.log` 也相同。 |
| 逐字 `diff`，73 行 | **通過** | `sed -n '9929,10001p'` 與報告 `test-report.md:1691-1763` 比對：兩邊都是 73 行，`diff` 0 差異，`cmp` 位元組完全相同。第 9928 行是 `pytest-s7-actions`，第 10001 行是最後一行，邊界正確。 |
| 23 個 `request_id`，0 遺漏、0 多餘 | **通過** | 報告 `:1688` 列出 23 個且不重複。片段中實際出現 23 個不重複 id。`comm` 比對結果：遺漏 0、多餘 0。（第一次比對時我誤讀了第 1687 行，已改用第 1688 行重做，以重做結果為準。） |
| `.env` 機密 0 外洩 | **通過** | `/tmp/rev8_scan.py` 讀出 7 個機密值（ANTHROPIC、NVIDIA、GOOGLE、EMBEDDING_API、APP_ENCRYPTION_KEY、POSTGRES_PASSWORD、DATABASE_URL 中的密碼），**沒有印出任何值**。掃描 `logs`、`docs`（含報告與紀錄）、`backend/{app,skills,tests,scripts}`、`frontend/{src,dist}`、`/tmp/rev8_logs`、`/tmp/rev8_dist` 等共 212 個檔案：`total hits: 0`。`HF_TOKEN` 是空的，無法掃描。`.env` 有被 `.gitignore:2` 排除，也沒有進版本控制。 |
| `REC-019` 行數與實測相符 | **通過** | `record.md:140-146` 列出的 18 個行數，與我的 `wc -l` 逐一相同。引用的 `skillLoader.py:33-38` 也正確。 |
| 報告 8.4 的資料庫數字 | **通過** | 我實查：`sample_image` 576、`conversation` 0、`part_class` active 24、`tool_call` 483、`approval` 89，都與報告相同。 |

---

## 審查總結

**通過：**
1. `scene-inspection.md` 的 5 步與兩條規範齊全；`add-class.md` 的 5 步與「不繞過核准」齊全。
2. `skills.json` 已快取兩筆 2048 維 `nvidia/nemotron-3.5-embed-1b` 向量；`skills_empty.json` 為 `{}`。
3. `client.py` 的 `with_skills`、`ensure_embedding_env()`、`matched_skills` 都在。真實語意比對兩題都排第一（0.5126、0.7049）。
4. `ERR_INVALID_TOOL_CALL_STATUS`、4 條 API、`main.py` 掛載、API 層無直接寫庫、`toggle` 透過 `commit_and_log`、執行紀錄 API 不回傳參數或金鑰、停用後 MCP 不提供該工具。
5. 第 8 步所有後端、腳本、測試檔都 `< 300` 行。
6. 前端 10 個檔案 `< 300` 行，無 `style=`、無 `#hex`、`.tsx` 無中文、畫面無英文工具名。
7. 左欄、右欄、下方三個區域，二次確認，以及載入／空狀態／失敗重試都齊備。
8. 三張截圖內容正確，與日誌、資料庫三方一致。
9. pytest 4 passed、tsc 0 錯誤、vite build 成功。
10. 前後唯讀對帳：資料庫 9 項計數、日誌與 `skills.json` 雜湊、uploads 0 檔、`git status` 都不變。
11. 頂部 SHA-256、73 行逐字比對、23 個 `request_id`、0 金鑰外洩、`REC-019` 行數。

**不通過：**
1. `backend/skills/add-class.md` 缺少「回答中不可出現工具程式名稱」規範。系統提示 `prompt.py:20` 有全域規定可以補位，但不符合本項「兩個 Skill 都要有」的要求。

**無法驗證：**
1. 報告與 `REC-019` 所稱「全套 pytest 36 passed」。全套會寫入資料庫，超出唯讀授權，所以我沒有執行。
2. 示意稿第 5 頁的來源。比對用的 `/tmp/mockup_pages/page_5.html` 不是我抽取的，而且原始 bundle 有編碼、無法直接比對。不過文案與實作逐字一致。

**建議（非阻擋）：**
- `matched_skills` 依賴套件的私有屬性 `_matchedSkillCount`，套件升級時可能失效。
- 工具說明在前端 `i18n/tools.ts` 與後端 `TOOL_DESCRIPTIONS` 寫了兩份，有不同步的風險。
- 失敗卡片只顯示時分、沒有日期，較早的紀錄會分不出是哪一天。
- 「助理怎麼處理」顯示的是修正提示，不是助理實際做了什麼，與示意稿的寫法不同。
