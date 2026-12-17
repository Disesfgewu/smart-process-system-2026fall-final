# 第 1 步複審報告（r2）

**結論：r1 的 3 項不通過，按 r1 原本指出的範圍來看都修好了。不過這次發現 2 項新的輕微不通過，兩項都在 `frontend/src/styles/tokens.css`。依 SPEC 12.2，修好後才能進入第 2 步。**

我沒有修改任何專案檔案。實際副作用如下：
- pytest 自己往 `logs/app.log` 追加了 11 行（73 → 84 行）。這個檔案在 `.gitignore` 裡。
- 前端建置輸出到 `/tmp/r2_fe_dist`，沒有動 `frontend/dist`。
- 我在執行前後各算一次 `docs/evidence/*.log` 和 `frontend/tsconfig.tsbuildinfo` 的 SHA-256，用 `sha256sum -c` 比對，結果都是 `OK`。
- 本報告沒有寫出任何金鑰或密碼。
- `docs/reviews/stage-1-r2.md` 目前是 0 位元組的空檔。

---

## 一、親自執行的指令與輸出

**1. 證據日誌的 SHA-256 與片段比對**
```
$ sha256sum docs/evidence/stage-1-r2-app.log docs/evidence/stage-1-app.log
737f4debd8982d2cbb585a870a416db5906823e2a5de6b123321f2603e2c4523  docs/evidence/stage-1-r2-app.log
6ae5898bd41141744c7f3f4b5182697d212a099e35a8f95bacdceb4b73074f99  docs/evidence/stage-1-app.log
$ sed -n '65,73p' docs/evidence/stage-1-r2-app.log > /tmp/r2_sed.txt
$ sed -n '106,114p' docs/test-report.md > /tmp/r2_report.txt
$ diff /tmp/r2_sed.txt /tmp/r2_report.txt && echo "DIFF: IDENTICAL"
DIFF: IDENTICAL
（兩份片段的 sha256 都是 80486a45…2e1c）
```
- 兩個雜湊值都和 `docs/test-report.md:11-12` 一字不差。
- 片段與報告第 106–114 行逐字一致。

**2. alembic**
```
$ (cd backend && .venv/bin/alembic check)
No new upgrade operations detected.
$ (cd backend && .venv/bin/alembic current)
0001_initial (head)
```

**3. psql（用 `docker exec part-inspector-db psql …`，只讀查詢）**
```
public 資料表數：26；排除 alembic_version 後：25
approval, candidate, candidate_image, class_prototype_vitb14, class_prototype_vits14, conversation,
detection, detection_embedding_vitb14, detection_embedding_vits14, eval_result, eval_run, eval_task,
expected_item, expected_list, inspection, message, model, part_class, provider_credential,
sample_embedding_vitb14, sample_embedding_vits14, sample_image, tool_call, tool_setting, uploaded_image
索引數：36
HNSW（4 個，全部是 vector_cosine_ops）：ix_{sample,detection}_embedding_{vits14,vitb14}_hnsw
唯一索引：uq_model_provider_name_kind、uq_model_active_kind
tool_setting：8 筆，effect 和 enabled 都與報告相符
model：1:dinov2_vits14:384:true、2:dinov2_vitb14:768:false
pgvector 版本：0.8.7
```

**4. pytest**
```
$ (cd backend && .venv/bin/pytest -v -p no:cacheprovider)
test_database_tables_and_indexes PASSED
test_seed_initial_data_idempotent PASSED
test_applog_format_secret_redaction_and_traceback PASSED
test_health_endpoint_and_request_id_logging PASSED
======================== 4 passed, 1 warning in 11.98s =========================
```
唯一的 warning 是 Starlette 對 httpx 的棄用提示，不影響結果。

**5. 前端建置（同一個 npm script，只把輸出目錄改到 /tmp）**
```
$ npm --prefix frontend run build -- --outDir /tmp/r2_fe_dist --emptyOutDir
> tsc -b && vite build --outDir /tmp/r2_fe_dist --emptyOutDir
✓ 41 modules transformed.
✓ built in 562ms
exit=0
```

**6. 資料庫密碼實測**

我用 Python 讀 `.env`，程式只印出比對結果，不印出值：
```
POSTGRES_PASSWORD set: True  len>=16: True
DATABASE_URL pw == POSTGRES_PASSWORD: True
equals old default part_inspector_dev: False
files containing real DB password (excluding .env): NONE
TCP login with real .env pw: ACCEPTED
TCP login with old default part_inspector_dev: REJECTED (OperationalError)
db password in secret_values(): True
```

**7. 金鑰掃描**

拿 `.env` 裡 7 個金鑰的完整值、前 8 碼和後 8 碼，去搜尋以下 50 個檔案：證據日誌、test-report、open-questions、README、.env.example、compose、`logs/app.log`、`frontend/src/**`、`backend/app/**`。
```
total hits: 0  files scanned: 50
```
`HF_TOKEN` 是空值，所以略過。

**8. 前端寫死值掃描**
```
$ grep -rnE "#[0-9A-Fa-f]{3,8}\b" frontend/src … | grep -v tokens.css   → 無結果
$ grep -rn "style=" frontend/src                                         → 無結果
$ grep -rnE "rgba?\(|hsla?\(" frontend/src | grep -v tokens.css          → 無結果
$ sed -n '64,457p' tokens.css | grep -nE "#…|rgba?\("                    → 1 筆（檔案第 186 行）
$ wc -l frontend/src/styles/tokens.css                                   → 457
```

---

## 二、逐項檢查

### 重點 1：檔案行數與規格差異紀錄（r1 不通過 #1）
| # | 檢查項目 | 判定 | 依據 |
|---|---|---|---|
| 1.1 | `models.py` 已拆成套件 | **通過** | `backend/app/db/models.py` 已不存在。套件內 7 個檔案的行數：`agent.py` 100、`base.py` 7、`catalog.py` 67、`eval_models.py` 126、`inspection.py` 107、`vectors.py` 121、`__init__.py` 58。最大 126 行，都小於 300。`__init__.py` 維持了原本的匯入路徑，`migrations/env.py:11` 用 `from app.db.models import Base` 也能正常匯入。 |
| 1.2 | `alembic check` 一致 | **通過** | 見第一節第 2 點。 |
| 1.3 | 25 張業務表和索引都還在 | **通過** | 見第一節第 3 點，數字與 `test-report.md:29-31` 相符。 |
| 1.4 | OQ-001～OQ-007 已補齊 | **通過** | `docs/open-questions.md`：OQ-005 記錄 `/api/health` 與 `?poll=1`，OQ-006 記錄測試共用資料庫和日誌，OQ-007 記錄 models 拆分（「130 行以內」這個說法屬實）。r1 也要求記錄密碼問題，開發者選擇直接修正，所以不需要再記錄。 |

### 重點 2：資料庫密碼（r1 不通過 #2）
| # | 檢查項目 | 判定 | 依據 |
|---|---|---|---|
| 2.1 | 四個受版控檔案已沒有明文預設密碼 | **通過** | 全專案搜尋 `part_inspector_dev`（排除 `.env`、node_modules、.venv、.git），只在審查提示檔 `docs/reviews/prompt-stage-1-r2.md:16` 出現。各檔現況：`.env.example:22` 是 `POSTGRES_PASSWORD=`（空值），第 25 行用 `<POSTGRES_PASSWORD>` 佔位；`docker-compose.yml:8` 改成 `${POSTGRES_PASSWORD:?…}`，沒設定就無法啟動；`config.py:20` 的預設值是 `""`；`README.md:22` 只寫了請使用者自行產生。 |
| 2.2 | `.env` 的真實密碼與上述檔案都不同，且資料庫確實已換密碼 | **通過** | 見第一節第 6 點：真實密碼不在任何檔案中出現；用舊預設密碼經 TCP 登入會被拒絕。 |
| 2.3 | 資料庫密碼已納入 `secret_values()` | **通過** | `config.py:53-57` 和 `:67` 從 `DATABASE_URL` 取出密碼並加進遮蔽清單；`applog.py:61` 有使用這份清單；實測 `in secret_values()` 的結果是 True。 |

### 重點 3：前端色碼與樣式（r1 不通過 #3）
| # | 檢查項目 | 判定 | 依據 |
|---|---|---|---|
| 3.1 | Sidebar、EmptyPageShell、pages、App 沒有寫死色碼，也沒有 `style=` | **通過** | 見第一節第 8 點。`Sidebar.tsx:86-95` 已移除 `stroke="#0F172A"`，改成 `className="brand-icon-svg"`；其他 svg 都用 `stroke="currentColor"`。用 CJK 字元範圍搜尋 components、pages、App，也沒有寫死的中文字串。 |
| 3.2 | 所有樣式只透過 `tokens.css` 的變數定義 | **不通過（輕微）** | `frontend/src/styles/tokens.css:186`，在 `.nav-item:hover` 裡寫死了 `background: rgba(148, 163, 184, 0.12);`。這行在 `:root` 變數區（第 1–63 行）之外，違反 SPEC 8.1「元件只引用變數」（SPEC 第 673 行）。 |
| 3.3 | `npm run build` | **通過** | 見第一節第 5 點。 |
| 3.4 | 檔案行數規則（r1 沒查到的新發現） | **不通過（輕微）** | `tokens.css` 有 457 行，超過 SPEC 3.2 規則 7「單一檔案超過約 300 行時拆開」（SPEC 第 204 行）。另外，第 64–457 行幾乎都是元件的 class 規則，不是變數；而 SPEC 目錄結構（第 185 行）把這個檔案定義為「設計規範的變數」。這部分 `open-questions.md` 沒有記錄。 |

### 重點 4：附註與實測
| # | 檢查項目 | 判定 | 依據 |
|---|---|---|---|
| 4.1 | requirements 已固定 commit | **通過** | `backend/requirements.txt` 的倒數第 3 行（全檔 26 行中的第 24 行）是 `…agent-client-template.git@86c45dc689640c70b8a89e4f70751f8d29a8ad6d`；OQ-003 也一致。 |
| 4.2 | `log_db_write` 在 commit 之後 | **通過** | `session.py` 改成先把要記的寫入暫存在 `pending_logs`（第 83、122 行），第 127 行 `db.commit()` 之後，第 128–129 行才逐筆呼叫 `log_db_write`。 |
| 4.3 | pytest | **通過** | 4 passed，與 `test-report.md:24` 相符。 |
| 4.4 | 證據日誌 SHA-256 | **通過** | 與報告第 12 行相符。另外，`head -73 logs/app.log` 的雜湊也是 `737f4deb…4523`，所以證據檔就是 `logs/app.log` 前 73 行的原樣複製。 |
| 4.5 | `sed -n '65,73p'` 片段逐字比對 | **通過** | diff 完全一致。 |
| 4.6 | 證據和報告都不含金鑰或密碼 | **通過** | 見第一節第 7 點，0 命中。 |
| 4.7 | 片段內每個 `request_id` 都註明了來源 | **通過** | 片段裡有 `-`、`cf8e5216`、`1a83005d`、`08675de2`，`test-report.md:96-99` 全部說明了。另外我交叉比對了報告 1.3 節貼的 curl 回應：`x-request-id: 1a83005d` 的 `updated_at` 是 15:11:33.510，對應日誌第 70 行的 23:11:33.510（UTC+8）；`08675de2` 的 15:11:36.706 對應第 72 行。兩者吻合。 |

### 其他（承接 r1 的「無法驗證」）
| # | 檢查項目 | 判定 | 依據 |
|---|---|---|---|
| 5.1 | 1.3 節的實機 uvicorn 與 Vite 代理呼叫 | **無法驗證** | `ss -ltn` 顯示 28401 和 28402 都沒有在監聽，我沒有啟動服務。只能做到上面 4.7 的時間與 request_id 交叉比對。 |
| 5.2 | 關掉後端後，代理回 500 | **無法驗證** | 這種情況不會留下日誌，我也沒有重現。 |
| 5.3 | 每個模型的載入耗時與顯卡用量 | **無法驗證** | 第 1 步還沒有載入影像模型。 |

### 附註（不影響判定）
- 證據日誌第 1–64 行是 `logs/app.log` 的完整歷史，含多次 pytest 和開發者自己的啟動紀錄。其中第 33–42 行（22:35）有 4 個 request_id：`6ddc34c5`、`bdc888be`、`12cc8152`、`b75e4e5d`。那一段有啟動紀錄但沒有關閉紀錄，來源沒有說明。報告只引用第 65–73 行，所以不影響判定，但這和 r1 附註的情況一樣。
- 報告 1.3 節的 HTTP `Date` 標頭比日誌時間早約 1～1.7 秒。這可以用 uvicorn 每秒才更新一次日期標頭的快取來解釋，不視為矛盾。
- `tokens.css` 的元件規則裡有大量寫死的 px 值（例如第 118–120 行的 `width: 240px`、`padding: 22px 14px`）。SPEC 8.1 的表格把圓角、模糊等尺寸也列為設計規範，建議拆檔時一併改成變數。

---

## 審查總結

**通過（17 項）**
- 1.1 models 套件拆分，每個檔案都小於 300 行
- 1.2 `alembic check` 一致
- 1.3 25 張業務表、36 個索引、4 個 HNSW 索引、初始資料都還在
- 1.4 OQ-001～007 已補齊
- 2.1 四個受版控檔案已沒有明文預設密碼
- 2.2 `.env` 的真實密碼與這些檔案不同，舊密碼已被資料庫拒絕
- 2.3 資料庫密碼已納入 `secret_values()`
- 3.1 tsx 檔案沒有寫死色碼、沒有 `style=`
- 3.3 前端建置通過
- 4.1 commit 已固定
- 4.2 `log_db_write` 已移到 commit 之後
- 4.3 pytest 4 passed
- 4.4 證據日誌 SHA-256 相符
- 4.5 片段逐字一致
- 4.6 沒有金鑰外洩
- 4.7 片段中的 request_id 都已註明來源
- r1 的 3 項不通過，按 r1 指出的範圍都已修正

**不通過（2 項，都屬輕微，也都是新發現）**
1. `frontend/src/styles/tokens.css:186` 在 `.nav-item:hover` 寫死了 `rgba(148, 163, 184, 0.12)`，違反 SPEC 8.1「元件只引用變數」。
2. `frontend/src/styles/tokens.css` 有 457 行，超過 SPEC 3.2 規則 7 的約 300 行上限。它也混入了元件規則，和 SPEC 目錄結構中「設計規範的變數」的定位不符，而且 `open-questions.md` 沒有記錄。

**無法驗證（3 項）**
1. 1.3 節的實機 uvicorn 與 Vite 代理呼叫：服務沒有在跑，只能做日誌與 request_id 的交叉比對。
2. 關掉後端後代理回 500：沒有日誌也沒有其他證據，無法重現。
3. 模型載入耗時與顯卡用量：要等第 3 步之後才能查。

這個工作階段處於計畫模式，所以本報告只印在這裡。依 SPEC 12.3，要存成 `docs/reviews/stage-1-r2.md`（目前是空檔）需要由開發者處理。
