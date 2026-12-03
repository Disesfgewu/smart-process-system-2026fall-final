本次全程唯讀。r3 多數證據已補齊，但 **Blocking #1、#5 仍未解決**，不足以通過階段 10。

1. **Blocking #5：仍可沿用既有工單繞過停用限制。**

   [mcp_server.py:128](/mnt/c/Users/martin/smart-process-system-2026fall-final/backend/app/agent/mcp_server.py:128) 僅在傳入非空 `expected_list_code` 時檢查停用狀態；省略此參數時，[inspection_classify.py:113](/mnt/c/Users/martin/smart-process-system-2026fall-final/backend/app/services/inspection_classify.py:113) 仍沿用 `inspection.list_id`，讀取工單並回傳 `expected_counts`。

   **r3 原始日誌已直接證實此路徑**：[app.log:2112](/mnt/c/Users/martin/smart-process-system-2026fall-final/docs/evidence/stage-10-r3-app.log:2112) 停用工單工具後，明帶工單編號的呼叫被拒；隨後省略編號的呼叫卻以 `list_id=3` 完成比對、回報成功，之後才重新啟用工具。

   新增測試甚至將後者斷言為成功，未檢查其工單資料是否外洩。本次亦以原始函式搭配記憶體資料替身重現，確認缺口仍在，違反 SPEC 6.2.4。

2. **Blocking #1：T16 有真實執行與分數，但定位、計數仍錯誤。**

   黑邊裁切、`0.85` 面積過濾、確認日誌及 Detection 欄位持久化均已實作；類別 33 未命中的原始紀錄也已補齊。然而，類別 30 的成功判定不成立：

   - [資料集標註:2](/mnt/c/Users/martin/smart-process-system-2026fall-final/data/tless/test_primesense/000002/scene_gt.json:2) 顯示該幀只有物件 5、6、7 各一個；[類別對應:915](/mnt/c/Users/martin/smart-process-system-2026fall-final/data/tless/eval_manifest.json:915) 確認類別 30 對應物件 7，因此正確數量為 **1**。
   - [T16 SQL:3456](/mnt/c/Users/martin/smart-process-system-2026fall-final/docs/test-report.md:3456) 的 detection 823 為 `(173,97,350,363)`，涵蓋整組零件，也包含 detection 821，卻以 `0.8051` 判為 `known`。截圖同樣可見這個群組大框。
   - 系統因此顯示 **2 個確定、3 個候選**，仍有錯誤計數；不能宣稱「緊密框出 3 個類別 30 零件」。報告、OQ-026、REC-025 的成功敘述須修正。

其餘指定項目的查核結果如下：

| 項目 | 判定與依據 |
|---|---|
| Blocking #2：T3／T4／T5 | 封存證據一致：候選 `321／N-0321` → 類別 `171`；T5 SQL 為 `0.9877`，畫面與回答四捨五入為 `0.988`；OQ-025、REC-025 已同步。 |
| Blocking #3：T20 | 證據修正通過：刪除對話 `321`；精確 SQL 顯示對話不存在，inspection `667`、tool_call `1456／1457` 保留且 `message_id=NULL`，與日誌一致。 |
| Blocking #4：T11 | 證據修正通過：數量統一為 `34`，已包含 `30d20bbe` 的 `refresh_provider` 原文及取出指令。 |
| 測試清理、T21 恢復斷言 | 靜態查核通過：建立流程已移入 `try/finally`，恢復模型有 HTTP、回應及資料庫斷言。 |
| pytest、快照 | 指定 SHA-256 正確；實錄列出 **46 passed**。26 表前後**列數字典**完全相同，但這不能證明所有欄位內容完全相同。 |
| 日誌完整性 | 指定 SHA-256 正確，共 2,966 行；**654 行逐字一致、92 處省略數量正確、51 條取出指令成功**，未省略受保護事件。 |
| 行數、機密、型別 | 141 個來源檔均 `<300` 行；8 組機密實值掃描 234 檔，零命中；TypeScript 檢查通過。 |
| 10.5 啟動範圍 | 已如實揭露為預建環境重新啟動，不能視為全新環境完整安裝驗證。 |

本次以 AST 載入原始函式，重新執行五項既有純函式測試及三項補充檢查，均通過。唯讀 PostgreSQL 連線失敗，因此未獨立重查目前資料庫，也未重跑會寫入資料的完整整合測試；上述封存證據與現場驗證已分別標明。

須補上既有工單路徑的停用防護與回歸測試，並修正 T16 群組框及重複計數後重測。

結論：不通過