# 第 9 步「模型設定」獨立審查報告

整體結論：**程式核心功能大致正確，但有 3 項較重要的不通過，加上 4 項小問題**。最嚴重的是 REC-020 的「誠實揭露」與實情不符：被刪掉的 eval_run 1–4 其實是跑完的評測，報告只留下全部通過的 run 5、6。

審查期間沒有修改任何專案檔案或資料庫資料。測試日誌與編譯產物都導到 `/tmp/rev9_*`。執行前後重新對帳，雜湊與資料庫計數**完全相同**。

---

## 0. 基準與前後對帳（第 6 項的一部分）

我寫了唯讀快照腳本 `/tmp/rev9_snap.sh`，用 `PGOPTIONS='-c default_transaction_read_only=on'` 連到資料庫，執行測試前與執行後各跑一次。

```
b67c55388b2f8cd5add458a7baae577f94ad3787acd3d01fc0857c1b5b4eef93  logs/app.log
b67c55388b2f8cd5add458a7baae577f94ad3787acd3d01fc0857c1b5b4eef93  docs/evidence/stage-9-app.log
uploads: 0
provider_credential 3
provider_credential_md5 8d916029dc82c9420ca94ff19cc4d7a2   (密文+saved_at 的雜湊，不含明文)
model 77
model_active 6:chat,1:image_feature,384:text_embedding
eval_task 5 / eval_run 2 / eval_result 10
sample_embedding_vitb14 576 / class_prototype_vitb14 24
candidate 0 / conversation 0 / message 0 / part_class_active 24 / sample_image 576
inspection 1 / tool_call 610 / approval 105
```

- 測試後執行 `diff /tmp/rev9_before.txt /tmp/rev9_after.txt` 的結果是 **IDENTICAL**。金鑰密文與 `saved_at` 也被還原成原狀。
- `git status` 和專案內的檔案修改時間都沒有變化。

---

## 1. 金鑰加密與安全（SPEC 7.9、4.8）

| 檢查 | 結果 | 依據 |
|---|---|---|
| 主密鑰缺失時儲存直接失敗，不改用明文 | **通過** | `credentials.py:48-66` 在主密鑰為空或無效時直接丟出 `missing_encryption_key`。`:124` 先取得加密器才碰資料庫。我自己把主密鑰設為空，並傳入一個「一被存取就報錯」的假資料庫物件來執行：輸出 `AppError missing_encryption_key 500`，資料庫完全沒被碰到。 |
| 資料庫中的金鑰是加密的 | **通過** | 三筆金鑰都是 Fernet 格式（`fernet_prefix_ok=True`），`plaintext_in_db=False`。 |
| `GET /api/providers` 與其他回應不含金鑰 | **通過** | `credentials.py:93-101` 只回傳 provider、display_name、has_key、saved_at、has_active_model。PUT 的回應也只有 has_key 和 saved_at。 |
| 日誌與 `tool_call.arguments` 不含金鑰 | **通過** | 請求中介層只記錄查詢參數，不記錄請求內容（`main.py:112-131`）。`applog.py:21-67` 會遮蔽敏感欄位、常見金鑰格式與 `.env` 中的機密值。下方的實際比對結果全部為 0。 |
| T21：移除使用中模型所屬服務的金鑰會被拒 | **通過** | `credentials.py:158-169` 回傳 409。日誌 `stage-9-app.log:13432-13433`、`:14778-14779` 都是 409，我重跑的 pytest 也通過。 |

**機密值比對**（腳本 `/tmp/rev9_secretscan.py`、`/tmp/rev9_enc2.py`、`/tmp/rev9_dbscan.py`）：比對對象包含 `.env` 的 3 把 API 金鑰、`EMBEDDING_API`、加密主密鑰、資料庫密碼，每個值另外比對前 16 碼與後 12 碼；還有資料庫中的 3 筆密文，以及**資料庫中實際存放的金鑰解密後的值**。`HF_TOKEN` 是空值，沒有納入。只輸出命中次數：

```
logs/app.log total_hits=0 | docs/evidence/stage-9-app.log 0 | docs/ (89 檔) 0
backend/ (181 檔，不含 .venv) 0 | frontend/src (50 檔) 0 | /tmp/rev9_logs/app.log 0
資料庫：tool_call.arguments 0、tool_call 全欄位 0、eval_result.trace 0、approval 0、message 0
```

附帶發現：資料庫中 NVIDIA 金鑰解密後**和 `.env` 的 `NVIDIA_API_KEY`、`EMBEDDING_API` 都不同**。這把金鑰目前是否有效**無法驗證**，因為我沒有用它對外發出請求。

---

## 2. 三家服務的模型清單與切換（SPEC 7.7、7.8、11.2）

| 檢查 | 結果 | 依據 |
|---|---|---|
| 金鑰無效時回傳白話錯誤，且不覆寫既有清單 | **通過** | `provider_fetch.py:56-62/96-102/136-142` 在資料庫有任何改動前就丟出 `invalid_provider_key`（訊息：「金鑰驗證失敗，無法讀取服務的模型清單」）。我重跑測試的日誌中，`/tmp/rev9_logs/app.log:14-15` 的 400 請求之間沒有任何資料庫寫入。 |
| **用無效金鑰「更換金鑰」時，會覆蓋原本可用的金鑰** | **不通過**（實作缺陷） | `credentials.py:132-135` 儲存時不驗證就直接覆寫。`useProviderKeyActions.ts:39-52` 只在「先前沒有金鑰」時才會刪掉無效金鑰。所以已有可用金鑰的服務只要輸入一次錯誤的金鑰，原本的金鑰就被換成無效的；畫面仍顯示「金鑰已儲存」，之後用這家服務對話會失敗。這不違反 7.8 字面上的「不更新清單」，但違背它的用意。 |
| 只把能對話的模型標成 `chat` | **通過**（附註） | Google 依 `supportedGenerationMethods` 判斷，NVIDIA 用名稱關鍵字排除（`provider_fetch.py:13-37,104-156`）。屬於啟發式判斷，OQ-022 已揭露。本機模型只要名稱不含 embed 一律算 chat（`:177`）。 |
| 無法判斷工具呼叫時 `supports_tools` 為空，畫面標「未確認」 | **通過** | 資料庫中 google/nvidia 的 chat 模型 `supports_tools` 皆為空。畫面判斷見 `ChatModelsPanel.tsx:193-195`，截圖 gemini-eval 也有「未確認」。附註：Anthropic 是用 `capabilities.server_tools.supported` 來推斷工具呼叫能力（`:69-74`），但 server tools（伺服器端工具）和一般的工具呼叫不是同一件事。OQ-022 有寫，但語意上可能有落差。 |
| 同一種類同時只有一個使用中模型 | **通過** | `\d model` 顯示 `"uq_model_active_kind" UNIQUE, btree (kind) WHERE is_active = true`。`model_activation.py:58-77` 先把舊的取消並寫入，再設定新的。 |
| 影像特徵模型切換要先確認，並補算全部樣本 | **通過** | 沒確認時回 400 `image_model_confirm_required`（`:216-222`，pytest 也測到）。日誌 `model.image_recompute.start total=576, missing=576` 到 `finish`，資料庫 `sample_embedding_vitb14=576`、`class_prototype_vitb14=24`。補算失敗時不會切換模型（`:155-161`）。附註：樣本的圖檔若不存在會被靜默略過（`:113-118`）。 |
| 補算期間暫停辨識 | **通過** | `inspection.py:99-107` 與 `inspection_classify.py:44-52` 都有檢查。`find_similar` 沒有暫停，但它只讀取舊模型的資料，不影響正確性。 |
| OQ-022、OQ-023、OQ-024 與程式相符 | **通過** | OQ-023：`chat_models.py:143` 傳入基底網址，套件 `providers.py:507-508` 會自行補上 `/v1beta/models/{model}:generateContent`。OQ-024：`model_listing.py:244` 把 Google 標為不可用，`model_activation.py:190-196` 拒絕切換到 Google 的文字比對模型，套件 `rag.py:48` 確實帶 `input_type`。 |
| `listed_at` 有更新為最近一次讀到的時間 | **不通過**（小） | `model_listing.py:85-87` 對已存在的模型只更新 `supports_tools`。資料庫中每家服務的 `min(listed_at)=max(listed_at)` 都停在第一次寫入的時間，我在 14:06 重新讀取後也沒有變。 |
| 後端只回代碼，不回畫面文字（SPEC 3.2.2） | **不通過**（小） | `model_listing.py:219,243-245` 的 `source_label`、`unavailable_reason`，以及 `model_activation.py:160` 的 `error`，都是後端直接寫的中文字串，前端照原樣顯示（`FeatureModelsPanel.tsx:129,164`）。 |

---

## 3. 評測（SPEC 9.4）

| 檢查 | 結果 | 依據 |
|---|---|---|
| 每類 1 題，共 5 題 | **通過** | `default_tasks.json` 的題型統計：single、multi、write、refuse、recover 各 1 題。資料庫 `eval_task` 也是 5 筆。 |
| 啟動時冪等載入 `eval_task` | **通過**（附註） | `main.py:70` 呼叫 `sync_eval_tasks`。日誌 `startup db_ready ... eval_tasks={inserted=0, updated=5}`，pytest 也驗證過。附註：`eval_tasks.py:50-53` 用題型當作識別鍵，日後擴充到每類 8 題時，同類題目會互相覆蓋。 |
| 評測時寫入型工具自動拒絕 | **通過** | `approval.py:182-185` 在評測模式下直接回傳拒絕，`mcp_runner.py:286-294` 記錄為 denied。run 5、6 的 write 題 trace 都是 `propose_class:denied`（「使用者拒絕了這項修改資料的動作」）。 |
| 評測產生的暫時檢驗與候選被清除 | **通過** | `eval_tasks.py:120-159`。目前 `candidate=0`，答案中提到的候選 121 已不存在。 |
| 評測不改動使用者資料 | **不通過**（設計風險） | 清除時是刪掉「編號大於評測開始前最大值」的所有檢驗與候選（`evaluation.py:68-75`、`eval_tasks.py:125,139`），而不是只刪評測自己建立的。如果評測進行中（每次約 15–33 秒）使用者在「問助理」做了檢驗或產生候選，這些資料會被一起刪掉。這是從程式碼推斷的風險，我沒有實際觸發。 |
| 評測中途出錯後會停在「進行中」 | **不通過**（缺陷） | `evaluation.py:49-54` 在模型不存在時直接 `return`；整個流程只有 `try/finally`，沒有 `except`。題目迴圈外的任何例外（例如 `build_chat_api_config` 或寫入 `eval_result` 失敗）都會讓 `finished_at` 永遠是空的，該次評測會一直顯示「進行中」。 |
| 判定規則是決定性的 | **通過** | `eval_tasks.py:89-117` 是純規則判斷。 |
| 沒有為了讓數字好看而放寬 | **有條件通過／歷史無法驗證** | 現行規則偏寬鬆，但沒看到放寬的證據：沒有用到 `expected_tools`；multi 題只檢查 locate 在 classify 之前（run 5 的實際順序是 locate → get_expected_list → classify，仍判通過）；「完成」只看有沒有回答，不核對答案內容是否符合 `expected_outcome`。這些檔案都沒有納入 git，所以規則過去有沒有改過**無法驗證**。 |
| 未評測模型回傳空結果，畫面顯示「—」 | **通過** | `evaluation.py:216-229` 回傳 `metrics=None`，`ModelEvalPanel.tsx:50-60` 沒有數據時顯示 `copy.emptyDash`（「—」）。截圖 local 與 cloud-models 也都是「—」。 |

---

## 4. 前端與設計規範（SPEC 8.2、8.9、`page_6.html`）

| 檢查 | 結果 | 依據 |
|---|---|---|
| 指定的 12 個檔案都少於 300 行 | **通過** | 最大是 `useModelsPage.ts` 244 行、`models-eval.css` 243 行。整個 `frontend/src` 沒有任何檔案達到 300 行。 |
| 沒有 `style=` | **通過** | 全部 `.tsx` 中搜尋 `style=` 的結果是 0。 |
| `tokens.css` 以外沒有 `#hex` 或 `rgba()` | **通過** | 搜尋結果是 0。 |
| `.tsx`、`api/`、`hooks/` 沒有中文字串 | **通過** | 用 CJK 字元範圍搜尋，結果是 0。 |
| 畫面不出現 API 路徑、JSON、英文錯誤 | **通過** | 7 張截圖都沒有。`api/client.ts` 在無法解析錯誤時會改用中文的通用訊息。 |
| 金鑰輸入是密碼型；已儲存時只顯示圓點 | **通過** | `ProviderKeySection.tsx:48` 是 `type="password"`。`:90-93` 顯示的是固定的圓點文字，不是由金鑰產生的。 |
| 版面與示意稿 `page_6.html` 一致 | **通過** | 各區塊與文案都對得上。實作多了「移除金鑰」按鈕，這是 4.8 要求的功能。 |
| 後端 `.py` 全部少於 300 行 | **不通過**（舊檔，非第 9 步引入） | `backend/tests/test_stage5_mcp.py` 有 **377** 行。第 9 步新增的檔案都少於 300 行，最大是 `evaluation.py` 268 行。 |
| `api/` 沒有直接用 ORM 寫資料庫 | **通過** | 在 `backend/app/api/*.py` 搜尋 add、delete、commit、flush 等，唯一命中是 `chat.py:84` 的 `_background_tasks.add(task)`，這是 Python 的集合操作，不是資料庫寫入。 |

---

## 5. 實機截圖（7 張逐張看過）

- **local**：本機模型清單 5 個，qwen2.5:3b 標示「使用中」，指標都是「—」。畫面上有「無法連線至本機模型服務」的錯誤，對應日誌中的 503；清單是資料庫原有的資料。→ **通過**
- **invalid-key**：Anthropic 輸入框下方顯示白話錯誤，不顯示清單，三家都是「尚未設定金鑰」（前端在失敗後刪掉了這把新金鑰，日誌 `83239bc2` 可證）。→ **通過**
- **cloud-models**：三家都是「金鑰已儲存」，金鑰只顯示圓點，未評測模型的指標是「—」。→ **通過**
- **chat-switched**：回答「類別 45：1 個、類別 48：1 個」。日誌 `fd198e4b` 的 `agent.run.start model='claude-haiku-5-5'`，內容一致。→ **通過**（T13）
- **evaluated**：haiku 顯示 100%／100%／6.5 秒。資料庫 run 5 為 1.0／1.0／6547 毫秒，相符。→ **通過**
- **gemini-eval**：100%／100%／3.0 秒。資料庫 run 6 為 3037 毫秒，相符；畫面有「未確認」與「已評測」標籤。→ **通過**
- **image-confirm**：顯示「576 張樣本照片都要重新計算特徵」，與資料庫 `sample_image=576` 相符，並有確認與取消按鈕。→ **通過**
- 兩張影像模型卡的數字（89.4%／13.1 毫秒、93.8%／37.5 毫秒）與 `data/tless/eval_results.json` 的 0.89375／13.084、0.9375／37.554 相符。→ **通過**

---

## 6. 自動化測試與建置

```
$ mkdir -p /tmp/rev9_logs && LOG_DIR=/tmp/rev9_logs PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=backend backend/.venv/bin/python -m pytest -p no:cacheprovider backend/tests/test_stage9_models_eval.py -v
test_missing_encryption_key_refuses_save PASSED
test_auto_reject_write_for_eval PASSED
test_eval_tasks_sync_and_image_recompute_confirm PASSED
test_live_providers_keys_listing_delete_guard_and_eval_empty PASSED
======================== 4 passed, 1 warning in 43.76s =========================
$ ./frontend/node_modules/.bin/tsc --noEmit -p frontend/tsconfig.json      → exit=0，沒有輸出
$ npm --prefix frontend exec vite build -- frontend --outDir /tmp/rev9_dist --emptyOutDir
✓ 77 modules transformed. ✓ built in 955ms                                → exit=0
```

- 測試、tsc、vite build：**通過**。前後對帳：**通過**（第 0 節，完全相同）。
- 測試本身的弱點：
  - `_assert_no_secrets_leaked`（`test_stage9_models_eval.py:21`）固定讀 `logs/app.log`，不管 `LOG_DIR` 設成什麼。所以這次執行時它檢查的是舊檔，不是本次產生的日誌。我另外自己掃了 `/tmp/rev9_logs`，命中 0。
  - 測試 1 在 anthropic 已經有金鑰時，不會檢查原本的密文有沒有被改動。
  - 無效金鑰的測試沒有驗證模型清單筆數不變。
- 報告中「全套 40 passed」：**無法驗證**。我只依指示執行了第 9 步的測試檔。

---

## 7. 報告、雜湊、逐字比對與 REC-020

| 檢查 | 結果 | 依據 |
|---|---|---|
| 報告頂部清單與第 9 節都收錄 `stage-9-app.log`，且雜湊相符 | **通過** | `test-report.md:30` 與 `:1838` 的 SHA-256 都是 `b67c5538…eef93`，和我實際算出的一致。 |
| 報告中的日誌片段與證據日誌逐字相同 | **通過** | 5 段都用 `sed -n` 取出後 `diff`：13272-13308（37 行）、13419-13473（55 行）、13531-13714（184 行）、13724-13868（145 行）、13891-13964（74 行），全部 **IDENTICAL**。 |
| `eval_run`／`eval_result` 與畫面一致 | **通過** | 資料庫：run 5（haiku）與 run 6（gemini）各 5 筆，全部為 true，平均 6547 與 3037 毫秒，與截圖相符。 |
| **REC-020「誠實揭露」與實情相符** | **不通過** | 見下方說明。 |

**REC-020 為什麼不通過：**

REC-020 寫的是「前幾次瀏覽器測試曾因腳本定位錯誤失敗，並留下 eval_run 1–4 的紀錄；最終測試前已重置」。但證據日誌顯示的是另一回事：

- **run 1–4 都是跑完的評測**。每一次都有 `eval.agent.finish ... completed_tasks=5`（日誌第 11724、11833、12336、12475 行）。
- 它們的實際成績是：

  | run | 模型 | 結果 |
  |---|---|---|
  | 1 | haiku | write 題未通過 → 4/5 |
  | 2 | gemini | write 題未通過 → 4/5 |
  | 3 | haiku | write 題未通過 → 4/5 |
  | 4 | gemini | write 與 recover 都未通過 → 3/5 |

- run 4 的 recover 題是模型本身的行為造成的：gemini 第一次呼叫就帶了 `allow_downscale=True`，沒有先失敗，所以被判未通過（第 12445-12473 行）。**這一筆完全沒有被揭露**。
- write 題失敗是因為原本的題目照片找不到零件（第 11657-11675 行，`locate_parts` 出現 WARNING）。換照片有正當理由，但 REC-020 寫成「第一次」失敗，實際上兩個模型共失敗了 4 次。
- 刪除 eval_run 1–4 **沒有任何應用程式日誌**：`grep "db delete eval_run|eval_result"` 的結果是 0。11:19:25 到 11:21:18 重新啟動之間，金鑰、雲端模型與評測紀錄是在應用程式之外被清掉的。
- `test-report.md` 第 9.2 節只列出 5/5 的 run 5、6。

這不符合 SPEC 10.3「數字如實記錄，不論好壞」與 12.5「數字沒有被美化」。建議依日誌把 run 1–4 的結果補進報告，並更正 REC-020 的描述。

**其他日誌觀察：**
- `GET /api/models/image-feature/status` 是前端定期呼叫的路徑，卻被記錄了 148 次，違反 SPEC 3.3 第 7 條。
- 金鑰驗證失敗時，沒有記下原始錯誤（例如服務回的 401），違反 3.3 第 8 條。
- `has_key` 這個布林值被誤遮成 `'[REDACTED]'`，只是外觀問題，不影響安全。

---

## 審查總結

**通過**
- 主密鑰缺失時拒絕儲存；資料庫中的金鑰是 Fernet 密文。
- 所有回應、日誌、tool_call、trace 中的金鑰命中數為 0（含資料庫中實際存放的金鑰）。
- T21 移除使用中服務的金鑰被拒。
- 無效金鑰回傳白話錯誤，且不更新清單。
- `chat` 分類、`supports_tools` 留空並標「未確認」。
- `uq_model_active_kind` 確保每種類只有一個使用中模型。
- 影像模型切換需要確認，補算 576 張，補算期間辨識暫停。
- OQ-022、OQ-023、OQ-024 與程式相符。
- 評測：5 題、冪等載入、寫入型工具自動拒絕、暫時資料被清除、判定規則決定性、未評測時顯示「—」。
- 前端：檔案行數、無 `style=`、無寫死顏色、無中文字串、密碼型輸入與圓點顯示、與示意稿一致。
- `api/` 沒有直接用 ORM 寫資料庫。
- 7 張截圖的內容與資料庫數字一致。
- pytest 4 passed、tsc 與 vite build 0 錯誤、前後對帳完全相同。
- 報告的雜湊正確，5 段日誌逐字相同。

**不通過**
1. **REC-020 的揭露與實情不符**：run 1–4 是跑完的評測（成績 4/5、4/5、4/5、3/5），卻被寫成腳本失敗，並在應用程式之外刪除、沒有日誌；run 4 的 recover 失敗沒有揭露。
2. **用無效金鑰「更換金鑰」會覆蓋原本可用的金鑰**（`credentials.py:132-135`、`useProviderKeyActions.ts:50`）。
3. **評測清除暫時資料時，可能誤刪同時段使用者的檢驗與候選**（`eval_tasks.py:125,139`）。
4. 評測在題目迴圈外出錯時，會一直停在「進行中」（`evaluation.py:49-54`，沒有 `except`）。
5. `listed_at` 重新讀取後沒有更新（`model_listing.py:85-87`）。
6. 後端服務層直接回傳中文畫面文字，違反 SPEC 3.2.2（`model_listing.py:219,243-245`、`model_activation.py:160`）。
7. `backend/tests/test_stage5_mcp.py` 有 377 行，超過 300 行（第 5 步的舊檔）。
8. 定期查詢補算進度的路徑被逐筆記錄 148 次；金鑰驗證失敗時沒有記錄原始錯誤（SPEC 3.3 第 7、8 條）。

**無法驗證**
- 報告所寫的全套 40 passed（我只執行了第 9 步的測試檔）。
- 評測判定規則過去有沒有被修改過（相關檔案都沒有納入 git）。
- 資料庫中那把和 `.env` 不同的 NVIDIA 金鑰目前是否有效（我沒有用它對外發出請求）。
- 文字比對模型「使用中」那一列的文字對比度是否達到 4.5:1（從截圖目測偏暗，沒有實際量測）。
