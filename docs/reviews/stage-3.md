# 第 3 步獨立審查報告（審查者：Claude Code / Opus）

**審查範圍**：完整影像辨識流程、三模型顯示卡記憶體實測、不經助理的直接場景檢驗、SPEC 9.3 評測。
**審查方式**：全程唯讀，沒有修改任何專案檔案。最後用 `find . -newermt "-15 minutes"` 確認專案內沒有新寫入的檔案，`logs/app.log` 的修改時間仍是 `00:21:04`。我沒有重跑 pytest，因為它會寫入專案資料庫、`data/` 和 `logs/`。唯讀 Python 檢查是在 `/tmp` 下執行，設了 `PYTHONDONTWRITEBYTECODE=1`，並把 `app.applog.setup_logging` 換成「一呼叫就報錯」，這樣就不可能寫入日誌。

---

## 一、分層規則、行數上限、無模型訓練（SPEC 0.2、3.2）

**我執行的指令與輸出**
```
$ grep -nE "app\.(db|api|services)|from \.\.(db|api|services)" backend/app/vision/*.py ; echo rc=$?
rc=1                       ← 沒有任何符合的行
$ grep -rnE "torch\.optim|\.backward\(|optimizer\.step|\.train\(\)" backend/app backend/scripts --include=*.py ; echo rc=$?
rc=1                       ← 沒有任何符合的行
$ wc -l ...
  288 services/inspection.py   160 services/inspection_classify.py   186 services/vision_db.py
  259 scripts/eval_single.py   196 scripts/eval_scene.py   169 scripts/eval_scene_helpers.py
   72 scripts/run_eval.py      216 tests/test_stage3_vision.py
```
`vision/*.py` 只引用 `app.applog`、`app.config`、`app.errors`、`app.vision.*`。模型在 `registry.py:33-40`（`_freeze_eval`）、`eval_single.py:47-49` 都設成 `eval()` 和 `requires_grad_(False)`，推論都包在 `torch.inference_mode()` 裡。

| 檢查 | 結果 |
|---|---|
| 1-1 vision 不引用 db/api/services | **通過** |
| 1-2 指定 8 個檔案都小於 300 行（最大 288） | **通過** |
| 1-3 沒有訓練程式碼 | **通過** |

---

## 二、演算法與服務邏輯（SPEC 5.1–5.7、6.3）

### 讀程式碼的結果
- **三種找法**：`locate.py:142` `locate_all` 用通用詞（`DEFAULT_TEXT_PROMPTS`，第 20 行），門檻 0.1。`locate.py:193` `locate_by_examples` 用範例圖查詢。`inspection.py:97-122` 的 class 模式取 3 張樣本（`.limit(3)`），確認門檻是 `prototype.threshold - 0.05`。`inspection.py:124-131` 的 example 模式裁切使用者框，確認門檻 0.75。→ 符合 5.1。
- **NMS 與包含抑制**：`locate.py:89-139`。NMS 的重疊比例 0.5，包含率 0.8 以上就丟掉低分框。找不到零件時丟出 `ERR_NO_PARTS_FOUND`（第 183、251 行），不會回傳空的成功結果。
- **大於 2000px 與縮小選項**：`locate.py:41-65`。**範例框過小**：`locate.py:68-86`，任一邊小於 16 就報錯。
- **MobileSAM**：`segment.py:38-41` 只呼叫一次 `set_image`，`segment.py:49-52` 每個框各呼叫一次 `predict`。遮罩存成 PNG，用相對路徑寫入。
- **遮罩外塗黑**：`embed.py:53-56`。黑底補成正方形：`embed.py:26-35`。用 CLS 特徵並做 L2 正規化：`embed.py:88-93`。
- **三種判定**：`classify.py:68-73`。留一法第 5 百分位門檻：`classify.py:29-38`。只有 1 張樣本時門檻用 0.75（已記在 OQ-010）。
- **候選分群（0.8 以上歸群）**：`cluster.py:11, 33`。`vision_db.py:135-186` 會更新最相近的已知類別。
- **工單比對**：`classify.py:95-119`，有不確定零件就優先判 `undetermined`（OQ-011 已說明）。
- **`log_db_write` 一律在 `db.commit()` 之後**：`inspection_classify.py:29-33` 的 `commit_and_log` 是先 `db.commit()`，再逐筆 `log_db_write`。`inspection.py:82`、`inspection.py:239`、`inspection_classify.py:110` 都走這個函式。`vision_db.py` 本身不 commit。全庫只有 3 處呼叫 `log_db_write`，都在 commit 之後（`session.py:127-129`、`import_tless.py:173-176` 也一樣）。
- **透過共用服務串接**：`services/inspection.py` 同時引用 `app.db.models` 和 `app.vision.*`，`vision_db.py` 負責 pgvector 查詢。分層方向正確。

### 親自執行的唯讀驗算（輸出原文）
```
prepare (2000, 1500) False -> (2000, 1500) 1.0
prepare (2001, 10) False -> AppError image_too_large
prepare (2400, 1200) True -> (2000, 1000) 0.8333
crop (0, 0, 16, 16) -> (16, 16)
crop (0, 0, 15, 40) -> AppError example_box_too_small
crop (190, 190, 30, 30) -> AppError example_box_too_small
nms+contain kept [(0, 0, 100, 100, 0.9)]
nms only kept 3
blackout outside [0, 0, 0] inside [200, 100, 50] nonzero px 9
LOO thr 0.446469 hand 0.446469
single-sample thr 0.75
decide 1.0 ('known', 1, 1.0)
decide 0.78 ('uncertain', 1, 0.78...)
decide 0.6 ('unseen', None, 0.6...)
wo match mismatch mismatch undetermined undetermined
cluster cos 0.8001 (5, 0.8001...)
cluster cos 0.7999 (None, 0.7998...)
confirm [(0, 1.0)]
```
以上全部符合 SPEC 5.1–5.7、6.3。我也讀了 `test_stage3_vision.py`，它的 5 個測試涵蓋分層與行數、邊界錯誤碼、包含抑制與塗黑、真實推論、資料庫往返。

| 檢查 | 結果 |
|---|---|
| 2-1 vision 演算法（三種找法、NMS 與包含抑制、2000px 與縮小、框過小、單次編碼逐框解碼、塗黑、三種判定、0.8 歸群） | **通過** |
| 2-2 `log_db_write` 都在 commit 之後；透過共用服務串接 | **通過** |
| 2-3 單元邏輯驗算 | **通過** |

**附註（不影響判定，建議之後修正）**
- a. 以 `allow_downscale=True` 縮小照片後，`detection.bbox` 存的是縮小後的座標，但 `uploaded_image.width/height` 仍是原圖尺寸（`inspection.py:168-175, 213-222`）。兩者座標系不一致，本步驟沒有用到這條路徑。
- b. `register_uploaded_image` 沒有服務層的 `log_event`（SPEC 3.3 要求每個服務函式都要有），日誌第 990 行只有 `db insert`。
- c. 遮罩檔在資料庫 commit 之前就寫到磁碟。如果交易失敗，會留下沒有對應資料列的遮罩檔。

---

## 三、三模型同時載入與直接場景檢驗的三方一致（SPEC 2.2、10.3、10.4）

**我執行的指令與輸出**
```
$ docker exec part-inspector-db psql -U part_inspector -d part_inspector -c "select image_id,file_path,width,height from uploaded_image" ...
 1 | tless/test_primesense/000002/rgb/000003.png | 720 | 540
 inspection: 1 | image_id 1 | list_id 3 | result mismatch
 detection: 1 | insp 1 | class_id 30 | known | 0.759198 | 265 | 258 | 255 | 197 | masks/m_b957ae1be1_000.png | all
 detection_embedding_vits14: 1 | vector_dims 384
$ ... expected_item where list_id=3      → (28,1)(29,1)(30,1)；expected_list.code = W-0002
$ ... part_class 28/29/30                → dataset_object_id 5/6/7（class 30 = T-LESS 物件 7）
$ ... pgvector Top-5（detection 1）      → 701|30|000007/rgb/000112.png|0.907612，其後 702、698、697、700 都是 class 30
$ ls -l data/masks/m_b957ae1be1_000.png
-rw-r--r-- 1 martin martin 1696 Dec  3 00:13 data/masks/m_b957ae1be1_000.png
```
資料庫、日誌第 990–1003 行、報告 3.2 節三方的編號和數字完全一致：image 1、inspection 1、list 3、mismatch、detection 1、class 30、相似度 0.759198、bbox、遮罩路徑、384 維、檔案 1,696 bytes、Top-1 是 sample 701 / 0.907612。

**VRAM**：報告 3.1 節的數值（585.10/628、634.52/654、721.48/742）與 `eval_results.json` 的 `vram_three_models_simultaneous` 以及日誌第 1013 行一致。vitb14 增量 `+330.80/+360.00` 我自己從日誌第 988 行算過：1552.17−1221.37=330.80，1642−1282=360；634.52+330.80≈965。一致。

**額外發現**：日誌末段（pytest，00:21:03）出現 `db insert uploaded_image pk=2`、`inspection pk=2,3`、`detection pk=2..4`，但資料庫裡已經沒有這些資料列。查 `test_stage3_vision.py:191-216`，原因是測試結束時直接刪除了。序號 `uploaded_image=2 / detection=4 / inspection=3` 證實曾經插入過，`data/uploads` 是空的，`data/masks` 只剩 demo 那一個檔案。清除是乾淨的，但有兩個問題：
- 這個整合測試直接寫入**正式的專案資料庫和 `data/` 目錄**。
- 刪除動作沒有留下日誌。

| 檢查 | 結果 |
|---|---|
| 3-1 三模型同時駐留 VRAM 實測並記錄 | **通過** |
| 3-2 直接場景檢驗三方一致（資料庫、日誌、報告、遮罩檔） | **通過** |
| 3-3 畫面截圖這一方 | **無法驗證**（本步驟不經前端，沒有截圖，報告也沒宣稱有） |

---

## 四、SPEC 9.3 評測誠實度與數據一致（SPEC 9.3、11.3、12.5）

**我執行的指令**：`python3 -I - data/tless/eval_results.json`，唯讀取出所有指標。主要輸出摘錄：
```
vits14 fewshot 1:(239,480) 3:(427) 5:(429) 10:(421) 24:(429) | top1 467/480 top5 480/480
       ncd thr 0.681725 unseen{known72,unc13,unseen35} known{correct418,wrong32,unc19,unseen11}
vitb14 fewshot 225/435/453/454/450 | top1 467 top5 480 | thr 0.620173 unseen26 known_unseen15
resnet50 fewshot 211/376/394/383/390 | top1 463 top5 479 | thr 0.68124 unseen13 known_unseen9
latency_single vits14 13.084/14.024  vitb14 37.554/38.825
trial default_0.10 93/323 fp20 F1 .426606 | default_0.05 118/323 fp72 P .621053 F1 .460039 ...
split tune 118/323 fp72 wo 24/50 (0/34/16) | report 282/1008 P .564 fp/img 1.4533 wo 75/150 (3/102/45) | all 400/1331 wo 99/200
example s1 tune .12/1.42/1.06 report .2333/1.6733/.5267 all .205/1.61/.66
        s2 tune .36/.02/1.42 report .3333/.0467/1.0 all .34/.04/1.105
lat locate 98.105/101.354 segment 116.214/150.265 embed 35.628/62.182 classify 0.383/0.675 total 250.331/310.914
```
我把 8 項指標的每個數字都和 `docs/test-report.md` 3.3 節逐一對過，**全部一致，沒有任何數字被改過**。日誌中的 `single_summary`（第 1152 行）和 `scene_summary`（第 1404 行）也與 JSON 一致。

讀程式碼的確認：
- 監督式基準線用的是同樣的前處理和原型流程（`eval_single.py:24-71`）。
- 定位參數只在 `tune` 場景上調（`eval_scene_helpers.py:108-148`），`report` 場景另外報告。
- 範例找零件分成只做第一階段和兩階段兩種比較（`eval_scene.py:35-90`）。
- 計時前先暖機 3 幀，每階段前後都有 `cuda.synchronize`（`eval_scene.py:109-158`）。
- 資料清單 `eval_manifest.json`（seed=42）與報告一致。

| 檢查 | 結果 |
|---|---|
| 4-1 少樣本 1/3/5/10/24-shot | **通過**（測 480 張已知類別，偏離 SPEC 的 600 張已記在 OQ-013） |
| 4-2 監督式 ResNet-50 基準線 | **通過** |
| 4-3 相似檢索 | **通過** |
| 4-4 未見類別發現 | **通過** |
| 4-5 找出零件 tune/report 分區 | **通過** |
| 4-6 範例找零件 1 階段 vs 2 階段 | **通過** |
| 4-7 200 場景工單比對 | **通過**（數字一致），但**報告沒有揭露基準率**，見下方說明 |
| 4-8 暖機與 GPU 同步的平均與 P95 | **通過**（小誤：報告寫「先暖機 3 幀」，但單張特徵計時實際暖機 5 張，`eval_single.py:175`） |
| 4-9 真實推論產出 | **通過**（日誌 1009–2730 行連續、時間戳合理，總耗時 308 秒） |

**誠實度的重要附註（4-7）**：我從 manifest 算出正解的分布：
```
Counter({('report','mismatch'):100, ('report','match'):50, ('tune','mismatch'):40, ('tune','match'):10})
```
200 張場景裡有 140 張的正解是 `mismatch`（70%）。所以一個「永遠回答 mismatch」的笨方法就能拿到 70%，比系統的 49.5% 還高。系統在 60 張正解為 match 的場景中只判對過 3 次 match。報告、record.md、open-questions.md 都沒有提這個基準率。數字本身沒有美化，但少了這個背景，讀者容易高估 49.5% 的意義。建議在 test-report 3.3 第 6 點和 open-questions 補上。

---

## 五、日誌證據與秘密防護（SPEC 3.3、10.4）

**我執行的指令與輸出**
```
$ sha256sum docs/evidence/stage-3-app.log
581a2fd74483d6ef38cc054bd1708ab470d75b1d5dea7e58a4e818aabb880865   ← 與 test-report.md:191 一致
$ cmp logs/app.log docs/evidence/stage-3-app.log && echo IDENTICAL
IDENTICAL                                                            ← 證據檔與實際日誌逐位元相同（2780 行）

$ diff <(sed -n '990,1003p' docs/evidence/stage-3-app.log) <(sed -n '214,227p' docs/test-report.md) && echo ...
BLOCK1 IDENTICAL (14 lines)
$ diff <(sed -n '1009p;1013,1014p;1150,1153p;1404p;2728,2730p' docs/evidence/stage-3-app.log) <(sed -n '292,302p' docs/test-report.md) && echo ...
BLOCK2 IDENTICAL (11 lines)
```
兩段片段都**逐字相同**。`stage3-direct-demo` 在整份日誌裡剛好 14 行（990–1003），報告完整貼出。

**省略標示的問題**：報告寫「略去第 1010–2727 行其餘 **1,707** 行」。實際上 1010–2727 共 1,718 行，扣掉其中貼出的 7 行（1013、1014、1150–1153、1404），省略的是 **1,711 行**，報告的數字錯了 4 行。另外 SPEC 10.4 規則 2 要求「在省略處標明省略了幾行」，報告只在指令說明寫了一個總數，沒有在片段中各個缺口標示。我確認過被省略的範圍裡 `ERROR` 和 `db insert/update/delete` 都是 0 行，所以沒有違反「不可省略的類型」這條。

**秘密檢查**：
```
ANTHROPIC_API_KEY (len 106) occurrences in log: 0
NVIDIA_API_KEY (len 70) occurrences in log: 0
GOOGLE_API_KEY (len 39) occurrences in log: 0
APP_ENCRYPTION_KEY (len 43) occurrences in log: 0
POSTGRES_PASSWORD (len 24) occurrences in log: 0
EMBEDDING_API (len 70) occurrences: 0
DATABASE_URL (len 91) occurrences: 0
pattern scan (sk-/AIza/sk-ant-/postgresql://u:p@/password=) : 0
9 api_key='[REDACTED]'   1 encryption_key_configured='[REDACTED]'
```
比對時只用了值的長度，沒有印出任何秘密內容。

**record.md / open-questions.md**：REC-009（VRAM 與 `loaded_keys` 被誤遮蔽）、REC-010（調參結果，並明確寫出後端互動流程仍用 0.1）、REC-011（拆檔）、OQ-011、OQ-013、OQ-014 都如實記下了階段 3 的發現。沒有記到的有：工單比對基準率（4-7）、pytest 直接寫入正式資料庫且刪除沒留日誌、日誌第 1004–1008 行那幾次臨時的範例門檻試跑（threshold 0.3–0.7，`request_id='-'`）與 OQ-014「依實測分數範圍暫定 0.6」之間的關聯。

| 檢查 | 結果 |
|---|---|
| 5-1 SHA-256 與報告一致 | **通過** |
| 5-2 片段 1（990–1003）逐字比對 | **通過** |
| 5-3 片段 2（評測）逐字比對 | **通過** |
| 5-4 省略標示正確（行數與標示位置） | **不通過**（1,707 應為 1,711；沒有在各缺口標示） |
| 5-5 日誌沒有金鑰、資料庫密碼、加密金鑰 | **通過** |
| 5-6 record / open-questions 誠實記錄 | **通過**（建議補上前段列出的 3 點） |
| 5-7 「17 passed in 31.89s」 | **無法驗證**（依指示沒有重跑 pytest；測試函式數量 4+3+5+5=17 相符，日誌末段 00:20:52–00:21:04 有測試執行的痕跡） |

---

## 審查總結

**不通過（1 項）**
- **5-4 日誌省略標示**：`docs/test-report.md` 3.3 節寫省略 1,707 行，實際是 1,711 行；也沒有依 SPEC 10.4 規則 2 在每個省略處標示行數。

**無法驗證（2 項）**
- **3-3 畫面截圖這一方**：本步驟不經前端，沒有截圖。
- **5-7 pytest「17 passed in 31.89s」**：依指示沒有重跑。測試數量與日誌痕跡相符。

**通過（其餘全部）**
- 1-1、1-2、1-3：分層、行數、沒有訓練程式碼。
- 2-1、2-2、2-3：演算法、commit 後才記日誌、唯讀驗算。
- 3-1、3-2：VRAM 實測、資料庫／日誌／報告／遮罩檔四方一致。
- 4-1～4-9：8 項評測指標都是真實推論產出，與報告逐數一致，沒有美化。
- 5-1、5-2、5-3、5-5、5-6：SHA-256、兩段逐字比對、沒有秘密外洩、文件記錄。

**需要補充或修正的附註（不改變上面的判定，但建議處理）**
1. **工單比對基準率沒有揭露**（最重要）：正解有 70% 是 mismatch，「永遠回答 mismatch」就能拿 70%，比系統的 49.5% 高。系統在 60 張正解為 match 的場景中只判對 3 次。
2. **pytest 整合測試直接寫入正式資料庫和 `data/`**（`test_stage3_vision.py:146-216`），清除用的刪除動作沒有留日誌，也會消耗主鍵序號。
3. **縮小照片後座標系不一致**：`detection.bbox` 是縮小後的座標，`uploaded_image` 是原圖尺寸（`inspection.py`）。
4. **`register_uploaded_image` 缺服務層日誌**（SPEC 3.3）。
5. **報告寫「暖機 3 幀」**，但單張特徵計時實際暖機 5 張。
6. **OQ-014 的範例門檻 0.6 來源**：應註明是依日誌第 1004–1008 行那幾次臨時試跑定的。
