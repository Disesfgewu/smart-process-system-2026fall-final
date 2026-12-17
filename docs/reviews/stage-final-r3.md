# Stage Final r3 獨立複核報告（唯讀）

## **審查結論：通過**

r2 的 3 項阻斷項（F1–F3）和 5 項建議（#1–#5）都已修好，修法和文件說法一致。

本次只讀取檔案、做靜態比對與計算雜湊。唯一執行的是 `test_wp3_runtime_unit.py`，執行時已關閉 pytest 快取、不寫入 `.pyc`，暫存檔只放在 `/tmp`。沒有修改任何專案檔案，只寫了審查程序規定的計畫檔。

---

## 一、阻斷項

| 項目 | 結果 | 依據 |
|---|---|---|
| **F1** 三種 `find_mode` 都做緊密裁切 | ✅ | `inspection.py:149` 已拿掉 `if find_mode == "all"`。`all`、`class`、`example` 三種模式都先做 `tight_crop_foreground(thr=25, margin=0.05)`，再送進 `extract_embeddings`（內含 `pad_to_square`）。參數和 `sample_ops.py:61`、`model_activation.py:116`、`recompute_tight_samples.py:41`、`vision_db.py:250` 相同。 |
| F1 測試 | ✅ | `test_wp3_runtime_unit.py:171-270` 用 3 種模式 × 2 條向量路徑（沿用偵測向量／重新取向量）組成 6 組測試。測試檢查以下幾點：<br>• 每次都呼叫一次緊密裁切，參數正確；<br>• 保存的樣本圖和模型輸入的像素完全相同（42×42）；<br>• 樣本向量、偵測向量、重算向量三者一致（誤差 1e-6 內）。<br>若換回舊的 `if find_mode == "all"`，`class`／`example` 兩種模式的 `assert_called_once` 會失敗。**我實際執行，15/15 passed**（原有 9 筆加新增 6 筆）。全檔 270 行，未超過 300 行。 |
| **F2** 最終 pytest 封存 | ✅ | 實算 SHA-256 為 `ad51c87e00f7239bdb0e008d69346c556042f31d70e70694300de2b5985fae91`，和指定值一致。檔案內容為 `302 passed, 13 warnings in 104.92s`，共 302 筆 PASSED，沒有 FAILED 或 ERROR，其中有 6 筆是新增的測試。封存時間 22:57:25，晚於程式碼修改（22:53–22:54），之後也沒有程式碼再被修改。 |
| F2 文件更正 | ✅ | r2 點名的五處（`summary.md`、`record.md:254/271`、`open-questions.md:40`、`progress.md:31`）都已改寫：r4 原本 102 passed（`e6dbcf1b…`），22:10:28 被覆寫成 287 passed（`3899bda6…`，現值和實算一致）。各文件也改為引用 `stage-final-pytest.txt`，並承認「180 passed」那次沒有封存原始輸出。`progress.md:10` 表格與 `record.md:220` 的 r4 條目也同步更正了。 |
| **F3** 分類設定的選型洩漏 | ✅ | `record.md` REC-029 第 1 點明確寫出：`cls_bench.py` 用全部 600 張單件和 200 張場景選型，`scene_crops()` 沒有依 split 過濾，並列出 19:39 → 19:56 → 21:37 的時間順序，結論是「E1–E4 不能視為嚴格獨立保留集」。 |

## 二、Non-blocking #1–#5 揭露

`summary.md`、`record.md`、`open-questions.md`、`test-report.md` 四份文件都逐字含有下列五點：

- **#1** `eval_checks.py` 在 22:32 補上 `status=='error'` 守衛；跑分當時的評分器版本沒有封存；建議以後每次 run 記錄 SHA-256。
- **#2** Gemini `run_id=57` 的 A14–A21 共 8 題因 HTTP 429 失敗，共 18 次 LLM 錯誤；文件寫明這個分數不等於模型能力。
- **#3** A03、A11、A15 的 `check` 是空的，評分偏寬；`answer_any` 用的是產品規則的關鍵字，不算洩題。
- **#4** 單件測試圖和樣本取自同一段轉盤拍攝，視角差中位數約 15°、最小 3.9°；未見類 28、30 是依 SPEC 挑選的獨特類別；文件說明這會讓分數偏樂觀。
- **#5** 移除群組大框的構想來自 T16（report 場景 000002）；但最終仍依 tune F1（0.8189 > 0.8096）選定。

## 三、底線抽查

- **行數**：所有受限檔（`.py`、`.ts`、`.tsx`、`.css`）都少於 300 行，最大是 298 行。
- **密鑰**：用金鑰格式掃描，只命中測試用的假字串（`sk-ant-invalid…`、`nvapi-never-leak…`）。`.env` 有被 `.gitignore` 排除。
- **歷史審查檔**：`docs/reviews/` 裡比 r2 新的檔案只有 `prompt-stage-final-r3-opus.md` 和 0 位元組的 `stage-final-r3.md`。r2 本身與更早的審查檔，修改時間都還停在當初寫完的時候。
  - 限制：`docs/reviews/` 沒有納入 git，所以只能用修改時間判斷，無法用 diff 證明逐位元沒變。

## 四、不影響結論的小問題

1. 專案根目錄多了一個 0 位元組的雜檔 `0.8096`，建立時間 22:57:53，沒有被 `.gitignore` 排除。看起來是 shell 指令裡沒加引號的 `0.8189 > 0.8096` 把它建出來的。**推送前請刪除。**
2. `record.md:222`（REC-027「狀態界線」）仍寫「沒有修改…任何原始證據」。這句的「本次」指的是 REC-027 當時那次文件整理，當下是真的，而且同一節第 220 行已經更正，所以不算不實宣稱。建議加一句「此為 REC-027 當時狀態」，避免誤讀。
3. 「證據溯源更正」這一段在各文件裡重複出現 2–3 次（例如 `summary.md:114/184/188`），讀起來冗長，可以整併。
4. `example` 模式的確認參考向量（`vision_db.py` 的 `crop_example_box`）是矩形裁切，沒有做遮罩和緊密裁切。它只是查詢用的參考，不會存成樣本或偵測向量，不屬於 F1 的範圍。如果日後發現確認門檻在這個模式下偏低，可以從這裡查。
