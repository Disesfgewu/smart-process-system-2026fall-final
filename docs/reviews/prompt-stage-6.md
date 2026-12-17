你是獨立的審查者（Claude Code / Opus）。請依專案根目錄的規格文件《實驗用 Prompt SPEC：零件檢驗助理第一版.md》審查**第 6 步（助理使用本機模型、問助理畫面、即時步驟、核准流程）**的成果。

規則：
1. 只相信你自己看到或執行出來的結果，不要修改任何檔案。
2. **請把完整逐項檢查報告（包含檔案與行號、你親自執行的指令與輸出）直接印在你的最終回覆文字中（stdout）**，不要只寫在外部計畫檔。
3. 每一項給出「通過」、「不通過」或「無法驗證」並附依據。
4. 至少親自執行 3 條本步驟相關的檢查或唯讀測試（注意：請勿永久更動資料庫 24 類／576 樣本或改寫 `logs/app.log`／`docs/evidence/`）；計算 `docs/evidence/stage-6-app.log` 的 SHA-256，並用 `docs/test-report.md` 寫的 `sed` 指令取出第 6240–6355 行逐字比對。

本步驟檢查項目（對照 SPEC 3.2、3.3、4.8、6.1–6.5、7.2、8.1–8.4、10.4、12.5）：
1. **程式結構與共用服務層規範（SPEC 3.2、3.3）**：
   - 檢查 `backend/app/agent/{client,events,prompt,mcp_server}.py`、`backend/app/services/{chat,chat_helpers,chat_inspections,chat_models,candidate}.py`、`backend/app/api/{chat,inspections}.py` 與 `frontend/src/{pages/ChatPage,hooks/useChatSession,api/chat,i18n/chat,i18n/zh-TW,styles/chat,styles/tokens}.*` 及 `frontend/src/components/Chat*.tsx` 行數是否全數 `< 300` 行。
   - 確認 `app/agent/` 不直接呼叫 `db.add`/`db.delete` 或私自 `db.commit()`；確認所有寫庫均透過 `commit_and_log`；確認 `backend/skills/skills.json` 為 `{}` 避免載入套件預設不相關 skill。
2. **問助理後端 API、SSE 事件與核准流（SPEC 6.2、6.5、7.2、4.8）**：
   - 檢查 `backend/app/api/chat.py` 與 `inspections.py` 是否完整提供 SPEC 7.2 端點：`POST /api/images`、`POST /api/conversations`、`GET /api/conversations/{id}`、`DELETE /api/conversations/{id}`、`POST /api/conversations/{id}/messages`、`GET /api/conversations/{id}/events`、`GET /api/inspections/{id}`、`POST /api/inspections/{id}/find-same`、`POST /api/approvals/{id}/approve`、`/reject`。
   - 確認 SSE 支援 SPEC 7.2 全部 6 種事件（`step_started`, `step_finished`, `approval_required`, `approval_resolved`, `message`, `run_failed`），且 `DELETE /api/conversations/{id}` 保留 `inspection` 與 `tool_call`（`message_id = NULL`）並透過 `commit_and_log` 寫入日誌。
   - 確認 `prompt.py` 納入 SPEC 6.5 全部回答規則（繁體中文白話先講結論、只用類別編號、不猜測、缺圖追問、不露英文工具名稱）。
3. **前端「問助理」畫面與 8.2/8.4 UI 規範**：
   - 確認 `frontend/src/pages/ChatPage.tsx`、`hooks/useChatSession.ts`、`components/{ChatPhotoCard,ChatApprovalCard,ChatMessageList}.tsx` 符合 SPEC 8.4 與 mockup，包含標題列標籤、「顯示步驟／收合步驟」切換、「刪除這段對話」含 `alertdialog` 再確認、右側照片區點選零件與「找出一樣的」、核准卡等待／決議切換與 SVG `viewBox` 疊圖（無 `style=`、無硬編碼 `#hex`／中文／假資料）。
   - 親自執行前端 Vite build 或檢查 `npm --prefix frontend run build` 通過與靜態規範檢查通過。
4. **測試執行、實機日誌、資料庫與 SHA-256（SPEC 10.4）**：
   - 執行 `PYTHONPATH=backend backend/.venv/bin/python -m pytest backend/tests/test_stage6_chat.py backend/tests/test_stage5_mcp.py -k "architecture" -v`（或全套唯讀檢查），並核對無暫存垃圾殘留。
   - 計算 `sha256sum docs/evidence/stage-6-app.log` 與 `docs/test-report.md` 比對；執行 `sed -n '6240,6355p' docs/evidence/stage-6-app.log` 與報告逐字比對。
   - 查詢 PostgreSQL `part_class`、`sample_image`、`candidate`、`conversation`、`tool_call` (`323,324,325`)、`approval` (`59`)、`model`，確認 24 類／576 樣本完整、三方一致，且 `OQ-018`、`OQ-019`、`REC-016` 如實記錄。

最後請列出「審查總結」，清楚列出所有「通過」、「不通過」與「無法驗證」的項目。
