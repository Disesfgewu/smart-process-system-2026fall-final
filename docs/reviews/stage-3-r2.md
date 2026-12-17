# 第 3 步複審（r2）獨立審查報告

審查者是 Claude Code / Opus。整個過程只讀不寫：沒有修改專案檔案，也沒有重跑 pytest（它會寫入專案資料庫、`data/` 和 `logs/`）。專案目錄 `/mnt/c/Users/martin/smart-process-system-2026fall-final`。

---

## 一、原不通過項 `5-4`：日誌省略標示與行數（SPEC 10.4 規則 2）

### 1-1　5 段 `sed` 片段逐字比對

**指令與輸出：**
```
$ L=docs/evidence/stage-3-app.log; R=docs/test-report.md
$ diff <(sed -n '1009p' $L)      <(sed -n '297p' $R)     && echo SEG1 IDENTICAL
SEG1 IDENTICAL
$ diff <(sed -n '1013,1014p' $L) <(sed -n '301,302p' $R) && echo SEG2 IDENTICAL
SEG2 IDENTICAL
$ diff <(sed -n '1150,1153p' $L) <(sed -n '306,309p' $R) && echo SEG3 IDENTICAL
SEG3 IDENTICAL
$ diff <(sed -n '1404p' $L)      <(sed -n '313p' $R)     && echo SEG4 IDENTICAL
SEG4 IDENTICAL
$ diff <(sed -n '2728,2730p' $L) <(sed -n '317,319p' $R) && echo SEG5 IDENTICAL
SEG5 IDENTICAL
```
5 段都和日誌原文逐字相同。報告的 `docs/test-report.md:289-293` 列出這 5 條指令，片段貼在 `:296-320`。
→ **通過**

### 1-2　四個省略處的行數、總數，以及被省略的行是否含不能省的內容

**指令與輸出：**
```
$ for r in 1010,1012 1015,1149 1154,1403 1405,2727; do ... wc -l / grep -c ERROR / grep -cE 'db (insert|update|delete)'; done
1010,1012 lines=3 ERROR=0 db=0
1015,1149 lines=135 ERROR=0 db=0
1154,1403 lines=250 ERROR=0 db=0
1405,2727 lines=1323 ERROR=0 db=0
sum=1711; span 1010-2727=1718 minus pasted 7 => 1711
$ sed -n '1009,2730p' $L | grep -cE 'ERROR|db (insert|update|delete)'
0
$ (被省略的行的 request_id 分布)
   1711 stage3-eval
```
- 四處各自標了行數，分別在 `test-report.md:299`、`:304`、`:311`、`:315`：3、135、250、1,323。每一個都和實際行數相同。
- 加總 `3+135+250+1,323 = 1,711`，和 `test-report.md:287` 寫的總數一致。我另外用「1010–2727 共 1,718 行，扣掉其中貼出的 7 行」算一次，也是 1,711。上次錯寫的 1,707 已經改正。
- 被省略的行裡，`ERROR` 和 `db insert/update/delete` 都是 0 行。
- 每處省略標示後面的說明也和內容相符，我數了被省略行的事件類型：
  - 1010–1012：3 行 `vision.registry.load`，即三模型逐一載入。
  - 1015–1149：134 行 `extract_embeddings`，加 1 行 `registry.load`。
  - 1154–1403：250 行 `vision.locate.all`，即 50 幀 × 5 組設定。
  - 1405–2727：203 行 `locate.all`、200 行 `locate.examples`、360 行 `segment.boxes`、560 行 `extract_embeddings`。

→ **通過**。原 `5-4` 的兩個問題（總數錯誤、沒在每個省略處標行數）都已修正。

---

## 二、程式碼重構與上次附註的修正

### 2-1　行數上限（< 300）
```
$ wc -l app/services/inspection.py app/services/inspection_classify.py app/services/vision_db.py
  244 app/services/inspection.py
  160 app/services/inspection_classify.py
  238 app/services/vision_db.py
```
→ **通過**（最大 244 行）

### 2-2　`register_uploaded_image` 已有服務層日誌（原附註 b）
- `backend/app/services/inspection.py:74`：先呼叫 `commit_and_log(...)`。
- `:75-80`：再寫 `log_event("service.inspection.register_image", {file_path}, {image_id,width,height}, 0)`。
- 實際執行有留下紀錄，見 r2 日誌第 2781 行之後：
  ```
  2026-12-03 00:29:38.524 | INFO | - | [db insert uploaded_image]: input={pk=3}, ...
  2026-12-03 00:29:38.525 | INFO | - | [service.inspection.register_image]: input={file_path='uploads/test_stage3_scene2.png'}, output={image_id=3, width=720, height=540}, elapsed=0ms
  ```

→ **通過**

附註：如果圖片已經登記過，`:57-58` 會直接回傳，這條路徑沒有 `log_event`。這只是小缺漏，不影響判定。

### 2-3　`allow_downscale=True` 時，偵測框換算回原圖座標（原附註 a）
- `inspection.py:159-160`：`scale_x = src_img.width / proc_img.width`，`scale_y` 同理。
- `:164-167`：`bx/by/bw/bh = round(box.* × scale)`，寫入 `Detection`（`:174-177`）和回傳內容（`:189`）。
- `locate.py:151,190,209,258`：`locate_all` 和 `locate_by_examples` 回傳的框是縮小後圖片的座標，所以上面的換算方向正確。
- 反方向也對：`vision_db.py:233-234` 把使用者給的原圖範例框乘上 `scale`，換成縮小後的座標再裁切。
- 用上次驗算的例子：原圖 2400×1200 縮成 2000×1000，`scale_x = 1.2`，所以縮小後的框 (100,50,200,100) 存成 (120,60,240,120)。這樣就和 `uploaded_image` 記錄的原圖尺寸一致。

→ **通過**

附註（不影響判定）：
- 遮罩 PNG 仍是在縮小後的圖上產生（`inspection.py:137-139` → `segment.py:57`），尺寸和原圖不一樣。之後如果前端要把遮罩疊在原圖上，需要放大。
- 測試只驗證了 `prepare_image` 的縮小（`tests/test_stage3_vision.py:75`），沒有整合測試覆蓋服務層的座標換算。

### 2-4　沒有訓練程式碼、分層方向正確、`log_db_write` 在 commit 之後
```
$ grep -nE "app\.(db|api|services)|from \.\.(db|api|services)" app/vision/*.py; echo rc=$?
rc=1
$ grep -rnE "torch\.optim|\.backward\(|optimizer\.step|\.train\(\)|loss\.|zero_grad" app scripts --include=*.py; echo rc=$?
rc=1
$ grep -rn "\.commit()" app/services
app/services/inspection_classify.py:31:    db.commit()
```
- 程式裡呼叫 `log_db_write` 的地方共 3 處，都在 `db.commit()` 之後：
  - `inspection_classify.py:31→33`（`commit_and_log`）
  - `db/session.py:127→129`
  - `scripts/import_tless.py:173→176`
- services 層只有 `commit_and_log` 這一個 commit 點。`inspection.py:74` 和 `:195` 都經過它。

→ **通過**

---

## 三、文件的誠實揭露、SHA-256 和秘密檢查

### 3-1　test-report 3.3 第 6 點：多數類基準率
我從 manifest 重新算正解分布（未見零件集合 `{2,8,18,22,28,30}`）：
```
Counter({('report','mismatch'):100, ('report','match'):50, ('tune','mismatch'):40, ('tune','match'):10})
```
`eval_results.json`：
```
tune   work_order_correct 24  pred {'match':0,'mismatch':34,'undetermined':16}
report work_order_correct 75  pred {'match':3,'mismatch':102,'undetermined':45}
all    work_order_correct 99  pred {'match':3,'mismatch':136,'undetermined':61}
```
- `test-report.md:271` 寫的 140/200 = 70.00%、tune 40/50、report 100/150、match 共 60 張，都和我重算的結果一致。
- 49.50%（99/200）也一致。

→ **通過**

附註：「`3/60 match`」這個數字，從彙總資料只能確認系統總共只預測了 3 次 match，所以判對的上限是 3。`eval_results.json` 沒有逐幀結果，這 3 次是否都落在正解為 match 的場景，我**無法獨立驗證**，報告的說法和現有資料不矛盾。

### 3-2　第 7 點：暖機張數的差異
- `test-report.md:276-279` 寫「單張特徵先暖機 5 張；場景先暖機 3 幀」。
- 程式：`backend/scripts/eval_single.py:175` 是 `for img in images[:5]`，`backend/scripts/eval_scene.py:110` 是 `for item in scene_tests[:3]`。兩者一致。

→ **通過**

### 3-3　`OQ-014`／`OQ-015` 有沒有補記
- `docs/open-questions.md:67-69`（OQ-014）：已註明門檻 0.6 是依日誌第 1004–1008 行的 0.3～0.7 試跑定的。
- `:71-74`（OQ-015）：已寫入 70.00% 基準率、`3/60 match`、OWL-ViT 召回 28–37%；也寫了整合測試會連線正式資料庫和 `data/`、刪除不留日誌、會消耗主鍵序號。

我查了 OQ-014 引用的日誌：
```
$ sed -n '1004,1008p' docs/evidence/stage-3-app.log
... [vision.locate.examples]: input={..., threshold=0.3}, output={kept_count=4} ...
... threshold=0.5 ... kept_count=4 ... threshold=0.6 ... kept_count=4 ... threshold=0.7 ... kept_count=4
```

→ **通過**（上次要求補記的 3 點都已補上）

附註：OQ-014 寫「分數集中於 `0.75–1.00`（見日誌 1004–1008 行）」，但這幾行日誌只記錄了 `kept_count`，沒有分數。日誌只能證明 4 個框的分數都 ≥ 0.7，「0.75–1.00」這個範圍**無法從所引用的證據驗證**。建議改寫成「≥ 0.7」。

### 3-4　證據檔 SHA-256
```
$ sha256sum docs/evidence/stage-3-app.log docs/evidence/stage-3-r2-app.log
581a2fd74483d6ef38cc054bd1708ab470d75b1d5dea7e58a4e818aabb880865  docs/evidence/stage-3-app.log
076fd518d337a1ebada33852f358e32d3d967aef8ec03c60b89e8591f7de30d8  docs/evidence/stage-3-r2-app.log
$ wc -l → 2780 / 2831
$ cmp <(head -n 2780 docs/evidence/stage-3-r2-app.log) docs/evidence/stage-3-app.log && echo "R2 first 2780 lines IDENTICAL"
R2 first 2780 lines IDENTICAL
```
- 兩個雜湊和 `test-report.md:190`、`:191` 逐字相同。
- 報告說「r2 日誌第 1–2780 行與原檔相同」，這點也屬實。

→ **通過**

附註：`test-report.md:7-14` 頂部的「日誌證據檔案清單」表格沒有列出這兩個階段 3 檔案，只在 3 節開頭列出。這是格式上的小問題。

### 3-5　`stage-3-r2-app.log` 沒有秘密外洩
以下比對只用 `.env` 中各個值的長度識別，不印出任何秘密內容：
```
ANTHROPIC_API_KEY (len 106) occurrences: 0
NVIDIA_API_KEY (len 70) occurrences: 0
GOOGLE_API_KEY (len 39) occurrences: 0
EMBEDDING_API (len 70) occurrences: 0
APP_ENCRYPTION_KEY (len 44) occurrences: 0
POSTGRES_PASSWORD (len 24) occurrences: 0
DATABASE_URL (len 91) occurrences: 0
EMBEDDING_URL (len 35) occurrences: 12     ← 公開端點 https://integrate.api.nvidia.com/v1
OLLAMA_BASE_URL (len 22) occurrences: 12   ← 本機 http://127.0.0.1:11434
sk- 0 / AIza 0 / nvapi- 0 / 含帳密的 postgres URL 0 / 未遮蔽的 password= 0
REDACTED count 23
```
日誌出現的兩個網址是公開端點和本機位址，都不含憑證，屬於設定揭露，不是秘密外洩。

→ **通過**

---

## 審查總結

**通過（11 項）**
- **5-4（原不通過，已修正）**：5 段 `sed` 片段逐字相同；四處省略各自標了行數（3、135、250、1,323），總數 1,711 正確；被省略的行裡沒有 `ERROR` 或 `db` 寫入。
- **2-1**：三個 services 檔案分別是 244、160、238 行，都小於 300。
- **2-2**：`register_uploaded_image` 已有 `log_event`，r2 日誌有實際紀錄。
- **2-3**：`allow_downscale=True` 時，偵測框按比例換算回原圖座標（`inspection.py:159-167`）。
- **2-4**：沒有訓練程式碼；`vision/` 不引用 db/api/services；`log_db_write` 都在 `db.commit()` 之後。
- **3-1**：70.00%（140/200 mismatch）基準率已揭露，數字和我重算的一致。
- **3-2**：暖機張數已更正為「單張 5 張、場景 3 幀」，和程式一致。
- **3-3**：OQ-014、OQ-015 已補記上次要求的內容。
- **3-4**：兩個證據檔的 SHA-256 和報告完全一致；r2 日誌前 2780 行和原檔逐位元相同。
- **3-5**：r2 日誌沒有金鑰、資料庫密碼或加密金鑰外洩。

**不通過（0 項）**：無。

**無法驗證（2 項，都是子項目，不影響上面的判定）**
- **`3/60 match` 的精確值**：彙總資料只能證明上限是 3（系統總共只預測 3 次 match），沒有逐幀結果可以確認這 3 次都判對。
- **OQ-014「分數集中於 0.75–1.00」**：引用的日誌第 1004–1008 行沒有分數，只能證明分數 ≥ 0.7。

**建議處理的附註（不改變判定）**
1. 把 OQ-014 的「0.75–1.00」改成日誌能支持的「≥ 0.7」，或補上實際分數的證據。
2. 照片縮小後，遮罩 PNG 仍是縮小後的尺寸，和存回原圖座標的偵測框不一致；而且沒有整合測試覆蓋這條路徑。
3. `register_uploaded_image` 在圖片已登記過時直接回傳，這條路徑沒有服務日誌。
4. `test-report.md` 頂部的「日誌證據檔案清單」表格沒有列出階段 3 的兩個證據檔。
5. r2 的 pytest 再次寫入正式資料庫（r2 日誌中 `uploaded_image pk=3`、`inspection pk=4,5`），OQ-015 已揭露。測試結果「17 passed in 31.71s」因為依規則沒有重跑，仍然無法驗證。
