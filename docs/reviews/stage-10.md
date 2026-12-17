# 第 10 步獨立審查報告（刪除規則、T1–T21 全量驗收、乾淨啟動）

刪除規則的程式實作、SSE 修復、日誌雜湊、重啟證據與乾淨啟動都經得起查核。但測試報告本身有誠實性與 10.4 證據規範的問題，**結論為不通過**。

所有判斷都是我親自讀檔、對日誌重跑 `sed`/`grep`、以唯讀方式查詢 PostgreSQL 得出的。沒有印出任何金鑰值。`pytest` 會寫入正式資料庫，所以本次沒有重跑，44 passed 這個數字沒有經過我的驗證。

---

## 1. 通過項目

**刪除樣本與最後一張保護（SPEC 4.8、T18／T19）**
- 剩餘張數判斷：`backend/app/services/sample_ops.py:173-182` 先計算類別樣本數，`<= 1` 時拋出 `ERR_LAST_SAMPLE_CANNOT_DELETE`。`backend/app/errors.py:91-95` 定義的代碼是 `last_sample_cannot_delete`，狀態碼 409，附白話說明與處理方式。
- 向量清除：`sample_ops.py:185-190` 逐一走過 `VECTOR_TABLES_BY_MODEL`（`db/models/vectors.py:110`，包含 vits14 與 vitb14），刪除該樣本的向量。
- 檔案刪除：`sample_ops.py:217-218` 只在 `source == "user"` 且路徑以 `samples/` 開頭時刪 PNG，而且是在 commit 之後才刪，不會誤刪 `dataset` 原始資料。
- 重算原型與門檻：`sample_ops.py:201-214` 對每個仍有向量的模型重算。我實際呼叫 `compute_class_prototype`：只剩 1 張時門檻為 `0.75`，正確。
- 路由：`backend/app/api/classes.py:40-42` 的 `DELETE /api/samples/{id}` 只呼叫 services，符合分層規則。
- 前端：
  - `ClassDetailCard.tsx:117-176`：選取樣本後要按兩次（「刪除這張樣本」→「確定刪除」），符合二次確認。
  - `sample_count <= 1` 時隱藏刪除鈕，改顯示 `lastSampleNotice`。
  - `ClassesPage.tsx:102-117`：刪除成功後重新載入摘要與詳情，失敗時顯示錯誤。
  - 畫面文字都放在 `i18n/zh-TW.ts:65-73`。
- MCP 沒有暴露刪除：`agent/mcp_server.py` 只註冊 8 個 SPEC 工具，沒有任何刪除工具。

**SSE 連線池修復**
- `backend/app/api/chat.py:85-122`：`/events` 已經不再用 `Depends(get_db)`。現在先用 `with get_session_factory()() as db:` 短暫確認對話存在，把連線還回池子後才進入 `StreamingResponse`。
- keepalive 逾時時會呼叫 `request.is_disconnected()`，`finally` 裡會取消訂閱。

**日誌雜湊與 request_id**
- `docs/evidence/stage-10-app.log` 共 32,523 行，`sha256sum` 結果與報告的 `99b8c293…305e` 完全一致。
- 報告引用的所有 request_id 都在日誌裡找得到，包括 `90bbb47c`、`38f5c9a1`、`c6840270`、`36546356`、`afae6d35`、`c293a4a1`、`8e335317`、`902fc2a1` 等。
- 報告貼出的日誌行（除了 B3 提到的那一行）都能在日誌中逐字找到。

**T14 真實重啟**
- 依序找到以下紀錄：
  - L31417 `[shutdown]`（16:04:10）
  - L31417 之後的 `[startup versions_and_config]`（16:04:54）
  - `c293a4a1` 的 `service.catalog.detail class_id=144`
  - `8e335317` 回傳 `total=25`
  - `902fc2a1` 回傳 `total=13`
  - `c1bdfacb` 的待核准數為 3
  - L31513-31514 T21 `DELETE /api/providers/google/key` 回 409
  - `3b77a73b` 切回 `qwen2.5:3b`

**其他測試的三方對照（畫面、日誌、資料庫）**
- T4：核准前 `a9a05964` 的 `list_classes total=24`，報告沒有引用，但我在日誌中找到了。
- T7：第 1 次嘗試 `image_too_large`，第 2 次 `allow_downscale=True` 成功。
- T10：`mcp.tools_list count=7`。
- T13：`07f5672a` 的 4 次 `llm.exchange` 都是 `gemini-3.5-flash-lite`。
- T18：`sample_count=1, threshold=0.75`。
- T19：截圖 `t19.png` 顯示 25 類、577 張（576+1），並隱藏刪除鈕、顯示提示，與日誌的 409 一致。

**資料庫目前狀態（唯讀查詢）**
- `part_class` 共 24 筆，全部 active，ID 範圍 25–48。
- `sample_image` 576 筆（user 來源 0 筆），兩組向量表各 576 筆、原型表各 24 筆。
- `inspection` 1、`candidate` 0、`conversation` 0、`message` 0。
- `data/uploads/` 與 `data/samples/` 都沒有檔案。
- 類別編號序列停在 149，不會重複使用編號。
- 作用中模型：`dinov2_vits14`、`qwen2.5:3b`。

**OQ-025／REC-023 揭露**
- 三種現象都有如實寫出：`000001` 相似度 `0.544 < 0.7753` 的尺度落差、OWL-ViT `raw_count=0`、重複樣本的 LOO 門檻過緊。
- 我實際驗算：兩筆相同向量算出的門檻是 `1.0`，與 OQ 的描述一致。

**README 與乾淨啟動**
- 埠號 28432（compose）、28401（uvicorn 與 vite proxy）、28402（vite）、11434（Ollama）彼此一致。
- README 引用的 `requirements.txt`、`alembic.ini`、三支 scripts、`package.json` 都存在。
- `.env.example` 的金鑰欄位全部是空值。`.env`、`data/`、`logs/` 都已被 `.gitignore` 排除。
- 日誌 L32512-32523 有乾淨啟動、health 200 與 shutdown 的紀錄。

**程式規範**
- 全專案 `.py`、`.ts`、`.tsx`、`.css` 檔案最多 297 行，都 `< 300`。
- `frontend/src` 沒有 `style=`。`tokens.css` 以外沒有十六進位色碼或 rgb/hsl。
- 中文只出現在 `i18n/` 子模組和 CSS 註解。
- `vision` 沒有引用 `db`、`api`、`services`。
- `tsc --noEmit` 通過。

**金鑰洩漏掃描**
- 用 `.env` 的 6 組機密，加上 shell 環境的 `NVIDIA_API_KEY`，對整個專案（含 `logs/`、`docs/evidence/`）做位元組比對，結果是 0 命中。

---

## 2. 不通過項目

**B1. T16 實際沒有完成，卻標為「通過」（違反 SPEC 0.3 與 12.5「誠實」）**
- 日誌 `76ae5b4b`：`locate_parts(find_mode='class', class_id=33)` 回報 `no_parts_found`。助理最後回答「**找不到可確認為類別 33 的零件，數量為 0**」，截圖 `t16.png` 也是這樣。
- 這張場景（`000006/000002`）對應的工單 W-0006 本身就包含類別 33。也就是說，用該類樣本當範例去找的功能失敗了。
- 報告卻寫成「接著 `all` 查驗 4 個零件如實回覆」並判為通過。

**B2. T5 沒有達到預期結果，卻標為「通過」**
- SPEC 的預期是「同一零件再上傳時歸入該編號」。
- 日誌 `e335e246` 顯示結果是 `undetermined`，助理也明確說「無法確定屬於哪一類」。
- 原因已在 OQ-025 揭露（重複樣本讓門檻變成 1.0），但依 SPEC 10.3，這條應該記為未通過並寫明原因，不能用註記改判成通過。

**B3. 10.4 的日誌片段不是「原樣貼上」**
- 報告寫的 `sed -n` 範圍，跑出來的行數和貼出來的行數不一樣：

  | 區塊 | `sed` 實際行數 | 報告貼出行數 |
  | --- | --- | --- |
  | T1–T2 | 14 | 3 |
  | T15–T16 | 4 | 3 |
  | T6–T20 | 11 | 7 |
  | T11–T21 | 17 | 10 |

- 被省略的包括 API 的進入與離開，例如 `API DELETE /api/conversations/196 status_code=200`、`API PUT …/google/key status_code=400`，還有多筆 `db insert`／`db update`。省略處沒有標明省略了幾行，違反 10.4 第 2 條。
- L31417 的 `[startup versions_and_config]` 被截斷改成 `...}}`，與原始日誌不一致，違反 10.4 第 1 條「一個字都不改」。

**B4. 每條測試的證據不符合 10.4 的要求**
- 很多 request_id 完全沒有日誌片段：T3 `968b72a8`、T17 `031c915d`、T5 `102f6691`／`e335e246` 的判定、T6 `c35b33c2`、T10 `5202c93a`／`2f3bca82`、T14 `8e335317`／`902fc2a1`、T15 `63cea42e`。
- T1 只貼了 user_message，沒有貼判定結果。
- 每條測試都缺「資料庫證據」，也就是查詢結果。
- 「取出方式」用的是行號，不是能取出該 request_id 全部紀錄的指令。
- 依 10.4，沒有日誌片段的測試應記為未執行。

**B5. T1 的物件編號寫錯，三方對不上**
- 表格寫「改測 `obj 25->48`」。
- 但資料庫顯示類別 48 的樣本來自 `train_primesense/000029`，OQ-025 寫的也是「物件 29」，所以應該是 obj 29。

**B6. 刪除規則的測試有缺口（SPEC 10.1「刪除規則一定要有測試」）**
- `test_stage10_delete.py:38-71` 只檢查 vits14 的表，沒有檢查 vitb14 的向量也被刪除。
- 沒有測試驗證 `dataset` 來源的樣本刪除後原始檔仍在（需求 c）。
- 沒有斷言刪到剩 1 張時門檻回到 `0.75`（需求 d）。
- T21 那段在 `has_anth` 為 False 時會直接跳過，不會失敗也不會提示，可能出現假性通過。

---

## 3. 修改建議

- **B1**：把 T16 改為「未通過」，寫明 class 模式回報 `no_parts_found`、助理回答 0。新增一條 OQ 說明範例找法在 `000006` 場景找不到類別 33，並調查 `find_mode='class'` 的偵測與比對門檻。
- **B2**：把 T5 改為「未通過（原因：OQ-025 第 3 點，重複樣本讓 LOO 門檻變成 1.0）」。修法方向：
  - 核准建立類別時，對候選圖做去重。
  - 或在 `compute_class_prototype` 加上門檻上限（例如 0.90）。
  - 修完後重跑 T5。
- **B3**：用 `grep -F '| <rid> |' docs/evidence/stage-10-app.log` 重新取出完整片段，原樣貼上。需要省略時寫「（省略 N 行）」，而且保留 API 進入與離開、tool.call、db 寫入、ERROR。不可截斷任何一行。
- **B4**：T1–T21 每條補上：
  - 全部 request_id 的完整片段，或依規則省略的片段；
  - 用 grep 取出的指令；
  - 當時的 DB 查詢結果，例如 `select … from sample_image where sample_id=1303`、`class_prototype_vits14 where class_id=144`、`inspection`／`tool_call` 在 T20 前後的筆數。

  資料庫已經恢復乾淨基準，所以如果當時沒有存下查詢結果，需要重跑測試來取得。
- **B5**：把 T1 的描述更正為 `obj 29 → 類別 48`。
- **B6**：在 `test_stage10_delete.py` 補上：
  - 斷言所有 `VECTOR_TABLES_BY_MODEL` 的向量都被刪除；
  - 建一筆 `source='dataset'` 的樣本，刪除後確認原始檔還在；
  - 刪到剩 1 張時斷言 `threshold == 0.75`；
  - T21 缺前提時用 `pytest.skip` 明確標示，或自己建立前提。

**可選改善（不影響結論）**
- `delete_sample_service` 沒有鎖定。兩個請求同時刪同一個 2 張類別的不同樣本，可能都通過檢查，最後類別變成 0 張。建議在計數前對 `part_class` 列執行 `SELECT … FOR UPDATE`。
- 如果某個模型的剩餘向量是 0 但原型列還在，原型不會被更新，會留下過期資料。可以考慮在這種情況下刪除或標記該原型。
- `/events` 的存在檢查用的是會載入完整對話的 `get_conversation_detail_service`，改用輕量的 `db.get(Conversation, id)` 就夠了。

---

## 4. 結論

**不通過**
