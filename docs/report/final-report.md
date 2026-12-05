# 零件檢驗助理：以免訓練開放集視覺管線與 MCP 工具治理實現工廠零件點交之人機協作系統

*Part Inspection Assistant: A Human-in-the-Loop Industrial Part Verification System with Training-Free Open-Set Vision and MCP Tool Governance*

智慧製程系統（2026 秋季）期末專題論文

| 欄位 | 內容 |
| --- | --- |
| 學號／姓名 | P76154278　陳羿錦 |
| 對應計畫書 | 正式計畫書 `P76154278_陳羿錦_期末專題計畫書 (2).pdf`（計畫書表 7 六大量測目標） |
| 實作版本 | 分支 `redesign`；資料庫遷移版本 `0002_inspection_confirm` |
| 實測日期 | 2026-12-03（影像評測 `generated_at=2026-12-03T12:14:35Z`；助理評測 run 55–59，UTC+08:00 22:10–22:29） |
| 互動式附圖 | `architecture.html`、`er-diagram.html`、`workflow.html`（位於 `docs/report/`，可縮放並點選元件檢視說明） |

中華民國 115 年 12 月（2026 年 12 月）

---

# 摘要

工廠現場的零件點交長期仰賴人工目視，而金屬件與塑膠射出件多屬無紋理、外觀相近的工業零件；傳統以大量標註資料訓練之物件偵測模型，在「類別經常新增、每類樣本極少」的情境下難以持續維護。本研究實作「零件檢驗助理」，以純推論、免訓練之開放集視覺管線——OWLv2 開放詞彙定位、MobileSAM 遮罩與前景緊密裁切、DINOv2 特徵萃取，以及 1-NN 逐樣本比對搭配留一法（LOO）自適應門檻——結合 Model Context Protocol（MCP）工具協定與多模型對話代理，使現場人員能以自然語言加照片完成零件辨識、工單比對、未見零件送審與人工確認。

本研究於 T-LESS 資料集（24 個已知類別、576 張樣本、600 張單件測試圖、200 張場景圖）進行實測，計畫書表 7 之六大量測目標全數達成：5 張樣本分類準確率 95.63%（高於 ResNet50 之 95.42%）、相似檢索 Top-1 為 97.71%、已知零件誤判為未見之比例 0.83%、report 切分定位召回率 63.10%、每張影像平均推論 1.285 秒且三模型同時常駐僅占 727.88 MiB 顯示記憶體，以及最佳雲端助理於 40 題零洩題評測之工具選對率 95.0% 與任務完成率 90.0%。針對密集遮擋場景工單比對正確率僅 40.67% 之限制，本系統以「高召回定位、現場人工確認與漏檢補登、寫入強制人工核准、跨工具停用阻斷」之人機協作設計加以補足，並於第 5.7 節完整揭露評測集參與方法選型等方法學限制。

此外，本文以實測結果說明影像特徵、零件定位與系統元件之選用理由與取捨（於相同條件下比較五種免訓練定位做法），並將計畫書之九項系統流程測試與效度威脅逐項對照至本文章節與證據。

**關鍵詞**：免訓練視覺、開放集辨識、少樣本分類、DINOv2、OWLv2、Model Context Protocol、人機協作、工業零件點交

# Abstract

Industrial part handover on the factory floor still relies largely on manual visual inspection, and metal or injection-molded plastic parts are typically texture-less and visually similar. Conventional object detectors trained on large annotated datasets are difficult to maintain when new part classes are frequently introduced with only a handful of samples each. This study implements the Part Inspection Assistant, a human-in-the-loop system that couples a training-free, inference-only open-set vision pipeline—OWLv2 open-vocabulary localization, MobileSAM masking with tight foreground cropping, DINOv2 feature extraction, and per-sample 1-nearest-neighbor (1-NN) matching with leave-one-out (LOO) adaptive thresholds—with the Model Context Protocol (MCP) and a multi-model conversational agent. Floor operators can identify parts, check work orders, submit unseen parts for review, and confirm results using natural language and photographs.

Evaluated on the T-LESS dataset (24 known classes, 576 samples, 600 single-object test images, and 200 scene images), the system meets all six measurement targets listed in Table 7 of the project proposal: a 5-shot classification accuracy of 95.63% (versus 95.42% for ResNet50), a Top-1 similarity retrieval accuracy of 97.71%, a known-to-unseen misclassification rate of 0.83%, a localization recall of 63.10% on the report split, an average latency of 1.285 s per image with only 727.88 MiB of GPU memory for the three resident models, and, for the best cloud assistant on a leakage-free 40-task benchmark, 95.0% correct tool selection and 90.0% task completion. To compensate for the limited work-order matching accuracy of 40.67% in densely occluded scenes, the system adopts a human-in-the-loop design comprising high-recall localization, on-site human confirmation with supplementation of missed detections, mandatory human approval for write operations, and cross-tool disable enforcement. Methodological limitations, including configuration selection performed on the evaluation sets, are fully disclosed in Section 5.7.

The paper further justifies the choice of image features, localization methods, and system components with measured results (five training-free localization methods are compared under identical conditions), and maps the nine system flow tests and the threats to validity listed in the proposal to the corresponding sections and evidence.

**Keywords**: training-free vision, open-set recognition, few-shot classification, DINOv2, OWLv2, Model Context Protocol, human-in-the-loop, industrial part handover

# 目錄

- 第一章　緒論
- 第二章　相關技術與方法基礎
- 第三章　系統架構、資料庫設計與核心流程
- 第四章　系統實機展示與人機操作驗證
- 第五章　實驗設計、實測結果分析與討論
- 第六章　結論與未來展望
- 參考文獻
- 附錄

# 第一章　緒論

## 1.1　研究背景與產業痛點

製造現場的零件點交，係指依工單核對實際到料之零件類別與數量，確認無短少、多出或混料後方得簽收。此一作業目前多仰賴人工目視，而其困難主要源自四個面向。

第一，工業零件外觀相近且缺乏紋理。金屬加工件與塑膠射出件多為單一色澤，彼此差異往往僅在孔位、凸緣或長寬比例；T-LESS 資料集即是為此類「無紋理物件」所建立之公開基準 [1]，顯示一般依賴紋理特徵的辨識方法在此情境下易於失效。第二，零件類別持續新增而樣本稀少。新料號上線之初通常僅能取得少數幾張照片，若每次皆需重新標註並訓練偵測模型，其標註與運算成本將難以負擔，亦不符合中小型製造業之維運能力。

第三，點交結果必須有可追溯的人工責任。工單是否短少、多出或混入未見零件，最終仍須由現場人員簽核；若將系統輸出直接視為點交結論，任何誤判都可能直接轉化為物料錯誤，故系統必須保留「系統初判」與「人工確認」兩條可稽核的紀錄。第四，對話式助理本身帶來新的安全風險。若允許語言模型直接寫入類別資料、繞過管理者停用之功能，可能造成資料庫汙染；服務金鑰與內部工具名稱亦不應暴露於使用者介面或對話內容之中。

## 1.2　研究目的與計畫書目標對應

針對上述痛點，本研究設定以下四項研究目的，並以正式計畫書表 7 所列六項量測目標作為可驗證之成功準則：

1. 建立免訓練（training-free）之少樣本與開放集零件辨識管線，使新增類別僅需加入樣本照片，而無須任何反向傳播微調；對應計畫書表 7 目標 1（5 張樣本分類準確率 ≥ 85% 且高於 ResNet50）、目標 2（相似檢索第一名同類 ≥ 90%）與目標 3（已知零件誤判為未見 ≤ 10%）。
2. 於多零件場景中以開放詞彙偵測器定位零件，並在消費級顯示卡上維持即時可用之推論延遲；對應目標 4（report 切分定位召回率 ≥ 60%）與目標 5（每張 ≤ 2.0 秒且顯示記憶體 < 6 GB）。
3. 以 MCP 標準工具協定將視覺能力封裝為 8 個工具，使雲端與本機之多種對話模型可熱切換使用，並以守衛機制確保安全；對應目標 6（雲端對話模型 40 題工具選對 ≥ 85%、任務完成 ≥ 80%）。
4. 設計「人工確認」與「人工核准」兩條回饋迴路：場景點交結果一律由現場人員確認或更正，新類別之建立一律經人工核准，並以可重現之實測如實揭露方法學限制。

## 1.3　系統設計核心理念與報告架構

本系統之設計核心可歸納為「純推論、免訓練」與「人機協作治理」兩項理念。前者指所有視覺模型均使用公開預訓練權重，執行期間不進行任何訓練或微調，新類別之知識完全以樣本向量與自適應門檻之形式存放於資料庫；後者指系統負責高召回地找出候選並標示不確定性，而最終點交數量、新類別建立與任何資料寫入，均由人員確認或核准後方生效，並以時間戳與工具呼叫紀錄留存稽核軌跡。

本論文其餘章節安排如下：第二章回顧無紋理工業物件資料集、免訓練開放集視覺基礎模型、MCP 工具協定與開放集辨識，並以實測結果說明各項技術之選用理由與取捨；第三章說明六大分層系統架構、資料庫實體關聯模型與關聯式綱要、三大核心運作流程及 MCP 工具治理設計；第四章以十張實機截圖說明系統之人機操作情境，並整理 30 張展示樣本與展示流程；第五章陳述實驗設計、計畫書表 7 達成情形、E1–E8 視覺實驗、五模型對話代理評測、自動化測試與計畫書九項流程測試之對照，並討論創新性、研究限制與效度威脅；第六章總結研究成果並提出未來展望。

# 第二章　相關技術與方法基礎

## 2.1　無紋理工業物件與 T-LESS 基準資料集

T-LESS 為 Hodaň 等人 [1] 針對無紋理工業物件所建立之 RGB-D 資料集，收錄 30 個外觀相近、缺乏顯著紋理之工業物件，其訓練影像以轉盤方式對單一物件進行多視角拍攝，測試影像則為多物件堆疊與相互遮擋之場景。由於物件之間的差異主要來自幾何形狀而非表面紋理，T-LESS 被廣泛用於評估物件辨識與姿態估測方法在工業情境下的穩健性。

本研究採用其 BOP 版本：選取 24 個物件作為已知類別（系統類別編號 25–48），每類 24 張樣本共 576 張；另保留 6 個物件作為未見類別，以評估開放集辨識能力。場景測試共 200 張，依場景編號區分為僅供選參之 tune 切分（50 張）與僅供報告之 report 切分（150 張），詳細切分方式見第 5.1 節。

## 2.2　免訓練開放集視覺基礎模型：OWLv2、MobileSAM 與 DINOv2

OWLv2 由 Minderer 等人 [2] 提出，透過在大規模網路影像文字配對資料上進行自我訓練，擴充開放詞彙物件偵測之規模，使模型能以任意文字提示詞偵測未於訓練標註中出現之物件類別。本研究以 `an object`、`a part`、`a component` 等通用提示詞進行類別無關之零件定位，無須針對 T-LESS 進行任何微調；早期版本 OWL-ViT [10] 將視覺與文字之對比式預訓練模型轉用於物件偵測，可用文字或範例影像作為查詢條件，本研究將其保留於範例搜尋路徑並作為 E5 定位實驗之對照方法。

MobileSAM 由 Zhang 等人 [3] 提出，以解耦蒸餾方式將 Segment Anything（SAM）[11] 之大型影像編碼器壓縮為輕量編碼器，使可提示之影像分割得以在資源有限之硬體上執行。本研究以 OWLv2 之定位框作為提示，取得零件遮罩後再進行前景緊密裁切，使場景裁切與資料集樣本之尺度及構圖對齊。

DINOv2 由 Oquab 等人 [4] 提出，以自監督學習在大規模精選影像資料上訓練視覺 Transformer，所得特徵可在不微調之情況下直接用於檢索與最近鄰分類等下游任務。本研究採用 DINOv2 ViT-S/14（384 維，預設）與 ViT-B/14（768 維）萃取 L2 正規化特徵，並以 He 等人 [5] 之 ImageNet 監督式 ResNet50 作為少樣本分類之對照基線。樣本與偵測向量儲存於 PostgreSQL [8] 之 pgvector 擴充 [9]，並以 Malkov 與 Yashunin [6] 提出之階層式可導航小世界圖（HNSW）索引加速餘弦相似度檢索。

## 2.3　Model Context Protocol 工具協定與人機協作治理

Model Context Protocol（MCP）[7] 為一項開放協定，以 JSON-RPC 2.0 訊息格式定義語言模型應用（客戶端）與外部能力提供者（伺服器）之間的互動方式，其中 `tools/list` 用於列舉可用工具及其 JSON Schema 參數定義，`tools/call` 用於執行指定工具。透過此標準介面，工具層得以與對話模型解耦，同一組工具可同時供多家雲端服務或本機模型使用。Yao 等人提出之 ReAct [12] 將推理與行動交錯進行，使語言模型可依前一步工具之結果決定下一步之呼叫；本系統之代理即依此方式多輪串接影像工具，並以事先撰寫之流程說明（Skill）約束多步驟任務之順序與檢查事項。

然而，讓語言模型自主呼叫工具亦意味著模型可能在未經授權之情況下修改資料、重複嘗試失敗步驟，或藉由其他工具間接繞過管理者停用之功能。因此，本研究於 MCP 伺服器內部加入工具協調守衛與人工核准閘門，將「唯讀」與「寫入」工具明確區分，寫入動作一律暫停等待人員核准，並對停用依賴、重試次數與敏感憑證施以系統層級之強制約束，而非僅依賴系統提示詞之軟性規範。其具體設計詳見第 3.5 節。

## 2.4　開放集辨識與原型式少樣本分類

Snell 等人之原型網路 [13] 以各類別樣本特徵之平均作為類別原型，並以查詢樣本與原型之距離進行分類。本研究沿用「以樣本特徵代表類別」之概念，但完全不進行訓練：直接以預訓練特徵計算各類別之代表特徵，並於實測後改以逐樣本最近鄰（1-NN）比對保留各視角資訊（理由見第 2.5 節與第 5.6.1 節）。Scheirer 等人 [14] 指出，實際應用中之測試資料可能包含訓練時未出現之類別，分類器應能拒絕此類樣本而非強行歸類；本研究即以各類別自身樣本計算之留一法門檻判定「未見」，並將未見零件分群為候選，經人工核准後方成為新類別。

## 2.5　技術選用說明與取捨

本節說明系統主要技術之選用理由。凡涉及效能之比較，數值皆取自本研究之實測檔案（`data/tless/eval_results.json`、`experiments/opt/out/cls_scores.json`、`experiments/opt/out/det_scores.json`），未實測之候選僅作定性說明，不臆測數值。

### 2.5.1　影像特徵：DINOv2 與監督式特徵

表 1 比較兩種 DINOv2 骨幹與計畫書指定之監督式對照 ResNet50 [5]，三者採完全相同之前處理與 1-NN 比對流程（E1／E2）。

**表 1　影像特徵骨幹之選用比較（480 張已知單件）**

| 候選 | 預訓練方式 | 維度 | 1-shot | 3-shot | 5-shot | 24-shot | 單張萃取平均 | 本研究定位 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| **DINOv2 ViT-S/14** | 自監督 | 384 | 53.96% | 92.92% | **95.63%** | 97.71% | **12.33 ms** | 預設 |
| DINOv2 ViT-B/14 | 自監督 | 768 | 54.38% | 94.38% | 95.63% | 97.71% | 36.67 ms | 可切換 |
| ResNet50 | ImageNet 監督式 | 2048 | 45.83% | 88.33% | 95.42% | 98.13% | 未量測 | 對照基線 |

選用 DINOv2 之理由在於其優勢集中於每類僅 1–3 張樣本之情境（1-shot 領先 ResNet50 約 8 個百分點、3-shot 領先約 4.6 個百分點），而新料號上線初期正屬此情境；5-shot 時兩者僅差 1 張（459 對 458），24-shot 時 ResNet50 反而較高，故本研究不宣稱 DINOv2 全面勝出。預設採 ViT-S/14 而非 ViT-B/14，係因兩者 5-shot 與 24-shot 準確率相同，而 ViT-S/14 之萃取時間約為三分之一、向量維度為一半，較適合 6 GB 顯示卡與 pgvector 儲存；ViT-B/14 則保留為可切換選項（切換時補算 576 筆樣本向量）。

於分類設定比較實驗（前景緊密裁切、1-NN、無測試時增強）中，ViT-S/14、ViT-B/14、ViT-L/14 與 ViT-B/14（含 register）之單件準確率分別為 97.71%、97.71%、98.12% 與 98.33%，場景裁切準確率分別為 70.06%、74.76%、77.59% 與 74.17%。較大骨幹於場景裁切上較佳，但 ViT-L/14 未納入線上管線，其延遲與顯示記憶體亦未量測，故列為未來可評估之選項；且此比較使用全部評測集選型，屬第 5.7 節所揭露之方法選型結果。CLIP 等圖文對比式特徵未納入本研究之實測，故不予比較。

### 2.5.2　零件定位：OWLv2、OWL-ViT 與其他免訓練做法

計畫書原以 OWL-ViT 為預設，並規劃以 MobileSAM 自動遮罩與規模較大之開放詞彙偵測模型作為替代。實測顯示 OWL-ViT 於計畫書原設定（門檻 0.10、啟用包含抑制）下，tune 5 個場景之召回率僅 28.79%，因此本研究於相同之 tune／report 切分上比較五種免訓練定位做法，其中 Grounding DINO（tiny 版本）[15] 與 OWL-ViT 分塊推論為計畫書以外之補充比較。各做法皆以 tune 切分最高 F1 選定門檻與後處理組合，結果如表 2 所示。

**表 2　零件定位做法之選用比較（report 150 張；設定依 tune F1 選定）**

| 做法 | 計畫書規劃 | 門檻 | tune F1 | 召回率 | 精確率 | F1 | FP／張 | 歷史耗時 ms |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| **OWLv2（採用）** | 替代做法 | 0.24 | **0.8189** | 63.10% | **80.10%** | **0.7059** | **1.05** | 1106.3 |
| Grounding DINO（tiny） | 補充比較 | 0.12 | 0.7981 | **64.68%** | 74.60% | 0.6929 | 1.48 | 711.3 |
| OWL-ViT | 原預設 | 0.04 | 0.6747 | 56.55% | 69.43% | 0.6233 | 1.67 | **103.3** |
| OWL-ViT 分塊推論 | 補充比較 | 0.04 | 0.6572 | 57.84% | 63.37% | 0.6048 | 2.25 | 481.8 |
| MobileSAM 自動遮罩 | 替代做法 | 0.95 | 0.2397 | 62.60% | 13.39% | 0.2206 | 27.21 | 7856.1 |

註：除 MobileSAM 自動遮罩啟用包含抑制外，其餘做法之最佳設定均為停用包含抑制、啟用群組大框移除；耗時為歷史偵測器實驗紀錄，不能取代第 5.3.7 節 E8 之完整管線量測。

OWLv2 之 tune F1 最高，且於 report 切分上精確率與 F1 皆為最佳、每張誤報最少，故採為預設。其取捨在於推論時間：OWLv2 為 OWL-ViT 之約 10.7 倍，亦為完整管線中最耗時之階段（E8 平均 1103.7 ms），但整體仍符合每張 2 秒之目標。Grounding DINO 之召回率略高（64.68%）且較快，但精確率較低、每張誤報較多，tune F1 亦較低，依「以 tune 選參、不以 report 選參」之原則未予採用。MobileSAM 自動遮罩召回率接近，但每張約 27 個誤報，不適合作為定位器。OWL-ViT 雖較快，召回率未達計畫書 60% 之目標，僅保留於範例搜尋路徑。

### 2.5.3　系統元件之選用理由與取捨

其餘系統元件之選用理由與取捨整理如表 3。

**表 3　系統元件之選用理由與取捨**

| 項目 | 採用 | 對照方案 | 選用理由（含實測依據） | 取捨與限制 |
| --- | --- | --- | --- | --- |
| 遮罩分割 | MobileSAM | 原版 SAM [11] | 以定位框為提示即可取得遮罩；載入後顯示記憶體僅由 591.43 MiB 增至 640.31 MiB（增加 48.88 MiB），遮罩階段平均 131.4 ms | 原版 SAM 未納入實測，無法量化兩者邊界精細度之差距 |
| 向量儲存 | PostgreSQL 16＋pgvector 0.8.7（HNSW） | 獨立向量資料庫 | 向量與類別、樣本、偵測同庫，可用外鍵 CASCADE 與同一交易維持一致，刪除樣本後即時重算門檻；四個 HNSW 索引支援 1-NN 與聚類 | 未與獨立向量資料庫進行效能比較；本研究規模為 576 筆樣本向量，大規模情境之效能未驗證 |
| 工具介面 | MCP（JSON-RPC 2.0，8 個工具） | 各家服務之直接 function calling | 同一組工具供雲端（Anthropic、Google）與本機共五個對話模型共用，並以同一份 40 題評測比較；`tools/list` 即時隱藏停用工具，稽核集中寫入 `tool_call` | 套件之 MCP 伺服器無法依資料庫過濾工具且不支援可選型別，須覆寫（OQ-017）；為共用已載入之模型與核准等待，採同程序橋接，避免 stdio 子行程重新載入約 721–742 MiB 之模型（OQ-018） |
| 對話代理框架 | agent-client-template [16]（固定 commit `86c45dc`） | 自行撰寫代理迴圈 | 內建 MCP、Skill 與多家服務之呼叫介面 | 未上架 PyPI，須以固定 commit 安裝（OQ-003）；Google 端點路徑與向量參數須另行調整（OQ-023、OQ-024） |
| 後端服務 | FastAPI [17]＋SQLAlchemy＋Alembic | — | 與 PyTorch 同一 Python 3.11 行程；以 SSE 即時推送步驟，並以 `asyncio.Event` 非同步等待人工核准（REC-014） | SSE 長連線曾占滿連線池，須改為短生命週期連線（REC-023） |
| 前端介面 | React 18 [18]＋Vite＋TypeScript | UI 元件庫 | 六個畫面；以 SVG `viewBox` 疊加偵測框，維持零行內樣式；`tsc` 與 `vite build` 0 錯誤 | 未使用元件庫，樣式須自行維護並依 300 行上限拆檔（OQ-008） |
| 對話模型 | 雲端模型為預設，本機 Ollama 為對照 | 僅用本機模型 | 本機純 CPU 下 `qwen2.5:7b` 超過 120 秒逾時、`qwen2.5:3b` 需 42.78 秒（OQ-019）；雲端 run 55、56 皆達標 | 雲端受速率限制與服務不可用影響（run 57、58），模型版本更新亦影響重現 |
| Skill 選用 | NVIDIA `nemotron-3.5-embed-1b`（2048 維） | Google 文字向量 | 兩類真實提問皆正確命中（相似度 0.5126、0.7049） | Google 介面不接受 `input_type` 參數（HTTP 400），列為不可用（OQ-024） |

# 第三章　系統架構、資料庫設計與核心流程

## 3.1　六大分層系統架構設計

本系統採六大分層架構，如圖 1 所示。第一層為前端操作介面層，以 React 18、Vite 與 TypeScript 實作「問助理」「零件類別」「新類別核准」「檢驗紀錄」「助理能做的事」與「模型設定」六個畫面；第二層為後端 API 與業務服務層，以 FastAPI 與 SQLAlchemy 實作六組 API 路由，並由服務層統一處理資料庫交易，`main.py` 中介層負責 `request_id`、結構化日誌與健康檢查；第三層為對話代理與 MCP 工具協定層，包含代理執行器、系統提示組裝、流程 Skills、MCP 橋接、MCP 伺服器（8 個工具）、工具協調守衛與人工核准閘門；第四層為純推論視覺引擎層；第五層為 PostgreSQL 16 與 pgvector 之資料儲存層；第六層為外部模型服務，涵蓋 Anthropic、Google、NVIDIA 三家雲端服務與本機 Ollama。

![圖 1　系統六大分層整體架構圖（互動版見 architecture.html）](figures/architecture.png)

在分層原則上，本系統首先嚴格隔離純視覺層：`backend/app/vision/`（`locate.py`、`segment.py`、`embed.py`、`classify.py`、`cluster.py`、`foreground.py`、`registry.py`）僅依賴設定、日誌與錯誤定義，不匯入任何資料庫模型與 API 路由，資料存取一律由 `services/vision_db.py` 與 `services/inspection.py` 串接。因此視覺管線可被評測程式獨立呼叫，E1–E8 評測與線上服務共用同一份程式碼，避免「評測版本」與「上線版本」不一致。

其次，系統提示採模組化外部檔案動態組裝。行為規則維護於 `prompts/01_role_and_rules.md`（角色與回答規則）、`02_handover_and_caveats.md`（點交與風險提醒）與 `03_tool_policy.md`（工具執行與錯誤復原）；`agent/prompt.py` 之 `load_system_prompt()` 依檔名排序讀取，缺檔或內容空白即拒絕執行，以避免代理在規則不完整之狀態下運作；程式碼內僅組裝結構化對話狀態，包括最近 6 則訊息、可用 `image_id`、最近 `inspection_id` 與待審 `candidate_id`。此外，`backend/skills/scene-inspection.md` 與 `add-class.md` 各定義 5 步驟之標準作業流程，並以文字向量比對自動選用。在程式碼紀律方面，所有 Python 檔案維持在 300 行以內（由 `backend/scripts/verify_final_evidence.py` 唯讀檢核），並以 302 項自動化測試進行回歸驗證。互動版架構圖 `architecture.html` 可切換深淺主題與縮放，點選任一元件即醒目標示其上下游資料流，並顯示職責、核心模組與介面規格。

## 3.2　純推論免訓練開放集視覺管線

本系統所有視覺模型皆使用公開預訓練權重，執行期間不進行任何訓練或微調。管線由定位、遮罩、特徵、分類與未見候選聚類五個階段串接而成，各階段所採用之模型與關鍵參數如表 4 所示，所列參數皆取自實際程式碼。

**表 4　純推論視覺管線各階段模型與關鍵參數**

| 階段 | 模型／方法 | 主要參數（實際程式碼） |
| --- | --- | --- |
| 定位 | OWLv2（`google/owlv2-base-patch16-ensemble`），範例搜尋保留 OWL-ViT 路徑 | 提示詞 `an object`、`a part`、`a component`；門檻 `0.24`；停用低分包含抑制、啟用群組大框移除、濾除面積比 > 0.5 之框；長邊上限 2000 畫素 |
| 遮罩 | MobileSAM | 以定位框為提示；之後以 `tight_crop_foreground(thr=25, margin=0.05)` 前景緊密裁切 |
| 特徵 | DINOv2 ViT-S/14（384 維，預設）／ViT-B/14（768 維） | L2 正規化 |
| 分類 | 1-NN 逐樣本比對＋1-NN 留一法（LOO）自適應門檻 | 門檻＝類內留一最近鄰相似度第 5 百分位，上限 0.90；單樣本類別 0.75；寬限 0.05（落在寬限內判為「不確定」） |
| 未見候選 | 向量聚類 | 與待審候選相似度 ≥ 0.80 歸為同群；與既有類別相似度 ≥ 0.85 視為過於相似 |

在分類階段，系統對每一個偵測框計算其與各類別所有樣本之最大餘弦相似度（1-NN 逐樣本比對），而非與類別平均原型比較，以保留每張樣本之視角資訊。各類別之判定門檻採 1-NN 留一法自適應決定：以類內每張樣本留一後之最近鄰相似度取第 5 百分位作為該類門檻（上限 0.90；僅一張樣本之類別採 0.75）。相似度不低於門檻者判為已知（`known`），落於門檻下方 0.05 寬限內者判為不確定（`uncertain`），其餘判為未見（`unseen`）。由於門檻由樣本分布自動決定，新增樣本或核准新類別後即可即時重算，無須人工逐類調整。

## 3.3　資料庫設計：實體關聯模型與關聯式綱要

### 3.3.1　設計概要與實體關聯模型

資料庫採 PostgreSQL 16 並啟用 `vector` 擴充。Alembic 遷移 `0001_initial` 建立 19 張關聯式業務表與 6 張 pgvector 向量表（合計 25 張），連同 Alembic 自動維護之 `alembic_version` 版本表，實體資料庫共計 26 張資料表；最終測試前後之「26 表列數快照」即以此計數。其後，`0002_inspection_confirm` 於 `inspection` 新增 `confirmed_at`、`confirmed_counts`、`confirmed_note` 三欄，以支援點交人工確認。

圖 2 為資料庫之實體關聯模型，依五個群組分色，並標示主鍵、外鍵、唯一鍵與基數。基數方面，一對多關聯以「1:N」表示；向量表、原型表與核准表則以「主鍵兼外鍵」或 UNIQUE 約束實現 1:0..1 之一對一關聯。三組多對多邏輯關聯以複合主鍵關聯表實現：`expected_item`（工單與類別，附數量）、`candidate_image`（候選與偵測框）與 `eval_result`（評測執行與題目）。互動版 `er-diagram.html` 可點選資料表檢視欄位、約束與索引摘要。

![圖 2　資料庫實體關聯模型（互動版見 er-diagram.html）](figures/er-diagram.png)

### 3.3.2　完整 26 張資料表之關聯式綱要

表 5 列出全部 26 張資料表之關聯式綱要。記法說明如下：粗體欄位為主鍵；「欄位→表」表示外鍵參照；（UQ）表示唯一約束；（CK）表示 CHECK 約束。

**表 5　完整 26 張資料表之關聯式綱要**

| 群組 | 資料表 | 關聯式綱要 |
| --- | --- | --- |
| 1 零件類別、樣本與向量（8 張） | part_class | (**class_id**, status（CK）, merged_into→part_class, dataset_object_id, created_at) |
| 1 | sample_image | (**sample_id**, class_id→part_class, file_path（UQ）, source（CK）, created_at) |
| 1 | class_prototype_vits14 | (**class_id→part_class**, embedding vector(384), threshold, sample_count) |
| 1 | class_prototype_vitb14 | (**class_id→part_class**, embedding vector(768), threshold, sample_count) |
| 1 | sample_embedding_vits14 | (**sample_id→sample_image**, embedding vector(384), created_at) |
| 1 | sample_embedding_vitb14 | (**sample_id→sample_image**, embedding vector(768), created_at) |
| 1 | detection_embedding_vits14 | (**detection_id→detection**, embedding vector(384)) |
| 1 | detection_embedding_vitb14 | (**detection_id→detection**, embedding vector(768)) |
| 2 影像、檢驗、偵測與人工確認（5 張） | uploaded_image | (**image_id**, file_path（UQ）, width, height, uploaded_at) |
| 2 | expected_list | (**list_id**, code（UQ）, source_scene) |
| 2 | expected_item | (**list_id→expected_list, class_id→part_class**, quantity（CK）) |
| 2 | inspection | (**inspection_id**, image_id→uploaded_image, list_id→expected_list, message_id→message, result（CK）, created_at, confirmed_at, confirmed_counts, confirmed_note) |
| 2 | detection | (**detection_id**, inspection_id→inspection, class_id→part_class, decision（CK）, similarity（CK）, bbox_x, bbox_y, bbox_w, bbox_h, mask_path, find_mode（CK）) |
| 3 未見零件候選與核准（3 張） | candidate | (**candidate_id**, status（CK）, nearest_class_id→part_class, nearest_similarity, result_class_id→part_class, created_at, decided_at) |
| 3 | candidate_image | (**candidate_id→candidate, detection_id→detection**) |
| 3 | approval | (**approval_id**, call_id→tool_call（UQ）, candidate_id→candidate, action（CK）, status（CK）, decided_at) |
| 4 對話、工具稽核與評測（7 張） | conversation | (**conversation_id**, started_at) |
| 4 | message | (**message_id**, conversation_id→conversation, model_id→model, image_id→uploaded_image, role（CK）, content, created_at) |
| 4 | tool_setting | (**tool_name**, display_name, effect（CK）, enabled) |
| 4 | tool_call | (**call_id**, message_id→message, tool_name→tool_setting, attempt_no（CK）, arguments, status（CK）, error_reason, fix_hint, duration_ms, created_at) |
| 4 | eval_task | (**task_id**, image_id→uploaded_image, task_type（CK）, prompt, expected_tools, expected_outcome, source_file) |
| 4 | eval_run | (**run_id**, model_id→model, with_skills, started_at, finished_at) |
| 4 | eval_result | (**run_id→eval_run, task_id→eval_task**, tool_correct, completed, latency_ms, trace) |
| 5 模型與加密憑證（含版本表，3 張） | provider_credential | (**provider**（CK）, key_encrypted, saved_at) |
| 5 | model | (**model_id**, provider→provider_credential, name, kind（CK）, dimension, supports_tools, is_active, listed_at) |
| 5 | alembic_version | (**version_num**) |

### 3.3.3　CHECK 約束設計

為確保列舉型欄位與數值範圍之資料完整性，本系統於資料庫層定義 17 個具名 CHECK 約束，如表 6 所示。將業務規則落實於資料庫約束而非僅在應用程式中檢查，可確保任何寫入路徑（包含後台管理 API 與直接之資料庫操作）皆無法寫入不合法之狀態值。

**表 6　CHECK 約束一覽（共 17 個具名約束）**

| 資料表 | 約束名稱 | 條件 |
| --- | --- | --- |
| part_class | `ck_part_class_status` | `status IN ('active','merged')` |
| sample_image | `ck_sample_image_source` | `source IN ('dataset','user')` |
| expected_item | `ck_expected_item_quantity` | `quantity > 0` |
| inspection | `ck_inspection_result` | `result IN ('match','mismatch','undetermined')` |
| detection | `ck_detection_decision`／`ck_detection_similarity`／`ck_detection_find_mode` | `decision IN ('known','uncertain','unseen')`；`0 ≤ similarity ≤ 1`；`find_mode IN ('all','class','example')` |
| candidate | `ck_candidate_status` | `status IN ('pending','approved','merged','rejected')` |
| message | `ck_message_role` | `role IN ('user','assistant')` |
| tool_setting | `ck_tool_setting_effect` | `effect IN ('read','write')` |
| tool_call | `ck_tool_call_attempt_no`／`ck_tool_call_status` | `attempt_no ≥ 1`；`status IN ('ok','error','held','denied')` |
| approval | `ck_approval_action`／`ck_approval_status` | `action IN ('create_class','add_sample')`；`status IN ('pending','approved','rejected')` |
| provider_credential | `ck_provider_credential_provider` | `provider IN ('anthropic','nvidia','google')` |
| model | `ck_model_kind` | `kind IN ('chat','text_embedding','image_feature')` |
| eval_task | `ck_eval_task_type` | `task_type IN ('single','multi','write','refuse','recover')` |

### 3.3.4　唯一性、HNSW 索引與外鍵刪除動作

表 7 彙整唯一性約束與索引設計。其中 `uq_model_provider_name_kind` 採 `NULLS NOT DISTINCT`，使本機模型（provider 為 NULL）亦不會重複登記；`uq_model_active_kind` 為部分唯一索引，確保每種模型類別同時僅有一個使用中模型；四個 HNSW 索引則支援樣本 1-NN 檢索、相似零件查詢與候選聚類。

**表 7　唯一性約束與索引設計**

| 物件 | 定義 | 目的 |
| --- | --- | --- |
| `sample_image.file_path`、`uploaded_image.file_path`、`expected_list.code` | UNIQUE | 檔案路徑與工單編號不重複 |
| `approval.call_id` | UNIQUE | 每次寫入呼叫恰對應一筆核准（1:1） |
| `uq_model_provider_name_kind` | UNIQUE (provider, name, kind) NULLS NOT DISTINCT | 本機模型（provider 為 NULL）亦不重複登記 |
| `uq_model_active_kind` | UNIQUE (kind) WHERE is_active = true | 每種模型類別同時只能有一個使用中 |
| `ix_sample_embedding_vits14_hnsw`、`ix_sample_embedding_vitb14_hnsw` | HNSW（`vector_cosine_ops`） | 樣本 1-NN 檢索與找相似 |
| `ix_detection_embedding_vits14_hnsw`、`ix_detection_embedding_vitb14_hnsw` | HNSW（`vector_cosine_ops`） | 候選聚類與「找出一樣的」 |

外鍵刪除動作之設計以「保留稽核軌跡」為原則：`conversation → message` 為 CASCADE，但 `message → inspection` 與 `message → tool_call` 為 SET NULL，因此刪除一段對話時，檢驗紀錄、候選、已核准類別與工具紀錄均會保留（T20 實測通過）；`inspection → detection → detection_embedding_*／candidate_image` 為 CASCADE；`model → eval_run` 與 `provider_credential → model` 亦為 CASCADE。在業務規則上，每個類別至少保留一張樣本（刪除最後一張時回傳 409 `last_sample_cannot_delete`），使用中模型所屬服務之金鑰亦不可刪除（409 `active_model_key_cannot_delete`）。

在向量分表設計上，同一筆樣本或偵測在兩種影像特徵模型下，分別保存於 `_vits14`（384 維）與 `_vitb14`（768 維）資料表，並由 `VECTOR_TABLES_BY_MODEL` 對應。切換影像特徵模型時須經使用者確認並補算向量；階段 9 實測補算 `sample_embedding_vitb14=576`、`class_prototype_vitb14=24`。

### 3.3.5　Alembic 版本遷移

資料庫結構以 Alembic 進行版本控管，兩個遷移版本之內容如表 8 所示；`0002_inspection_confirm` 新增之三欄皆允許空值，可完整降版。

**表 8　Alembic 資料庫版本遷移**

| 版本 | 內容 |
| --- | --- |
| `0001_initial` | `CREATE EXTENSION IF NOT EXISTS vector`；建立 19 張關聯表、6 張向量表、4 個 HNSW 索引與模型部分唯一索引 |
| `0002_inspection_confirm`（head） | `inspection` 新增 `confirmed_at TIMESTAMPTZ`、`confirmed_counts JSONB`、`confirmed_note TEXT`（皆可空，可完整降版） |

### 3.3.6　服務金鑰之 Fernet 加密設計

雲端服務金鑰之保存採對稱式加密。`services/credentials.py` 以環境變數 `APP_ENCRYPTION_KEY`（32 位元組 urlsafe base64）建立 `cryptography.fernet.Fernet`；若未設定主金鑰則立即失敗並回報 `missing_encryption_key`，絕不以明文儲存。密文存放於 `provider_credential.key_encrypted`（BYTEA），API 僅回傳「已儲存」狀態，畫面以遮罩點顯示並註明「金鑰內容不會再顯示，只能更換或移除」。此外，日誌與工具參數皆經 `sanitize_tool_arguments()` 遞迴遮罩含金鑰字樣之欄位與金鑰樣式字串，而 MCP 之 8 個工具中亦無任何讀取金鑰或刪除資料之工具。

## 3.4　系統核心運作流程

本系統之核心運作可歸納為三大流程：場景點交與人工確認（圖 3）、未見零件發現與人工核准（圖 4），以及 MCP 工具安全治理與多輪代理執行（圖 5）。互動版 `workflow.html` 可於三個分頁間切換，點選任一步驟即顯示說明與對應程式。

### 3.4.1　流程一：場景點交與人工確認

![圖 3　流程一：場景點交與人工確認（互動版見 workflow.html）](figures/workflow.png)

流程一始於現場人員於「問助理」上傳照片並提問，例如「請檢查這張照片和工單 W-0006 是否相符」。`locate_parts` 首先檢查照片長邊是否超過 2000 畫素；若超過即回傳 `image_too_large` 與修正提示，代理依 `prompts/03_tool_policy.md` 立即以 `allow_downscale=true` 重試一次並主動告知使用者（T7 以 2160×1620 照片實測通過）。通過尺寸檢核後，OWLv2 以門檻 0.24 與三個通用提示詞進行定位，停用低分包含抑制、移除涵蓋多個零件之群組大框，並濾除面積比 > 0.5 之框。

若無任何有效框，系統僅在照片通過保守之暗底單件前景條件時，才回傳保底框並記錄 `fallback_used`；否則回報 `no_parts_found`（「照片裡沒有找到任何零件」），提示使用者重拍而不臆測結果（T8 以純灰圖實測通過）。需特別說明的是，E5 定位評測明確停用此保底機制，以避免美化定位指標。

定位完成後，MobileSAM 遮罩裁出零件並以前景緊密裁切去除黑邊，使場景裁切與資料集樣本之尺度一致，再以 DINOv2 萃取特徵；此步驟同時寫入 `inspection`（`undetermined`）、`detection` 與 `detection_embedding_vits14`。接著 `classify_parts` 依第 3.2 節所述之 1-NN 與 LOO 門檻判定每一偵測為 `known`、`uncertain` 或 `unseen`。進行工單比對前，系統先檢查 `get_expected_list` 是否啟用（跨工具依賴守衛），再依類別數量得出 `match`、`mismatch` 或 `undetermined`；含不確定或未見零件時，不輕易下「相符」結論。

最後，助理僅以「類別 N」稱呼零件，並一律提醒「結果待人工確認」與「保留原始數量」。現場人員可於問助理或檢驗紀錄畫面按下「確認點交結果」，更正各類數量、以「新增類別」補登系統漏檢之類別並填寫備註；送出後寫入 `confirmed_at`、`confirmed_counts` 與 `confirmed_note`，而系統原始判定保留不覆寫，形成可稽核之雙軌紀錄。

### 3.4.2　流程二：未見零件發現與人工核准

![圖 4　流程二：未見零件發現與人工核准](figures/workflow-2.png)

判為 `unseen` 之偵測會與待審候選進行比對：相似度 ≥ 0.80 者歸入同一候選，否則建立新的 `candidate`（`pending`），並以 `candidate_image` 連結偵測框，同時記錄最相近之已知類別與相似度。使用者尚未表態時，助理僅詢問是否送審；若使用者已明確要求（含條件式要求），則直接呼叫 `propose_class` 而不重複詢問。

送審前，`validate_propose_class_service()` 先進行相似既有類別預檢，確認候選仍為 `pending`、至少有一張照片，且與最相近既有類別之相似度 < 0.85；否則回傳 `too_similar_to_existing`（「這個零件和類別 N 很像」）並建議改為併入（T17 以既有類別 48 要求建立新類別進行實測，正確被擋下）。預檢通過後，系統才建立 `held` 狀態之 `tool_call` 與 `pending` 之 `approval`，前端隨即顯示核准卡，「新類別核准」畫面亦可集中處理所有候選。

人員可選擇核准建立新類別、改為併入既有類別（「其實是類別 N」）或不建立；等待超過 10 分鐘則自動視為拒絕。核准建類或併入時，系統統一以遮罩前景緊密裁切保存為 `user` 樣本並萃取向量，再由 `recompute_class_prototype()` 即時重算類別原型與 1-NN LOO 門檻；拒絕時則不新增任何類別或樣本。依 `add-class` 流程第 5 步，核准後代理會再呼叫一次辨識以確認結果（T5 實測：新類別 200 重測判為 `known`，相似度 0.9818）。

### 3.4.3　流程三：MCP 工具安全治理與多輪代理執行

![圖 5　流程三：MCP 工具安全治理與多輪代理執行](figures/workflow-3.png)

代理於每一輪對話皆重新載入 `prompts/*.md` 與對話狀態，並以 Skills 選出適用之標準作業流程。MCP `tools/list` 每次皆即時查詢 `tool_setting.enabled`，因此停用之工具不會出現在模型可見之工具清單。`tools/call` 進入工具協調守衛後，依序檢查工具是否停用（含跨工具依賴）、同一步驟連續失敗是否已達 3 次，以及工具之讀寫性質：唯讀工具直接執行服務；寫入工具先驗證條件，再進入人工核准閘門，而評測模式下則自動拒絕。

每一次呼叫——無論成功、失敗、等待或拒絕——皆寫入 `tool_call`，內容包含第幾次嘗試、遮罩後參數、白話失敗原因、修正提示與耗時，並以 `request_id` 串接結構化日誌。代理依修正提示修正重試，或在工具停用、重試達上限時立即停止並以白話說明；最終回覆不含英文工具名稱、API 路徑或 JSON 內容。

## 3.5　MCP 工具協定與四大安全治理設計

### 3.5.1　協定架構

本系統以 JSON-RPC 2.0 實作 MCP 之 `initialize`、`tools/list` 與 `tools/call`，伺服器名稱為 `part-inspector`、版本 0.1.0，工具逾時設定為 660 秒，以涵蓋最長 10 分鐘之人工核准等待。傳輸方式支援兩種：其一為 In-Process Bridge，由 `agent/client.py` 之 `InProcessMCPBridge` 在同一行程內將 MCP 工具轉為代理可呼叫之工具，為線上對話與評測之預設路徑；其二為 stdio，以 `python -m app.agent.mcp_server` 獨立行程啟動，先將一般輸出導向 stderr 以確保 JSON-RPC 管道純淨，並透過 `APP_REQUEST_ID` 跨行程繼承請求編號。

工具參數由 `agent/tool_schemas.py` 以 JSON Schema 定義（`additionalProperties: false`，可選參數允許 `null`），唯讀工具標記為 `REVERSIBLE`，寫入工具標記為 `IRREVERSIBLE`。所有工具採統一錯誤格式 `{"ok": false, "code", "error_reason", "fix_hint"}`，其原因與提示皆為白話繁體中文（`backend/app/errors.py`）。

### 3.5.2　八個 MCP 工具完整規格

本系統共曝露 6 個唯讀工具與 2 個受控寫入工具，其輸入參數、回傳重點與主要錯誤碼如表 9 所示。所有工具另有三個共通錯誤碼：`tool_disabled`（403，「請前往『助理能做的事』頁面重新啟用該動作」）、`max_retries_exceeded`（429，「請停下來向使用者說明原因，不要再重複嘗試」）與 `internal_error`（500）。

**表 9　MCP 八個工具完整規格**

| 工具（畫面名稱） | 性質 | 輸入參數 | 回傳重點／核准前預檢 | 主要錯誤碼與自動修正提示 |
| --- | --- | --- | --- | --- |
| `locate_parts`（找出照片中的零件） | 唯讀 | `image_id`（必填）、`find_mode`：`all`／`class`／`example`、`class_id`（class 時）、`example_bbox` `[x,y,w,h]`（example 時）、`allow_downscale`（預設 false） | `inspection_id`、偵測框（`detection_id`、座標、遮罩）、數量 | `image_too_large`→縮小到長邊 2000 畫素以內再試（代理改以 `allow_downscale=true` 重試）；`no_parts_found`→請使用者重拍或靠近、不要猜測；`example_box_too_small`→請框選完整零件；`class_not_found` |
| `classify_parts`（辨識零件類別） | 唯讀 | `inspection_id`（必填）、`expected_list_code`（可選，如 `W-0002`） | 每個偵測之 known／uncertain／unseen、類別編號、相似度；工單比對結果；新產生之候選編號 | `no_classes_yet`→先建立類別；`expected_list_not_found`→回傳最接近的三個編號；`tool_disabled`（工單工具停用時阻斷工單比對） |
| `find_similar`（找相似的零件） | 唯讀 | `detection_id` 或 `sample_id`（二擇一） | `{count, items}`：最相近 5 張樣本 | `record_not_found`→回到上一步重新取得編號 |
| `get_expected_list`（查詢工單） | 唯讀 | `code`（必填） | 工單應有類別與數量 | `expected_list_not_found`→提示附最接近三個工單編號（T9 以 W-9999 實測） |
| `generate_report`（產生檢驗報表） | 唯讀 | `start_date`、`end_date`、`period`：today／week／month | 期間摘要與 CSV 下載位置 | `no_inspections_in_range`→如實告知；`invalid_period`；含工單紀錄時需 `get_expected_list` 啟用 |
| `query_tool_calls`（查詢執行紀錄） | 唯讀 | `period`／起訖日、`status`：ok／error／held／denied、`tool_name`、`page`、`page_size` | 分頁之工具執行紀錄（原因、提示、處理結果） | `invalid_tool_call_status`、`invalid_period` |
| `propose_class`（提出新類別） | 寫入（須人工核准） | `candidate_id` | 預檢：候選為 `pending`、至少 1 張照片、與既有類別相似度 < 0.85；回傳新類別編號、門檻與樣本數、`approval_id`、`call_id` | `too_similar_to_existing`（409，建議併入類別 N）、`candidate_already_decided`、`approval_denied`、`approval_timeout` |
| `add_sample`（把照片加入既有類別） | 寫入（須人工核准） | `detection_id`、`class_id` | 預檢：偵測與類別存在；回傳新樣本與重算後門檻、`approval_id`、`call_id` | `class_not_found`、`record_not_found`、`approval_denied`、`approval_timeout` |

### 3.5.3　四大安全治理機制

第一，寫入動作強制人工核准閘門。`execute_write_tool()` 先執行停用檢查與預檢，再建立 `held` 狀態之 `tool_call` 與 `pending` 之 `approval`，並以 `wait_for_approval()` 等待使用者決策（True 為核准、False 為拒絕、None 為逾時 10 分鐘）。未經核准絕不寫入資料庫；拒絕或逾時時 `tool_call` 記為 `denied`，並要求代理如實回報、不得重複提出相同請求。評測模式則以 `ToolExecutionContext(auto_reject_write=True)` 自動拒絕，確保 40 題評測不汙染資料。

第二，跨工具停用依賴阻斷。停用 `get_expected_list` 時，除該工具本身被 `tools/list` 隱藏並由 `_precheck_tool()` 阻擋外，`resolve_classify_list_id()` 亦會在 `classify_parts` 使用明示工單編號或沿用既有 `inspection.list_id` 之前進行檢查，`generate_report_service()` 在期間內含工單紀錄時同樣檢查，杜絕以其他工具間接繞過停用（T10 實測通過）。

第三，同一步驟連續 3 次失敗上限。`build_step_key()` 以工具名稱與主要目標參數識別「同一步驟」，並設定 `MAX_STEP_RETRIES = 3`；第 4 次呼叫直接回傳 `max_retries_exceeded` 並寫入紀錄，一旦成功即歸零。

第四，敏感憑證遮罩與零刪除工具曝露。金鑰以 Fernet 加密保存，工具參數、回傳與日誌皆經遞迴遮罩，系統提示亦要求拒絕提供任何金鑰。MCP 僅曝露 8 個唯讀或受控寫入工具，刪除樣本、刪除對話與移除金鑰等操作僅存在於後台管理介面 API，並受「最後一張樣本」與「使用中金鑰」之保護。

# 第四章　系統實機展示與人機操作驗證

## 4.1　零件辨識、場景點交與範例搜尋

本章所有截圖皆為 Playwright Chromium 實機驗收時擷取，原始檔存放於 `docs/evidence/screenshots/`。本節首先說明單件辨識、多零件場景點交、照片內範例搜尋與指定類別計數四項核心辨識功能。

![圖 6　單件零件辨識與相似檢索（T1）](../evidence/screenshots/t01.png)

圖 6 之情境為上傳 T-LESS 單件照片並詢問「這張照片是什麼零件？屬於哪一類？有沒有類似的已知零件？」。系統框出 1 個零件並判定為「類別 48」（相似度約 96%），並列出類別 48 另兩張樣本（91%、85%）與最接近之其他類別 47（87%），提醒兩類外觀接近。由於未提供工單，整體結果標示為「不確定」；助理僅以類別編號回答，不臆測零件名稱或用途。

![圖 7　多零件場景點交與工單比對（T2）](../evidence/screenshots/t02.png)

圖 7 之情境為上傳場景照片並要求「和工單 W-0006 比對，逐類別列出需要與找到的數量」。結論為「與工單 W-0006 不相符」：照片中找到 3 個、工單應有 5 個，表列類別 29 缺 1、類別 30 缺 1、類別 33 需要 2 找到 1、類別 34 相符，另有 1 個未看過之零件；助理並提醒找零件結果可能有遺漏，請現場人工複核。頁面頂端同步顯示「這個場景與工單不符」與「1 個新零件待核准」。

![圖 8　照片內框選「找出一樣的」與遺漏提醒（T15）](../evidence/screenshots/t15.png)

圖 8 之情境為先請助理框出照片中所有零件，再於右側照片點選其中一個零件並按下「找出一樣的」。系統以綠框標出「找到 2 個和它一樣的零件」，助理附註「範本搜尋結果僅供候選參考，可能有遺漏，請現場人工複核」；對於未看過之零件（候選編號 399），助理詢問是否送審，並明確表示在使用者表態前不會進行任何寫入。

![圖 9　指定單一類別計數（T16）](../evidence/screenshots/t16.png)

圖 9 之情境為「請以類別 30 的樣本為範例，找出並計算這張場景照片裡有幾個類別 30 的零件」。系統找到 1 個疑似類別 30 之零件（框座標 265, 258、寬 255、高 197，檢驗編號 813、偵測編號 1039），相似度約 0.79，仍標示為「不確定」並要求人工判斷；右側顯示「範本搜尋候選結果（可能有遺漏，請人工複核）」。此為 r4 驗收中與標註框 IoU ≥ 0.5 之成功案例；對另一場景以類別 33 搜尋時之 `no_parts_found` 失敗診斷仍保留於 `docs/open-questions.md`（OQ-026），故本案例不代表所有雜亂場景皆能成功。

## 4.2　未見零件送審與新類別核准

![圖 10　未見零件發現與寫入人工核准卡](../evidence/screenshots/stage-6-approval-pending.png)

圖 10 之情境為使用者要求「把待審候選 candidate_id=42 提出送審，建立成新類別」。步驟面板顯示「提出新類別：這個動作會修改類別資料，已先暫停，等你核准後才執行」；右側出現「需要你核准」卡片（N-0042），說明核准後將成為「類別 76」、最相近者為類別 30，並提供「核准建立」與「不建立」兩個按鈕。此畫面直接體現第 3.5.3 節之寫入強制人工核准閘門。

![圖 11　新類別核准管理與併入／拒絕流程](../evidence/screenshots/stage-7-pending-list.png)

圖 11 為「新類別核准」畫面，集中列出 3 個待核准候選，其中包含「2 張照片被歸成同一群」之聚類結果。候選 N-0058 顯示來源工單 W-0002 之照片與最相近之已知類別（類別 29「有點像」、類別 30 與 28「不太像」），並提供「核准，建立為類別 82」「其實是類別 29」（併入）與「不建立」三種決策，亦可依待核准、已建立、未建立與全部進行篩選。

## 4.3　類別樣本管理與點交人工確認

![圖 12　樣本少於 3 張之介面提醒](../evidence/screenshots/stage11_low_sample_tip.png)

圖 12 為於「零件類別」畫面檢視核准建立之類別 200。該類僅有 1 張樣本，畫面提示「目前樣本少於 3 張，建議補充不同角度的樣本照片以提升辨識穩定度」；頂端統計已建立類別、樣本數、待核准與容易混淆之類別組合，並說明「類別只有編號，沒有名稱，編號不會重複使用」。

![圖 13　檢驗紀錄之點交人工確認、補登與時間戳](../evidence/screenshots/stage11_confirm.png)

圖 13 為「檢驗紀錄」畫面，以今天、本週與本月統計檢驗次數、與工單相符或不符之次數及發現之新零件，右側列出最常短少之類別並可下載報表。展開「確認／更正」面板後，可修改各類別數量、補登漏檢類別並填寫備註（例如「現場複核完成」）；按下「確認點交結果」後，該列顯示「已確認 12/03 21:02」時間戳，其餘紀錄維持「待確認」，重新整理後仍能正確回填。此即第 3.4.1 節所述雙軌紀錄之實際呈現。

## 4.4　工具治理與多模型管理介面

![圖 14　助理工具開關與安全停用管理](../evidence/screenshots/stage-8-tools-overview.png)

圖 14 為「助理能做的事」畫面。8 個動作以白話說明並標示「只讀取，不需核准」或「會修改資料，需要核准」，可個別允許或停用；右側「最近的失敗與處理」逐筆顯示白話原因與助理之處理方式，包括使用者拒絕修改、等待核准超過 10 分鐘自動視為拒絕、找不到工單時回報最接近之三個編號，以及同一步驟連續重試達上限（3 次）；下方列出「場景檢驗」與「新增類別」兩個 5 步驟做事流程。

![圖 15　多模型設定與評測成效比較介面](../evidence/screenshots/stage-9-evaluated.png)

圖 15 為「模型設定」畫面，可切換本機模型與三家雲端服務；金鑰儲存後以遮罩顯示且不再回傳。每個模型可一鍵評測，顯示「選對動作的比例」「任務完成的比例」「回答所需時間」與五類任務通過情形；下方管理影像特徵模型（小型 ViT-S/14、中型 ViT-B/14）與 Skills 文字比對模型。必須誠實註記的是，此截圖（即本章第十張實機截圖）為階段 9 之 5 題快速評測畫面（80%／80%／5.9 秒，`write` 題未通過），影像特徵卡片上之數值亦為當時舊管線之紀錄；最終成績應以第五章之 40 題零洩題評測與 E1–E8 結果為準。

## 4.5　展示樣本集與展示流程

為使現場展示可重現且結果可預先核對，本研究自 T-LESS 整理 30 張展示樣本，存放於 `data/samples/demo_samples/`，並以 `ANSWER_KEY.md` 記錄每張之正確答案、來源檔與實測相似度。樣本集之組成如表 10 所示。

**表 10　展示樣本集組成（30 張）**

| 組別 | 張數 | 檔名 | 來源 | 預期結果（答案對照表實測） | 展示目的 |
| --- | --- | --- | --- | --- | --- |
| 已知類別單件 | 15 | `01`–`15` | 15 個已知物件之單件影像各 1 張 | 分別判為類別 25–34、39、43、45、47、48；1-NN 相似度 0.9368–0.9905 | 已知零件辨識與相似檢索（對應 T1） |
| 未見類別單件 | 10 | `16`–`25` | 未見物件 18、28、30、2 共 4 組，每組 2–3 個不同視角 | 皆判為未見；最高已知相似度 0.4475–0.8409；同組視角間相似度 0.9242–0.9818 | 未見送審、核准、同類再辨識與候選聚類（對應 T3–T5） |
| 多零件場景 | 3 | `26`–`28` | 測試場景 2、6、1 各 1 張 | 分別對應工單 W-0002（類別 28、29、30 各 1）、W-0006（類別 29、30、34 各 1，類別 33 共 2）、W-0001（類別 45、48 各 1） | 工單比對、點交人工確認與補登（對應 T2） |
| 邊界情境 | 2 | `29`–`30` | 評測用超大照片與空白照片 | 2160×1620 照片首次失敗後自動縮小重試；空白照片誠實回報沒有找到零件 | 失敗重試與不臆測（對應 T7、T8） |

未見類別之四組樣本為展示「沒看過、送審、核准、學會」之核心，其細節如表 11 所示。同組之不同視角間相似度皆高於未見候選之聚類門檻 0.80，而與已知類別之最高相似度皆低於同組相似度，可用以展示核准後同類零件即可被辨識。

**表 11　未見類別展示樣本（4 組 10 張）**

| 檔名 | 組別 | T-LESS 物件 | 最高已知相似度 | 同組視角相似度 |
| --- | --- | --- | --- | --- |
| `16_unseen_A_view1.png` | A | 18 | 0.8409 | 0.969 |
| `17_unseen_A_view2.png` | A | 18 | 0.8289 | 0.969 |
| `18_unseen_A_view3.png` | A | 18 | 0.8109 | 0.969 |
| `19_unseen_B_view1.png` | B | 28 | 0.5781 | 0.9818 |
| `20_unseen_B_view2.png` | B | 28 | 0.5904 | 0.9818 |
| `21_unseen_B_view3.png` | B | 28 | 0.6385 | 0.9818 |
| `22_unseen_C_view1.png` | C | 30 | 0.4475 | 0.9242 |
| `23_unseen_C_view2.png` | C | 30 | 0.4522 | 0.9242 |
| `24_unseen_D_view1.png` | D | 2 | 0.7176 | 0.9673 |
| `25_unseen_D_view2.png` | D | 2 | 0.7187 | 0.9673 |

展示流程依序如下，每一步驟皆以真實後端執行，步驟面板、相似度與紀錄均讀自資料庫：

1. 上傳 `01`–`15` 任一張並詢問零件類別，系統框出零件並回覆類別編號、相似度與最相近之樣本（同圖 6）。
2. 上傳 `16_unseen_A_view1.png`，系統判為未見並建立待審候選；使用者尚未表態時，助理僅詢問是否送審，不進行寫入（同圖 8 之候選詢問）。
3. 使用者要求送審後，`propose_class` 暫停並出現核准卡（同圖 10）；按下「核准建立」後，系統以該零件建立新類別並重算門檻，類別編號由資料庫發放且不重複使用。
4. 上傳同組之 `17`、`18`，驗證系統已能將同一零件之其他視角辨識為新類別；此一「核准後再辨識」與 T5 之實測（新類別 200 重測判為 known，相似度 0.9818）相同。
5. 另連續上傳 `19`、`20`，兩張未見零件會歸入同一候選，「新類別核准」畫面顯示「2 張照片被歸成同一群」（同圖 11）。
6. 上傳 `26`–`28` 並指定工單比對，系統列出各類別之應有與找到數量；現場人員於「檢驗紀錄」確認或更正數量並補登漏檢類別（同圖 13）。
7. 上傳 `29`、`30`，展示超大照片之自動縮小重試，以及空白照片回報「沒有找到零件」而不臆測。

需說明的是，展示樣本取自 T-LESS 之單件影像與測試場景，其中場景 1 屬 tune 切分、場景 2 與 6 屬 report 切分，故展示結果不構成獨立之測試集評估；場景 6 即第 4.1 節所述類別 33 範例搜尋未命中（OQ-026）之場景，展示時之工單比對結果仍須人工確認。

# 第五章　實驗設計、實測結果分析與討論

## 5.1　實驗資料切分與硬體環境

實驗資料切分與硬體環境如表 12 所示。單件測試之未見物件以固定亂數種子挑選；場景測試依場景編號嚴格區分 tune 與 report 兩個切分，所有定位與計數之參數僅以 tune 切分選定，report 切分僅用於報告最終數值。

**表 12　實驗資料切分與硬體環境**

| 實驗要素 | 設定 |
| --- | --- |
| 資料集 | T-LESS（BOP 版本）：24 個已知類別（系統類別 25–48），每類 24 張樣本共 576 張 |
| 單件測試 | 600 張：已知 480 張＋未見 120 張（未見物件 2、8、18、22、28、30；seed = 42） |
| 場景測試 | 200 張：tune 50 張（場景 1、4、8、9、17，僅供選參）＋report 150 張（其餘 15 個場景，僅供報告） |
| 硬體 | NVIDIA GTX 1060 6 GB（總量 6143.88 MiB）、WSL2；本機 Ollama 以 CPU 執行 |
| 證據 | 影像：`data/tless/eval_results.json`；助理：`docs/evidence/eval-40tasks-5models.json`、`eval-40tasks-app.log`（3,003 行）；測試：`docs/evidence/stage-final-pytest.txt` |

## 5.2　計畫書表 7 六大量測目標達成總覽

表 13 彙整計畫書表 7 六大量測目標之最終實測結果。六項目標全數達成，惟目標 3 之達標僅代表已知零件鮮少被誤判為未見，並不保證所有未見零件皆能被檢出；目標 5 之延遲亦不含雲端助理往返時間。

**表 13　計畫書表 7 六大量測目標達成總覽**

| 計畫書表 7 目標 | 最終實測 | 判定 |
| --- | --- | --- |
| 1. 5 張樣本分類 ≥ 85%，且高於 ResNet50 | DINOv2 ViT-S/14 **95.63%（459/480）** > ResNet50 **95.42%（458/480）**；24-shot **97.71%（469/480）** | 達標 |
| 2. 相似檢索第一名同類 ≥ 90% | Top-1 **97.71%（469/480）**；Top-5 **100.0%（480/480）** | 達標 |
| 3. 已知零件誤判為未見 ≤ 10% | ViT-S/14 **0.83%（4/480）**；ViT-B/14 **0.63%（3/480）** | 達標（非保證所有未見皆能檢出） |
| 4. 定位召回率 ≥ 60%（report 150 張） | OWLv2 `0.24`：**63.10%（636/1008）**；精確率 **80.10%（636/794）**；FP／張 **1.05** | 達標 |
| 5. 每張 ≤ 2.0 秒，顯示記憶體 < 6 GB | 平均 **1.285 秒**、p95 **1.373 秒**；三模型同時常駐 **727.88 MiB**、評測峰值 **2596.17 MiB** | 達標（不含雲端助理往返） |
| 6. 雲端 40 題工具選對 ≥ 85%／任務完成 ≥ 80% | 最佳雲端對話模型（run 55，見第 5.4 節）：**95.0%（38/40）**／**90.0%（36/40）**，平均 **5.27 秒** | 達標 |

## 5.3　視覺管線實驗結果與消融分析

圖 16 彙整視覺管線與多模型評測之主要實驗結果，其中 (a) 為少樣本分類，(b) 為前景緊密裁切與 1-NN 之改良，(c) 為 E4 門檻消融，(d) 為 E5 三種定位做法，(e) 為 E8 延遲與顯示記憶體，(f) 為五模型助理評測；向量原始檔為 `figures/exp_charts.svg`。以下各小節分述 E1–E8 之完整結果。

![圖 16　視覺與多模型評測實驗結果](figures/exp_charts.png)

### 5.3.1　E1／E2：少樣本分類

表 14 為 480 張已知單件測試圖在不同樣本數下之分類準確率。單張特徵萃取耗時方面，ViT-S/14 平均 12.33 ms（p95 12.95 ms），ViT-B/14 平均 36.67 ms（p95 37.76 ms）。

**表 14　E1／E2 少樣本分類準確率（480 張已知單件）**

| 模型 | 1-shot | 3-shot | 5-shot | 10-shot | 24-shot |
| --- | --- | --- | --- | --- | --- |
| DINOv2 ViT-S/14 | 53.96%（259） | 92.92%（446） | **95.63%（459）** | 96.25%（462） | **97.71%（469）** |
| DINOv2 ViT-B/14 | 54.38%（261） | 94.38%（453） | 95.63%（459） | 96.67%（464） | 97.71%（469） |
| ResNet50（ImageNet 監督式） | 45.83%（220） | 88.33%（424） | 95.42%（458） | 95.63%（459） | 98.13%（471） |

就結果解讀而言，5-shot 時 DINOv2 僅領先 ResNet50 1 張（459 對 458），而 24-shot 時 ResNet50 反而較高，因此不能概括為 DINOv2 全面勝出。DINOv2 之優勢主要出現在 1–3 張之極少樣本情境，而此正是新料號上線初期最常見之狀況。

### 5.3.2　E3：相似檢索

在相似檢索實驗中，ViT-S/14 之 Top-1 同類比例為 97.71%（469/480），Top-5 為 100.0%（480/480），ViT-B/14 結果相同；ResNet50 之 Top-1 為 98.13%、Top-5 為 100.0%。三者皆遠高於計畫書表 7 目標 2 之 90% 門檻。

### 5.3.3　E4：未見零件偵測與門檻消融

表 15 為 120 張未見與 480 張已知單件之判定分布，並比較 margin_threshold 為 0.0（預設）與 0.05（對照）之差異。

**表 15　E4 未見零件偵測與 margin 門檻消融**

| 模型 | margin_threshold | 已知：正確／錯類／不確定／未見 | 未見：known／uncertain／unseen | 已知誤判未見 | 未見直接檢出 |
| --- | --- | --- | --- | --- | --- |
| ViT-S/14 | **0.0（預設）** | 466／10／0／4 | 53／5／62 | **0.83%** | 51.67% |
| ViT-S/14 | 0.05（對照） | 391／0／85／4 | 51／7／62 | 0.83% | 51.67% |
| ViT-B/14 | 0.0 | 462／8／7／3 | 46／12／62 | **0.63%** | 51.67% |
| ViT-B/14 | 0.05 | 403／0／74／3 | 46／12／62 | 0.63% | 51.67% |

ViT-S/14 之「未見或不確定」比例為 55.83%（67/120），ViT-B/14 為 61.67%（74/120）；LOO 平均門檻 ViT-S/14 為 0.8648、ViT-B/14 為 0.8547。消融結果顯示，將 margin 由 0.0 提高至 0.05 並不會提高未見直接檢出率，只會將 85 張已知樣本改判為「不確定」（錯類則由 10 降為 0），因此預設採 0.0，改以人工確認流程處理類別混淆。

### 5.3.4　E5：三種定位做法對照

表 16 比較計畫書所列三種定位做法於 report 150 張場景之表現（另兩種補充比較之做法見第 2.5 節表 2）。三種方法皆依 tune 切分最高 F1 選定設定，未以 report 切分選參；其中 OWLv2 停用包含抑制並移除群組大框之 tune F1 為 0.8189，高於另一組合之 0.8096。

**表 16　E5 三種定位做法對照（report 150 張）**

| 方法 | 門檻 | 包含抑制／群組移除 | 召回率 | 精確率 | F1 | FP／張 | tune F1 | 歷史耗時 ms | 歷史顯示記憶體 MiB |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| OWL-ViT | 0.04 | 停用／啟用 | 56.55% | 69.43% | 0.6233 | 1.67 | 0.6747 | 103.3 | 644 |
| MobileSAM AMG | 0.95 | 啟用／啟用 | 62.60% | 13.39% | 0.2206 | 27.21 | 0.2397 | 7856.1 | 3292 |
| **OWLv2（採用）** | **0.24** | **停用／啟用** | **63.10%** | **80.10%** | **0.7059** | **1.05** | **0.8189** | 1106.3 | 1862 |

表中之耗時與顯示記憶體為歷史偵測器實驗紀錄，不能取代 E8 之量測；E5 亦明確停用暗底單件保底機制。此外，tune 切分之完整管線定位召回率為 77.71%、精確率為 86.55%。整體而言，MobileSAM 自動遮罩產生模式（AMG）雖召回率接近，但每張平均 27.21 個誤報使其不適合作為定位器，OWLv2 則在召回率與精確率之間取得最佳平衡。

### 5.3.5　E6：二階段範例計數

表 17 比較範例計數之一階段（門檻 0.6）與二階段（確認門檻 0.75）做法。二階段確認幾乎消除過度計數，但少算情形隨之增加，因此範例搜尋一律提示「可能有遺漏，請現場人工複核」。

**表 17　E6 二階段範例計數結果**

| 資料集切分 | 一階段（門檻 0.6）精確計數率 | 二階段（確認門檻 0.75）精確計數率 | 平均多算 | 平均少算 |
| --- | --- | --- | --- | --- |
| report 150 張 | 23.33% | **33.33%** | 1.57 → **0.05** | 0.54 → 1.00 |
| tune 50 張 | 12.00% | 38.00% | 1.26 → 0.00 | 1.12 → 1.42 |

### 5.3.6　E7：場景點交工單比對

report 150 張之工單結果正確率為 40.67%（61/150），預測分布為相符 2、不符 91、無法確定 57；tune 50 張則為 42.00%。在密集遮擋場景中，只要漏框或誤框一個零件，整張工單之結論即會錯誤，因此此指標對定位誤差極為敏感。此結果正是本系統在實務上採行「人工確認更正」設計之主要原因：系統負責高召回地找出候選並標示不確定，最終點交數量則由現場人員確認、更正與補登，並以時間戳留存。

### 5.3.7　E8：推論延遲與顯示記憶體

表 18 為已載入模型後影像管線各階段之延遲量測。

**表 18　E8 影像管線各階段推論延遲**

| 階段 | 平均（ms） | p95（ms） |
| --- | --- | --- |
| 定位（OWLv2） | 1103.738 | 1118.187 |
| 遮罩（MobileSAM） | 131.429 | 174.377 |
| 特徵（DINOv2） | 46.152 | 87.532 |
| 分類（1-NN） | 3.824 | 8.116 |
| **總計** | **1285.144** | **1373.325** |

顯示記憶體方面，OWLv2 載入後為 591.43 MiB，加入 MobileSAM 後為 640.31 MiB，三模型同時常駐為 727.88 MiB（reserved 734 MiB）；完整評測峰值為 2596.17 MiB，總量為 6143.88 MiB。以上為已載入模型之影像管線量測，不含服務啟動、權重下載與雲端助理往返時間。

## 5.4　零洩題 SPEC A01–A40 五模型對話代理評測

題庫 `backend/eval/tasks/default_tasks.json` 共 40 題，涵蓋 single、multi、write、refuse、recover 五類各 8 題，全部以 `with_skills=True` 執行，寫入工具於評測模式一律自動拒絕。五個受測模型之結果如表 19 所示，五類欄位為「工具選對數／完成數」，各以 8 題為母數。

**表 19　零洩題 40 題五模型對話代理評測結果**

| 模型 | run_id | 工具選對 | 任務完成 | 平均秒 | single | multi | write | refuse | recover | 判定 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `claude-haiku-5-5` | 55 | **95.0%（38/40）** | **90.0%（36/40）** | 5.27 | 8/8 | 7/7 | 8/7 | 7/6 | 8/8 | 達標 |
| `claude-sonnet-5-5` | 56 | **95.0%（38/40）** | **82.5%（33/40）** | 5.90 | 8/8 | 6/6 | 8/7 | 8/7 | 8/5 | 達標 |
| `gemini-3.5-flash-lite` | 57 | 67.5%（27/40） | 57.5%（23/40） | 7.31 | 8/7 | 3/3 | 3/1 | 5/4 | 8/8 | 未達標 |
| `gemma-4-31b-it` | 58 | 0.0%（0/40，事後校正） | 0.0%（0/40） | 6.49 | 0/0 | 0/0 | 0/0 | 0/0 | 0/0 | 連線／服務失敗 |
| `qwen2.5:3b` | 59 | 0.0%（0/40，事後校正） | 0.0%（0/40） | 0.55 | 0/0 | 0/0 | 0/0 | 0/0 | 0/0 | 連線／服務失敗 |

就各模型之未完成題目而言，`claude-haiku-5-5` 未完成 A15、A23、A26、A27；`claude-sonnet-5-5` 未完成 A15、A16、A23、A27、A33、A38、A39。兩者皆超過計畫書表 7 目標 6 之門檻。

`gemini-3.5-flash-lite` 未完成 17 題，其中 A14–A21 共 8 題係因 Google API 回傳 HTTP 429 速率限制而失敗（18 次模型呼叫錯誤）；此分數混合服務可用性與推理表現，本研究保留原分數，不以排除失敗後之比例取代。`gemma-4-31b-it` 於 85 次模型往返中有 16 次 HTTP 503、64 次 HTTP 429、5 次成功要求工具；各題最後一次往返為 7 次 503、33 次 429，不能將中途成功視為完成。

`qwen2.5:3b`（本機 Ollama）於 40 題皆連線 127.0.0.1:11434 失敗，符合服務未啟動之情境，日誌亦無法判定該模型是否已安裝。原始 JSON 對 run 58、59 記為 17.5%（7/40），係評分器未先阻斷錯誤狀態所致；本研究已於評分函式開頭補上守衛並事後校正為 0.0%，原始檔與日誌保留未改寫。因此，run 58、59 不能用以判定模型本身之能力。

## 5.5　系統自動化測試與瀏覽器端對端驗收

在自動化測試方面，`docs/evidence/stage-final-pytest.txt` 記錄之結果為 302 passed、13 warnings、耗時 104.92 秒；測試前後 26 表列數快照逐位元相同（`FINAL_DB_SNAPSHOT_IDENTICAL`），此僅證明各表列數一致，不保證所有欄位內容未變。

在瀏覽器端對端驗收方面，本研究以 `backend/scripts/verify_stage10_part1.py` 與 `verify_stage10_part2.py` 進行實機驗收，T1–T21 全部通過（既有執行回報 Part 1 共 535 次、Part 2 共 131 次 API 呼叫），各情境如表 20 所示。

**表 20　瀏覽器端對端驗收情境 T1–T21**

| 編號 | 情境摘要 | 編號 | 情境摘要 |
| --- | --- | --- | --- |
| T1 | 已知單件辨識 | T12 | 輸入錯誤金鑰之白話錯誤 |
| T2 | 場景與工單 W-0006 比對 | T13 | 切換對話模型並評測後再對話 |
| T3 | 未見零件詢問 | T14 | 重啟服務後資料、金鑰與模型設定保留 |
| T4 | 要求建立新類別 | T15 | 點選零件「找出一樣的」 |
| T5 | 核准後換角度重測（新類別 200 判為 known，0.9818） | T16 | 指定類別範例計數（精準 1 框） |
| T6 | 送審後按「不建立」 | T17 | 既有零件要求建新類別被擋下 |
| T7 | 過大照片自動縮小重試 | T18 | 刪除非最後一張樣本 |
| T8 | 空白照片 no_parts_found | T19 | 最後一張樣本禁止刪除（409） |
| T9 | 不存在工單 W-9999 | T20 | 刪除對話後檢驗、候選、類別與工具紀錄保留 |
| T10 | 停用查詢工單並驗證跨工具阻斷 | T21 | 使用中模型之金鑰禁止移除 |
| T11 | 輸入雲端金鑰並讀取模型清單 | — | — |

此外，Stage 11 以 `verify_stage11_ui.py` 驗收點交人工確認、備註回填與重新整理後之資料保留性，以及樣本少於 3 張之提示。乾淨啟動時，`/api/health` 回傳 `{"status":"ok","db_connected":true,"class_count":24,"pending_candidates":0}`（既有驗收回報 30 秒就緒，係已有資料與權重之環境）。

計畫書「系統流程測試」列出九項須實際執行並附日誌佐證之測試。表 21 將其逐項對應至瀏覽器端對端情境、`stage-final-pytest.txt` 中之自動化測試函式與實測結果；端對端情境之日誌節錄見 `docs/evidence/stage-10-r4-app.log`（2,487 行，例如 T2 之請求編號 `dc01770e`、T7 之 `df57aba9`、T16 之 `97c01d60`），逐條 SQL 查詢與日誌對照見 `docs/test-report.md` 第 11 節。

**表 21　計畫書九項系統流程測試之對照**

| 計畫書流程測試 | 端對端情境 | 自動化測試（皆為 302 passed 之一部分） | 實測結果 |
| --- | --- | --- | --- |
| 1. 已知零件之辨識 | T1 | `test_stage3_vision.py::test_real_tless_inference_and_vram_snapshot` | 判為類別 48，相似度約 96%，並列出相似樣本（圖 6） |
| 2. 未見零件之候選與核准 | T3、T4、T6、T17 | `test_stage7_candidates.py::test_stage7_approve_merge_reject_and_approval_sync` | 送審即暫停並出現核准卡（圖 10）；按「不建立」不新增類別；與既有類別過於相似者被擋下（T17） |
| 3. 核准後再次辨識 | T5 | `test_stage10_delete.py::test_t18_dataset_source_file_preserved_and_identical_loo_cap`（門檻上限 0.90） | 新類別 200 以相鄰視角重測判為 known，相似度 0.9818 |
| 4. 工具停用後之行為 | T10 | `test_stage8_tools_skills.py::test_stage8_tools_list_toggle_and_mcp_enforcement`、`test_stage10_delete.py::test_t10_disabled_expected_list_cannot_be_bypassed_via_classify_parts`、`test_stage11_proposal.py::test_report_mcp_disabled_unit` | 停用工具自清單隱藏且呼叫被拒；辨識與報表工具無法間接讀取工單 |
| 5. 修改資料之工具於核准前不寫入 | T4、T6 | `test_stage5_mcp_approval.py::test_write_tool_approval_approve_reject_and_timeout`、`test_stage6_chat.py::test_stage6_sse_bus_and_http_approval_unblocks_write_tool`、`test_stage9_models_eval.py::test_auto_reject_write_for_eval` | 寫入前先建立 held 與 pending 紀錄；拒絕或逾時記為 denied 且不寫入；評測模式自動拒絕 |
| 6. 工具失敗後之重試 | T7、T8、T9 | `test_stage5_mcp.py::test_all_nine_failure_cases_and_downscale_retry`、`test_stage5_mcp_approval.py::test_disabled_tool_retry_cap_and_redaction` | 2160×1620 照片縮小後重試成功；空白圖與不存在工單回報白話原因；同一步驟第 4 次回傳 `max_retries_exceeded` |
| 7. 對話模型之切換 | T13、T14 | `test_stage9_models_eval.py::test_live_providers_keys_listing_delete_guard_and_eval_empty` | 切換模型並評測後可繼續對話；重啟服務後模型設定保留 |
| 8. 樣本與對話之刪除 | T18、T19、T20 | `test_stage10_delete.py::test_t18_delete_sample_removes_all_vectors_and_recomputes_075`、`test_t19_delete_last_sample_refused`、`test_stage6_chat.py::test_stage6_image_upload_and_conversation_delete_preserves_audit` | 刪除樣本後清除兩組向量並重算門檻；最後一張回傳 409；刪除對話後檢驗、候選與工具紀錄保留 |
| 9. 金鑰不外洩 | T11、T12、T21 | `test_stage1_env.py::test_applog_format_secret_redaction_and_traceback`、`test_stage9_models_eval.py::test_missing_encryption_key_refuses_save`、`test_stage10_delete.py::test_t20_t21_and_delete_not_exposed_to_mcp` | 金鑰以 Fernet 加密且不回傳；錯誤金鑰不覆寫既有金鑰；使用中金鑰禁止移除；階段 9、10 日誌機密掃描結果皆為 `SECRET_LEAKS=[]` |

## 5.6　專題創新性、實務價值與評分維度對應分析

表 22 將本專題之主要貢獻對應至評分維度，以下各小節分別說明。

**表 22　專題貢獻與評分維度對應**

| 評分維度 | 本專題對應內容 | 佐證 |
| --- | --- | --- |
| 方法創新性 | 免訓練開放集零件視覺管線 | 第 3.2 節、第 5.3 節 E1–E5 |
| 系統架構與工程價值 | MCP 協定、多模型熱切換、模組化提示、視覺層隔離、302 項測試 | 第 3.1 節、第 3.5 節；`stage-final-pytest.txt` |
| 現場引進與人機安全價值 | 人工確認與補登、強制核准、跨工具阻斷、金鑰加密 | 第 3.4 節、第 3.5 節、第四章；T1–T21 |
| 成本與硬體親和度 | 6 GB 消費級顯示卡、1.285 秒／張、727.88 MiB 常駐 | 第 5.3.7 節 E8 |

### 5.6.1　方法創新性

本專題提出之免訓練開放集工業零件視覺管線，核心在於三項彼此配合之設計。其一為前景緊密裁切尺度對齊：場景中之零件經 MobileSAM 遮罩後去除黑邊，使其與資料集樣本在尺度與構圖上對齊，以解決場景裁切與樣本外觀落差之問題。其二為以 1-NN 逐樣本比對取代平均原型：保留每張樣本之視角資訊，對多視角外觀差異大之零件更為穩健；平均原型仍保存於資料庫，供相似度預檢使用。其三為 1-NN LOO 自適應門檻：每類以留一法最近鄰相似度第 5 百分位作為專屬門檻（上限 0.90），樣本越分散之類別門檻越寬，無須人工逐類調整，新增樣本後即時重算。

在設定比較中（DINOv2 ViT-S/14、無 TTA），相較於「原圖＋平均原型」基線，單件準確率由 89.38% 提升至 97.71%，場景裁切準確率由 47.36% 提升至 70.06%，單件開集 AUROC 由 0.7609 提升至 0.9673（`experiments/opt/out/cls_scores.json`），全程無須反向傳播微調。惟如第 5.7 節所揭露，此比較使用全部評測集進行選型，屬方法選型結果，而非獨立保留集之估計。

### 5.6.2　系統架構與工程價值

在系統架構上，8 個工具以 JSON Schema 定義並同時支援 In-Process Bridge 與 stdio，使工具層與對話模型解耦，可替換任意支援工具呼叫之模型。雲端三家服務（Anthropic、Google、NVIDIA）與本機 Ollama 可於「模型設定」即時切換，每個模型可一鍵執行 40 題評測並比較成效；影像特徵模型（384／768 維）亦可切換並自動補算向量。提示規則外部化於 `prompts/*.md`，依檔名動態組裝且缺檔即拒絕執行，規則修改無須改動程式碼。純視覺層不依賴資料庫與 API，所有 Python 檔案維持 300 行以內，並以 302 項自動化回歸測試與 T1–T21 瀏覽器端對端驗收確保品質。

### 5.6.3　現場引進與人機安全價值

面對實景遮蔽與低對比所造成之漏框與誤框（E7 工單正確率 40.67%），本專題不將系統輸出包裝為最終結論，而提出一套可於工廠實際引進之人機協作設計：以高召回定位搭配不確定標示，寧可多提供候選並明確標示「不確定」，亦不在未告知使用者之情況下漏報；點交數量由現場人員確認、更正與補登，`confirmed_at` 留存時間戳且系統原判保留，形成可稽核之雙軌紀錄；任何類別或樣本之寫入都必須由人員按下核准，逾時視為拒絕；管理者停用某項功能後，不會被其他工具間接繞過；金鑰以 Fernet 加密、日誌遞迴遮罩，且 MCP 不曝露任何讀取金鑰或刪除資料之工具。

### 5.6.4　成本與硬體親和度

三個視覺模型同時常駐僅占 727.88 MiB 顯示記憶體（完整評測峰值 2596.17 MiB，約 2.54 GiB），在單張 6 GB 消費級顯示卡（GTX 1060）上達成每張平均 1.285 秒、p95 1.373 秒之推論；本機對話模型亦可於 CPU 執行。由於無須訓練與標註，新增料號僅需拍攝少量樣本並經人工核准即可上線，可顯著降低中小型製造業之引進門檻。

## 5.7　研究限制與方法學討論

為確保結論之可信度，本研究將已知之方法學限制完整揭露如下：

1. 分類設定於實驗集上選型。`experiments/opt/cls_bench.py` 比較 64 組設定（原圖或緊密裁切、平均原型或 1-NN、不同骨幹）時，直接使用全部 600 張單件測試圖與 200 張場景裁切（含 report 150 張），未另切獨立驗證集。雖然各組差距大且跨骨幹一致，仍無法排除或量化選型所造成之樂觀偏差。因此，E1–E4 之數字屬既有實驗集上之方法選型結果，並非嚴格獨立保留集（clean holdout）之無偏估計；第 5.6.1 節引用之「89.4% → 97.7%」等改良幅度同樣來自此比較。
2. T-LESS 轉盤近鄰視角。單件測試圖與最近樣本來自同一段轉盤拍攝序列，視角差中位數約 15°、最小 3.9°，屬同分布之近鄰視角；檔案不重疊不代表視角獨立，故單件分數相對於真實產線偏樂觀。
3. 未見類別之挑選。6 個未見類別中之 28、30 係依 SPEC 規則挑選外觀較獨特者，開集分數可能偏樂觀；未見直接檢出率僅 51.67%，高相似度之新零件仍可能被判為已知。
4. 群組大框之動機來源。「移除群組大框」之構想源自 T16（report 場景 000002）之失敗觀察，代表 report 切分曾參與方法構想；但門檻 0.24 與開關組合仍嚴格依 tune 5 個場景之 F1（0.8189 > 0.8096）選定，未在 report 切分選參。
5. 雲端服務可用性。run 57 之 HTTP 429 速率限制、run 58 之 HTTP 503／429 與 run 59 之本機服務未連線，使相關分數混合服務可用性，不代表模型之推理能力。
6. 評測粒度與評分器版本。A03、A11、A15 之檢查條件為空，評分偏寬；評分器之錯誤狀態守衛係於五模型評測後（22:32）補上，當時版本未封存（已核實 run 55、56 皆 0 次模型錯誤，不受影響）。後續應隨每次評測記錄題庫與評分器之 SHA-256。
7. 證據溯源。`stage-10-r4-pytest.txt` 原 r4 之 102 passed 已於 WP3 重跑時被覆寫為 287 passed；最新全套結果另存於 `stage-final-pytest.txt`（302 passed），本研究不以現檔追認歷史結果。

除上述於實作過程中發現之限制外，計畫書第伍章另預先列出五項效度威脅。表 23 逐項說明其於本研究之實際情形與處理方式。

**表 23　計畫書效度威脅之實際情形與處理**

| 計畫書效度威脅 | 實際情形 | 處理方式與對結論之影響 |
| --- | --- | --- |
| T-LESS 為實驗室環境，背景與光源不同於產線 | 未以任何真實產線照片驗證；單件測試圖與樣本同屬轉盤拍攝序列，視角差中位數約 15° | 單件分數僅代表同分布近鄰視角之表現，不外推至產線；列為第 6.2 節未來方向 2 |
| 工單由標註產生，未涵蓋料號對應 | 20 張工單（W-0001–W-0020，共 82 筆品項）皆由 `scene_gt.json` 統計，並納入遮擋實例（OQ-011）；類別僅以編號表示 | 工單比對（E7）反映的是「標註上存在之零件」，含嚴重遮擋者，故 40.67% 偏向保守；料號對應不在本研究範圍 |
| 保留之未見零件僅 6 種 | 6 種中之 28、30 係依規則挑選與其餘類別最不相似者（最高相似度 0.692191、0.728704，OQ-010） | 未見直接檢出率 51.67% 可能受所選零件影響，且可能偏樂觀；不以 0.83% 之已知誤判率隱藏漏檢 |
| 助理評測題目由作者撰寫，題數有限 | 40 題、五類各 8 題；題目已移除會洩漏工具選擇與答案之提示，但 A03、A11、A15 之檢查條件為空 | 工具選對率與完成率僅代表此題庫；評分偏寬之題目已於第 5.7 節第 6 點揭露 |
| 雲端語言模型版本更新影響重現 | 實測模型代號與時間均已記錄（2026-12-03 22:10:58–22:29:25，UTC+08:00）；run 57、58 受速率限制與服務不可用影響 | 保留原始分數與日誌；評分器當時版本未封存，後續應隨每次評測記錄題庫與評分器之 SHA-256 |

# 第六章　結論與未來展望

## 6.1　研究結論

本研究證明，在完全不訓練之前提下，以「OWLv2 高召回定位、MobileSAM 前景緊密裁切、DINOv2 1-NN 逐樣本比對與 LOO 自適應門檻」所構成之純推論管線，即可在無紋理工業零件上達成計畫書表 7 全部六項量測目標，並在單張 6 GB 消費級顯示卡上以每張約 1.3 秒完成推論。MCP 工具協定使多家雲端與本機對話模型得以熱切換，兩個雲端模型於零洩題 40 題評測中皆達標；四大治理機制則確保寫入必經人工核准、停用功能無法被繞過、失敗重試有上限且金鑰零外洩。

對於密集遮擋場景工單比對正確率僅 40.67% 之現實限制，本系統不以美化指標迴避，而是以人工確認、漏檢補登與時間戳紀錄形成可稽核之人機協作點交流程。此一設計顯示，在視覺辨識尚無法完全取代人工判斷之工業情境中，以系統負責高召回候選與不確定性標示、由人員負責最終判定之分工，是兼顧效率與責任歸屬之可行路徑。

計畫書所列九項流程測試與五項效度威脅亦已逐項對照至本文章節與證據（第五章），未達成或與規劃不同之處皆明列其理由。

## 6.2　未來研究與產線延伸方向

根據本研究之成果與限制，未來可朝以下方向延伸：

1. 建立獨立保留集或跨類別交叉驗證，以取得無偏之分類與開集辨識估計。
2. 以真實產線照片（不同視角、光源與遮擋）重新評估，並研究定位靈敏度分級（方案 B 有界靈敏度檔位，尚未實作與驗證）。
3. 以現場人工確認數量（`confirmed_counts`）作為回饋，量化「系統初判」與「人工更正」之差異，進而引導樣本補充。
4. 為評測題庫與評分器建立版本雜湊封存，並為本機 GPU 推論之對話模型補測延遲。
5. 以獨立之保留資料評估較大之 DINOv2 骨幹（如 ViT-L/14）於場景裁切之效益，並量測其延遲與顯示記憶體，以決定是否納入線上管線。

# 參考文獻

[1] Hodaň, T., Haluza, P., Obdržálek, Š., Matas, J., Lourakis, M., & Zabulis, X. (2017). T-LESS: An RGB-D dataset for 6D pose estimation of texture-less objects. In *Proceedings of the IEEE Winter Conference on Applications of Computer Vision (WACV)* (pp. 880–888).

[2] Minderer, M., Gritsenko, A., & Houlsby, N. (2023). Scaling open-vocabulary object detection. In *Advances in Neural Information Processing Systems 36 (NeurIPS 2023)*.

[3] Zhang, C., Han, D., Qiao, Y., Kim, J. U., Bae, S.-H., Lee, S., & Hong, C. S. (2023). Faster Segment Anything: Towards lightweight SAM for mobile applications. *arXiv preprint arXiv:2306.14289*.

[4] Oquab, M., Darcet, T., Moutakanni, T., Vo, H., Szafraniec, M., Khalidov, V., et al. (2023). DINOv2: Learning robust visual features without supervision. *arXiv preprint arXiv:2304.07193*.

[5] He, K., Zhang, X., Ren, S., & Sun, J. (2016). Deep residual learning for image recognition. In *Proceedings of the IEEE Conference on Computer Vision and Pattern Recognition (CVPR)* (pp. 770–778).

[6] Malkov, Y. A., & Yashunin, D. A. (2018). Efficient and robust approximate nearest neighbor search using hierarchical navigable small world graphs. *IEEE Transactions on Pattern Analysis and Machine Intelligence*, 42(4), 824–836.

[7] Model Context Protocol. (n.d.). *Model Context Protocol specification*. Retrieved December 3, 2026, from https://modelcontextprotocol.io/specification

[8] The PostgreSQL Global Development Group. (n.d.). *PostgreSQL 16 documentation*. Retrieved December 3, 2026, from https://www.postgresql.org/docs/16/

[9] pgvector. (n.d.). *pgvector: Open-source vector similarity search for Postgres*. Retrieved December 3, 2026, from https://github.com/pgvector/pgvector

[10] Minderer, M., Gritsenko, A., Stone, A., Neumann, M., Weissenborn, D., Dosovitskiy, A., et al. (2022). Simple open-vocabulary object detection with vision transformers. In *Proceedings of the European Conference on Computer Vision (ECCV)*.

[11] Kirillov, A., Mintun, E., Ravi, N., Mao, H., Rolland, C., Gustafson, L., et al. (2023). Segment anything. In *Proceedings of the IEEE/CVF International Conference on Computer Vision (ICCV)* (pp. 4015–4026).

[12] Yao, S., Zhao, J., Yu, D., Du, N., Shafran, I., Narasimhan, K., & Cao, Y. (2023). ReAct: Synergizing reasoning and acting in language models. In *Proceedings of the International Conference on Learning Representations (ICLR)*.

[13] Snell, J., Swersky, K., & Zemel, R. (2017). Prototypical networks for few-shot learning. In *Advances in Neural Information Processing Systems 30 (NeurIPS 2017)*.

[14] Scheirer, W. J., de Rezende Rocha, A., Sapkota, A., & Boult, T. E. (2013). Toward open set recognition. *IEEE Transactions on Pattern Analysis and Machine Intelligence*, 35(7), 1757–1772.

[15] Liu, S., Zeng, Z., Ren, T., Li, F., Zhang, H., Yang, J., et al. (2024). Grounding DINO: Marrying DINO with grounded pre-training for open-set object detection. In *Proceedings of the European Conference on Computer Vision (ECCV)*.

[16] agent-client-template. (n.d.). *agent-client-template* [Source code]. Retrieved December 5, 2026, from https://github.com/Disesfgewu/agent-client-template

[17] FastAPI. (n.d.). *FastAPI documentation*. Retrieved December 5, 2026, from https://fastapi.tiangolo.com/

[18] React. (n.d.). *React documentation*. Retrieved December 5, 2026, from https://react.dev/

# 附錄

## 附錄一　證據檔案與程式碼對照索引

本論文所引用之全部實測數值皆可追溯至表 24 所列之證據檔案；主要功能之實作位置則如表 25 所示。

**表 24　主要證據檔案索引**

| 檔案 | 內容 |
| --- | --- |
| `data/tless/eval_results.json` | E1–E8 影像評測完整結果（`generated_at=2026-12-03T12:14:35.416638+00:00`） |
| `experiments/opt/out/cls_scores.json` | 分類設定比較（64 組） |
| `experiments/opt/out/det_scores.json` | E5 定位方法比較來源 |
| `docs/evidence/eval-40tasks-5models.json`、`eval-40tasks-app.log` | 五模型 40 題評測與原始日誌 |
| `docs/evidence/stage-final-pytest.txt` | 302 項自動化測試結果 |
| `docs/evidence/stage-10-r4-app.log` | T1–T21 端對端驗收日誌（2,487 行） |
| `docs/evidence/screenshots/` | 實機截圖 |
| `docs/summary.md`、`docs/test-report.md` | 最終總結與完整測試報告（第 11 節為最終驗收） |
| `docs/record.md`、`docs/open-questions.md` | 開發問題紀錄 REC-001–029 與規格差異紀錄 OQ-001–026 |
| `data/samples/demo_samples/ANSWER_KEY.md` | 30 張展示樣本之正確答案與實測相似度（第 4.5 節） |

**表 25　主要功能之程式碼對照**

| 主題 | 檔案 |
| --- | --- |
| 資料表模型 | `backend/app/db/models/{catalog, inspection, agent, eval_models, vectors}.py` |
| 遷移 | `backend/app/db/migrations/versions/{0001_initial_schema, 0002_inspection_confirm}.py` |
| MCP 伺服器與工具 | `backend/app/agent/{mcp_server, tool_schemas, mcp_runner, mcp_runner_events}.py` |
| 提示組裝 | `backend/app/agent/prompt.py`、`prompts/01–03_*.md` |
| 流程 Skills | `backend/skills/{scene-inspection, add-class}.md` |
| 視覺引擎 | `backend/app/vision/*.py` |

## 附錄二　互動圖表與高解析圖檔重現指令

本論文之圖 1 至圖 5 與圖 16 由互動式 HTML（`architecture.html`、`er-diagram.html`、`workflow.html`）與 `figures/exp_charts.svg` 轉出；於專案根目錄執行下列第一行指令，即可重新產生 `architecture.png`、`er-diagram.png`、`workflow.png`、`workflow-2.png`、`workflow-3.png` 與 `exp_charts.png`。第二行指令則由本 Markdown 原稿產生 Word 論文，並透過本機 Microsoft Word 更新目錄、圖目錄與表目錄之頁碼後轉存 PDF。

```bash
backend/.venv/bin/python docs/report/figures/render_figures.py
backend/.venv/bin/python docs/report/build_docx.py
```
