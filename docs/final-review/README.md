# 最終審查報告包（Claude Code，2026-12-03）

- `report.html`：完整審查報告，含 9 張圖表、可行性判定表、SPEC 修訂清單、計畫書建議與截圖。直接用瀏覽器開啟，不需要網路。
- `img/`：步驟 10 r3 的關鍵實機截圖（T01、T05、T10、T13、T16、T18、T20）。

## 給 agy 的交接重點
1. 步驟 10 尚未結案。Codex r4 已修改 `locate.py`、`mcp_server.py`、`expected_list.py` 與相關測試，但當時 PostgreSQL 連不上，pytest 出現 13 項 setup error。接下來要在資料庫可連線時重跑 pytest 和 T10／T16，再交獨立審查（stage-10-r4），最後執行 `stage-final.md`。
2. `summary.md`、OQ-026、REC-025 中「T16 緊密框出 3 個」的成功敘述要修正。依 `scene_gt.json`，類別 30 的真值只有 1 個。
3. `eval_results.json` 早於 r2–r4 的修正，結案前應重跑 `run_eval.py`，並在報告中列出新舊數字對照。
4. 專案負責人會依照本報告修訂 SPEC 和計畫書。報告中「不可行」的項目（工單自動比對、範例計數、Google 文字比對），請不要用調整門檻或報告措辭的方式包裝成通過。
5. **專案負責人已決定採用方案 (b)（2026-12-03）**：放寬「不訓練」，但只訓練與類別無關的零件偵測器，分類與新類別仍使用 DINOv2 特徵比對、不訓練。細節見 `report.html` 第 6-B 節。在 SPEC 改版之前，請不要自行開始訓練。
