# 第 1 步審查結果

第 1 步大致完成：開發者報告裡寫的數字我都重查過，全部相符；日誌片段與日誌檔逐字一致。但有 3 項輕微的「不通過」，依 SPEC 12.2，修好之前不能進入第 2 步。

我沒有改任何專案檔案。唯一的副作用是：跑 pytest 時，測試自己往 `logs/app.log` 追加了 11 行。`docs/evidence/stage-1-app.log` 在測試前後的 SHA-256 相同。前端建置輸出到 `/tmp`，沒有覆蓋 `frontend/dist`。完整報告（每一項的檔案行號、指令與輸出）寫在 `/home/martin/.claude/plans/claude-code-opus-pure-wind-of-461282ec-7894-4734-bbfe-2a506d7a9bc0.md`。

## 我親自重跑的檢查
1. **套件版本**：用 `backend/.venv/bin/python` 查到 Python 3.11.18、torch 2.5.1+cu121（CUDA 可用，GTX 1060 6GB）、torchvision 0.20.1+cu121、numpy 1.26.4、transformers 4.46.3、timm 1.0.11、disesfgewu-agent 1.7.0，全部符合 SPEC。
2. **資料庫**：用 psql 查到 26 個 relation（19 張一般表 + 6 張向量表 + `alembic_version`）和 36 個索引，其中 4 個是 HNSW cosine 索引，向量維度分別是 384 和 768。欄位、型別、檢查約束、唯一性、外鍵的刪除行為逐表比對，都與第 4 節相符。`alembic check` 回報 `No new upgrade operations detected`，表示程式裡的表定義與資料庫一致。`tool_setting` 有 8 筆，名稱與 6.1 一字不差；`model` 有 2 筆，只有 vits14 是啟用中。
3. **pytest**：`4 passed, 1 warning`，與報告相符。
4. **前端建置**：型別檢查通過，`vite build` 處理了 41 個模組，沒有錯誤。
5. **日誌檔 SHA-256**：算出 `6ae5898b…4f99`，與報告相同。用報告寫的 `sed` 和 `grep` 指令取出片段，再用 `diff` 和報告貼的內容比對，完全一致。
6. **金鑰掃描**：拿 `.env` 裡的實際值（完整值和頭尾各 8 碼）去搜尋 docs、logs 和 frontend，結果是 0 命中。本報告沒有寫出任何金鑰值。

## 審查總結

**通過（31 項）**
- 第 2 節：Python、torch、torchvision、numpy、transformers、timm、disesfgewu-agent 的版本，以及 React 18、Vite、TypeScript、沒有用元件庫。
- 第 4 節：資料表、欄位、約束、索引、向量表，`tool_setting` 與 `model` 的初始資料，以及 open-questions 的 OQ-002 確實記錄了「22 張邏輯表 vs 25 張實體表」。
- 日誌：格式、啟動事件（版本、不含金鑰的設定、GPU 資訊、資料庫連線結果）、每個請求的 request_id 與進出紀錄和耗時、檔案輪替設定；證據檔與報告都不含金鑰。
- 前端：畫面文字集中在 `zh-TW.ts`，沒有寫死的業務資料，建置通過。
- 報告誠實度：pytest 結果、SHA-256、日誌逐字比對、報告中其他數字、README 寫的埠號與路徑都對得上，也沒有任何模型訓練的程式。

**不通過（3 項，都屬輕微）**
1. **規格差異沒有寫完整**：`docs/open-questions.md` 沒有記錄以下幾件事：
   - SPEC 第 7 節沒有的 `/api/health` 路由，以及用 `?poll=1` 跳過日誌的做法；
   - `backend/app/db/models.py` 有 515 行，超過 3.2 規則「約 300 行」的上限；
   - 測試直接寫入正式的 `logs/app.log` 和正式資料庫；
   - 下一項的資料庫密碼問題。
2. **資料庫密碼出現在受版控的檔案**：`.env` 實際使用的資料庫密碼和預設值相同，而這個預設值以明文寫在 `.env.example:22,25`、`backend/app/config.py:20`、`docker-compose.yml:8`。這違反 SPEC 3.2 規則 4「金鑰與密碼只出現在 `.env`」。資料庫只綁在 127.0.0.1，所以風險低。
3. **元件寫死色碼**：`frontend/src/components/Sidebar.tsx:91` 寫死 `stroke="#0F172A"`，違反 8.1「元件只引用變數」。`EmptyPageShell.tsx` 也有用 inline style 寫死的間距。

**無法驗證（3 項）**
1. 啟動時「每個模型的載入耗時與顯示卡用量」：第 1 步還沒有載入任何影像模型，要等第 3 步之後才能查。
2. 報告 1.3 的實機 uvicorn 與 Vite 代理呼叫：日誌裡有對應紀錄，但後端（28401）和前端（28402）目前都沒有在跑，我沒有重新啟動驗證。
3. 「關掉後端時代理回 500」：這種情況本來就不會留下日誌，報告也沒有附截圖或原始輸出，查不到證據。

**附註（不影響判定）**
- disesfgewu-agent 是從 git 的 `@main` 安裝，沒有固定 commit，之後重新安裝可能拿到不同版本。
- `session.py` 在資料寫入確定（commit）之前就記錄 `db insert`；如果寫入失敗，日誌會記到沒有實際寫入的資料。
- 證據日誌第 35–36 行和第 41–42 行各有一次 health 請求，報告沒有說明是哪裡來的。

這個工作階段沒有 ExitPlanMode 工具，所以報告只存在上面那個計畫檔裡。依 SPEC 12.3，要存成 `docs/reviews/stage-1.md` 需要由開發者處理。
