# 階段 2 獨立審查報告（T-LESS 下載、核對、DINOv2 特徵、門檻、匯入）

**結論：不通過。** 原因只有一項：匯入程式失敗時不會在日誌寫下錯誤，所以 `REC-007` 記載的 `KeyError` 在日誌裡找不到，另一次中斷的執行也沒有說明（見 5-c）。其他項目都通過，只有「下載腳本重跑」一項我沒有實際重跑。

我沒有修改任何專案檔案。暫存比對檔放在 `/tmp/claude_review_*`，用完已刪除。依 plan 模式的要求寫了一份計畫檔摘要。以下是我親自執行的指令和輸出。

---

## 1. 下載腳本與實體檔案核對（SPEC 9.1）

### 1-a 下載腳本可重跑：**通過**（依讀程式判斷，沒有實際重跑）
- **資料下載**（`backend/scripts/download_data.sh`）：
  - 第 19–22 行：已有 `.done` 檔就跳過。
  - 第 25–30 行：下載前先確認 HTTP 狀態碼，不是 200 就停止。
  - 第 33 行：`curl -C -` 接續下載。
  - 第 35–36 行：解壓縮完成後才 `touch .done`。
  - 與 SPEC 範本相同，另外多了狀態碼檢查。
- **模型下載**（`download_models.sh`）：
  - 第 20–37 行：MobileSAM 大於 30 MB 就跳過；先 HEAD 確認狀態碼，再下載到 `.tmp`，確認大小後才 `mv`。
  - 第 40–57 行：OWL-ViT 由 transformers 預載；DINOv2 vits14 與 vitb14 實際跑一次推論，確認輸出是 `(1,384)` 和 `(1,768)`。
- 我執行 `bash -n` 檢查兩支腳本語法 → `syntax OK`。

**我沒有實際重跑這兩支腳本**，因為會連網並寫檔，所以「重跑後真的會跳過」這點我沒有親自確認。

### 1-b 實體檔案存在：**通過**
執行 `stat -c '%s %n' data/tless/*.zip`：
```
49597 data/tless/tless_base.zip
825276992 data/tless/tless_test_primesense_bop19.zip
2486152818 data/tless/tless_train_primesense.zip
```
- 三個 `.done` 檔都在。
- 解壓目錄：`data/tless/tless/`（4 個設定檔）、`train_primesense/`（30 個資料夾）、`test_primesense/`（20 個資料夾）。
- 模型檔：
  - `data/models/mobile_sam.pt`：40,728,226 bytes
  - `~/.cache/torch/hub/checkpoints/dinov2_vits14_pretrain.pth`：88,283,115 bytes
  - `dinov2_vitb14_pretrain.pth`：346,378,731 bytes
  - `~/.cache/huggingface/hub/models--google--owlvit-base-patch32`：587M，含 `model.safetensors`
- `data/` 已被 `.gitignore` 第 7 行忽略（用 `git check-ignore` 確認），符合 SPEC 3.2 規則 5。

### 1-c `record.md` / `open-questions.md` 的核對紀錄如實：**通過**

我自己用 Python 讀 JSON 驗證：
- **視角規則**：
  - 物件 1–18、21–30 各有 1296 張，`mode` 0 與 1 各 648 張；物件 19、20 只有 `mode=0` 的 648 張。
  - `mode=0` 的仰角分布為 `{5:72, 15:72, …, 85:72}`。
  - 這和 REC-006 第 42 行、OQ-009 第 43 行寫的一致。
- **場景標註**：20 個場景都是 50 幀，`scene_gt_info` 的鍵和 `scene_gt` 完全相同，每個場景只有 1 種零件組成。
- **幀號起點**：場景 1、2、3 的第一個幀號分別是 1、3、5，與 OQ-010 第 50 行一致。
- **zip 大小**：REC-006 第 40 行寫的大小與 `stat` 結果相符。
- **目錄層級**：OQ-009 第 41–42 行有記錄。
- **流水號原因**：OQ-010 第 50 行說明了 `class_id` 為 25～48、`list_id` 為 2～21 的原因。

小提醒：OQ-009 把 `mode=1` 寫成「下半球」。我查到 `mode=1` 的 `elev` 同樣是 5–85，比較可能是「零件翻面後拍攝」，不是相機在下方。用 `mode=0` 抽樣不受影響。

---

## 2. 分層規則、檔案行數、純推論（SPEC 3.2、0.1）

### 2-a vision 層沒有引用 db 或 api：**通過**
用 `grep` 列出 `app/vision/*.py` 的所有 import，只有 `app.applog`、`app.errors`、`app.vision.*`。搜尋 `app.(db|api)` → `(none)`。測試 `test_vision_layer_does_not_import_db_or_api`（`test_stage2_unit.py:22`）也用 AST 驗證同一件事。

### 2-b 沒有訓練程式：**通過**
在 `app scripts eval tests` 搜尋 `optim.|optimizer|.backward(|zero_grad|.train()|loss.|lr_scheduler|requires_grad_(True` → `(none)`。另外 `registry.py:43-45` 有 `model.eval()` 加 `requires_grad_(False)`，`embed.py:63` 有 `torch.inference_mode()`。

### 2-c 每檔少於 300 行：**通過**
執行 `wc -l`：

| 檔案 | 行數 |
| --- | --- |
| `classify.py` | 100 |
| `embed.py` | 84 |
| `registry.py` | 76 |
| `__init__.py` | 1 |
| `tless_helpers.py` | 171 |
| `import_tless.py` | 199 |
| `test_stage2_data.py` | 99 |
| `test_stage2_unit.py` | 117 |

---

## 3. 演算法正確性（SPEC 5.3、5.4、5.7）

### 3-a `embed.py`：**通過**
- 第 26–35 行：用黑底補成置中正方形。
- 第 17–23 行：BICUBIC 縮放到 224×224，再用 ImageNet 的平均值與標準差正規化。
- 第 66 行：`model(batch)`，torch.hub 的 DINOv2 `forward` 回傳的就是 CLS 特徵。
- 第 71 行：L2 正規化。

SPEC 5.3 第 1 步（依方框裁切加遮罩塗黑）屬於偵測流程，不在本階段範圍。

### 3-b `classify.py`：**通過**（附 2 點說明）
- **門檻**（第 18–38 行）：留一法，每張樣本對其餘樣本平均後再正規化的向量算相似度，取 `np.percentile(...,5)`。只有一張樣本時用 0.75，已記入 OQ-009 第 4 點。
- **判定**（第 69–73 行）：`s ≥ t` 為 known；`t-d ≤ s < t` 為 uncertain；`s < t-d` 為 unseen 且 class_id 為空。寬限值 d 預設 0.05。
- **工單比對**（第 76–100 行）：
  - 沒有工單 → undetermined
  - 有 uncertain → undetermined
  - 有 unseen → mismatch
  - 逐類數量比對，不同就 mismatch，否則 match。
- 說明 ①：同時有 uncertain 和 unseen 時回傳 undetermined。SPEC 對兩者的優先順序沒有明寫，這個做法符合「不可在不確定時回報相符」，可以接受，但建議記入 open-questions。
- 說明 ②：第 68 行把相似度夾在 [0,1]。實務上不影響判定。

**我自己驗算資料庫裡的門檻**：從資料庫取出 class 25 和 class 40 的 24 筆特徵，用 numpy 重算留一法第 5 百分位數：
```
DB:   25|0.7753166139125824    40|0.6276496678590775
重算: 25 → 0.775317            40 → 0.62765
```
兩者一致。

### 3-c 全套測試：**通過**
在 `backend/` 執行 `.venv/bin/pytest -v -p no:cacheprovider`：
```
tests/test_stage1_env.py::test_database_tables_and_indexes PASSED
tests/test_stage1_env.py::test_seed_initial_data_idempotent PASSED
tests/test_stage1_env.py::test_applog_format_secret_redaction_and_traceback PASSED
tests/test_stage1_env.py::test_health_endpoint_and_request_id_logging PASSED
tests/test_stage2_data.py::test_imported_classes_samples_and_prototypes PASSED
tests/test_stage2_data.py::test_expected_lists_and_eval_manifest_splits PASSED
tests/test_stage2_unit.py::test_vision_layer_does_not_import_db_or_api PASSED
tests/test_stage2_unit.py::test_pad_to_square_preserves_content_with_black_background PASSED
tests/test_stage2_unit.py::test_compute_class_prototype_loo_fifth_percentile PASSED
tests/test_stage2_unit.py::test_decide_class_three_decisions_and_empty_error PASSED
tests/test_stage2_unit.py::test_compare_with_expected_rules PASSED
======================== 11 passed, 1 warning in 19.39s ========================
```

---

## 4. 資料庫匯入與評測清單（SPEC 9.2）

### 4-a 資料庫筆數：**通過**
用 `docker exec part-inspector-db psql -U part_inspector -d part_inspector` 執行唯讀查詢：
```
 status | count | min | max | count(distinct obj)
 active |    24 |  25 |  48 |    24
 si=576 | se=576 | cp=24 | el=20 | ei=82 | se_vitb14=0
 每類樣本數 min=24 max=24（24 類）
 dataset_object_id: 1,3,4,5,6,7,9,10,11,12,13,14,15,16,17,19,20,21,23,24,25,26,27,29
 items_with_unseen = 0
 bad_norm(sample) = 0 ; bad_proto_norm = 0
 threshold 0.5989–0.7753，平均 0.6817；sample_count 24/24
 source=dataset 576 筆、file_path 576 個不重複
 list_id 2–21，code W-0001～W-0020，source_scene 20 個
```

我另外用原始的 `scene_gt.json` 自行計算每個場景排除 6 種未見零件後的工單品項：2,3,3,2,5,4,7,5,3,5,3,3,4,4,4,8,4,4,6,3，合計 82，和資料庫逐場景的 `n` 完全相同。

### 4-b `eval_manifest.json`：**通過**
- 未見類別：`all_unseen [2, 8, 18, 22, 28, 30]`。固定的 4 種以外，相似度最低的前三名是 `(0.692191, 28), (0.728704, 30), (0.810794, 24)`，所以 28、30 的選法正確。
- 單一零件測試圖：
  - 共 600 張，30 類各 20 張，其中 120 張屬於未見類別。
  - 600 個路徑都不重複，**與資料庫 `sample_image.file_path` 重疊 0 張**，檔案缺失 0 張。
- 場景測試圖：
  - 共 200 張，每個場景 10 張。
  - tune 場景 `[1,4,8,9,17]`（50 張），report 場景 15 個（150 張）。
  - `sorted(random.Random(42).sample(range(1,21),5))` 重算結果是 `[1,4,8,9,17]`，一致。缺檔 0 張。
- `obj→class_id` 對應抽查：obj 25 對應 45、obj 29 對應 48，正確。

### 4-c 匯入可重跑而不重複寫入：**通過**（讀程式加讀日誌）
- `import_tless.py:71-83`：已有 24 類、20 張工單且清單檔存在時，直接跳過。
- 第 85–88 行：資料庫狀態不完整時拒絕寫入。
- 第 169 行：所有寫入在同一筆交易內一次提交。
- 日誌第 936–937 行：第二次執行回傳 `skipped_already_imported=True`。

小問題：清單檔是在 commit 之後才寫入（第 174 行）。如果剛好在兩者之間中斷，重跑會走到第 85 行直接報錯，而不是補寫清單檔。建議改善，但不影響本次判定。

---

## 5. 日誌證據與誠實度（SPEC 10.4、3.3）

### 5-a SHA-256：**通過**
```
$ sha256sum docs/evidence/stage-2-app.log
33b3541a3ce90c54ecffa894999700a148ffcbf954939b93a92c52fe886c2a1f  docs/evidence/stage-2-app.log
```
與 `docs/test-report.md:13` 記載的值相同。

### 5-b 用報告的 `sed` 指令逐字比對：**通過**
用 `sed -n '152,154p;184p;209,210p;234p;931p;934,937p' docs/evidence/stage-2-app.log` 取出片段，和 `test-report.md` 第 151–164 行的 text 區塊比對：
```
12 /tmp/claude_review_sed.txt
12 /tmp/claude_review_report.txt
IDENTICAL (byte-for-byte)
4baeb6dc…f703d3d1  /tmp/claude_review_sed.txt
4baeb6dc…f703d3d1  /tmp/claude_review_report.txt
```
另外統計第 152–935 行的資料庫寫入紀錄：part_class 24、sample_image 576、class_prototype 24、expected_list 20、expected_item 82，與資料庫一致。

### 5-c 失敗的執行要有錯誤紀錄與說明：**不通過**
`grep -n 'job.import_tless'` 顯示日誌裡有 **4 次** `start`：

| 日誌行 | 時間 | 結果 |
| --- | --- | --- |
| 85 | 23:49:33 | 跑到 `unseen_selected`（第 117 行）後就沒有下文。**沒有 ERROR、沒有 traceback、沒有 done** |
| 142 | 23:50:16 | 取了 9 批特徵後中斷（第 151 行）。**沒有任何結束或錯誤紀錄** |
| 152–935 | — | 正式匯入成功 |
| 936–937 | — | 冪等重跑 |

- 第 85 行那次就是 REC-007 說的 `KeyError: '0'`，但日誌裡完全沒有這個錯誤。原因是 `import_tless.py` 沒有 `try/except` 呼叫 `app.applog.log_error`。我 `grep 'log_error\|except'` 這兩支檔案，結果是無。這違反 SPEC 3.3 規則 8「錯誤一律附 traceback」，也違反「背景工作要記開始、進度、結束」。照 10.4 的原則，「只看日誌就能找到問題在哪一步」目前做不到。
- 第 142 行那次在 `record.md` 和 `open-questions.md` 都沒有記錄。REC-007 寫「重新執行兩次成功」，但沒提這次中斷。

**建議修正：**
1. 在 `run_import` 外層加上 `except Exception as e: log_error("job.import_tless", {...}, e); raise`。
2. 在 `record.md` 補記 23:50:16 那次中斷的原因。
3. 修正後補一次會失敗的情境（例如資料庫狀態不完整）的日誌片段作為證據。

### 5-d 金鑰外洩：**通過**
用 `grep -Ei 'sk-ant|sk-…|nvapi-|AIza…|password=|api_key=.{8}|Bearer '` 搜尋 `stage-2-app.log` 和 `test-report.md`。唯一命中的是 `test.redaction` 的 `api_key='[REDACTED]'`，屬於遮蔽測試的預期輸出。啟動紀錄裡只有 `*_configured=True`，沒有金鑰內容。

---

## 審查總結

| 結果 | 項目 |
| --- | --- |
| **通過** | 1-a 下載腳本可重跑（依讀程式與語法檢查）<br>1-b 3 個 zip、解壓目錄、MobileSAM、DINOv2 s/b、OWL-ViT 都存在<br>1-c record.md 與 open-questions.md 的核對紀錄如實（含 OQ-010）<br>2-a vision 層沒有引用 db 或 api<br>2-b 沒有訓練程式<br>2-c 每檔少於 300 行<br>3-a embed 前處理<br>3-b 門檻、三種判定、工單比對（門檻已用資料庫資料獨立驗算）<br>3-c pytest 11 passed<br>4-a 資料庫筆數 24/576/576/24/20/82，工單沒有未見類別<br>4-b 評測清單（6 種未見類別、600 張與樣本 0 重疊、200 張場景圖、5/15 場景分組）<br>4-c 匯入可重跑而不重複寫入<br>5-a SHA-256 相符<br>5-b sed 片段逐字相符<br>5-d 沒有金鑰外洩 |
| **不通過** | 5-c 匯入失敗時沒有寫 ERROR 與 traceback（`import_tless.py` 沒有呼叫 `log_error`）；日誌第 85–141 行的 KeyError 執行和第 142–151 行的中斷執行沒有錯誤紀錄，後者也沒有寫進 record.md |
| **無法驗證** | 1-a 的「實際重跑時會跳過」：沒有在審查中重跑，因為會連網並寫檔。腳本的跳過邏輯讀程式看起來正確 |

**附註（不影響判定，建議記入 open-questions）：**
- 工單比對同時有 uncertain 和 unseen 時的優先順序。
- OQ-009 把 `mode=1` 寫成「下半球」的用詞。
- 清單檔在 commit 之後才寫入，中途中斷會讓重跑失敗。
- 工單和場景圖的預期數量用的是全部標註，沒有依可見比例過濾，之後的評測要留意被遮住的零件。

依 SPEC 0.3，5-c 修正並複審之前，不應進入第 3 步。
