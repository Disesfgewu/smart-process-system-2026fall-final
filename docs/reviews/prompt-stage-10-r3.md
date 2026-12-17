請作為獨立審查員（read-only 模式），依據專案規格書 `實驗用 Prompt SPEC：零件檢驗助理第一版.md` 與前次審查 `docs/reviews/stage-10-r2.md`，對 **階段 10 複審 r3** 進行獨立嚴格審查，並明確給出 `結論：通過` 或 `結論：不通過`。

請直接查核以下針對 `docs/reviews/stage-10-r2.md` 五項 Blocking 問題與五項建議事項的實際修正與一手的 r3 證據：

1. **Blocking #5（禁止 `classify_parts` 跨工具繞過停用限制）**：
   - `backend/app/agent/mcp_server.py`（`classify_parts` 帶入 `expected_list_code` 時先檢查 `check_tool_enabled(db, "get_expected_list")`）。
   - `backend/tests/test_stage10_delete.py` 新增之 `test_t10_disabled_expected_list_cannot_be_bypassed_via_classify_parts` 與 `docs/evidence/stage-10-r3-pytest.txt`。
2. **Blocking #1（T16 範例尋物、黑邊裁切、整圖大框過濾與確認分數落盤／日誌）**：
   - `backend/app/services/vision_db.py`（`_tight_crop_foreground`）、`backend/app/vision/locate.py`（`MAX_EXAMPLE_BOX_AREA_RATIO = 0.85`）、`backend/app/services/inspection.py`（`[vision.locate.confirm]` 日誌與 `Detection` `class_id`/`decision`/`similarity` 落盤）。
   - `docs/evidence/screenshots/t16.png`、`docs/test-report.md` 階段 10 r3 `T16` 段落、`docs/open-questions.md`（`OQ-026`）與 `docs/evidence/stage-10-r3-app.log` 中類別 33 未命中與類別 30 緊密命中之原始日誌。
3. **Blocking #2（T3／T4／T5 候選編號與相似度三方一致）**：
   - 比對 `docs/test-report.md` T3/T4/T5、`docs/evidence/screenshots/{t03,t04,t05}.png`、`docs/evidence/stage-10-r3-app.log`、`OQ-025` 與 `REC-025`。
4. **Blocking #3（T20 精確主鍵、對話已刪與雙表稽核保留）**：
   - 比對 `docs/test-report.md` T20、`docs/evidence/screenshots/t20.png`、`docs/evidence/stage-10-r3-app.log` 與 `conversation`、`inspection`、`tool_call` 三項精確主鍵 SQL 實證。
5. **Blocking #4（T11 模型數量與 `service.models.refresh_provider` 完整取出指令）**：
   - 比對 `docs/test-report.md` T11、`docs/evidence/screenshots/t11.png` 與 `docs/evidence/stage-10-r3-app.log`。
6. **建議事項與其餘查核**：
   - `backend/tests/test_stage10_delete.py` 全數建立／清理皆納入 `try/finally` 及 T21 模型恢復斷言。
   - `docs/evidence/stage-10-r3-pytest.txt`（46/46 passed，SHA-256 `aada1d400b8d263b5b3cc1f8f73bb4f115eca37b9338f791ca0f2d98084448c1`）與 26 張 public 資料表前後快照完全一致（`DB_SNAPSHOT_IDENTICAL`）。
   - `docs/evidence/stage-10-r3-app.log`（SHA-256 `6bddd47ddae33cc890fba94d80cae5bf319f05ac4fe0be5c34ced310ef44332e`）、逐字比對、省略行標記、單檔 `< 300` 行與 `.env` 機密無洩漏。
   - `docs/test-report.md` 10.5 乾淨啟動說明範圍如實揭露。

請以繁體中文輸出精簡嚴謹的審查報告，最後明確寫出 `結論：通過` 或 `結論：不通過`。
