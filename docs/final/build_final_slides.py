"""產生期末發表簡報 docs/final/FINAL_PRESENTATION.pptx（約 15 分鐘、22 頁），內容與 FINAL_REPORT.md 一致。

沿用 docs/report/build_slides.py 的畫布、版型與 PPTX 輸出；新增使用背景、工單、實機展示與新功能頁。
執行（WSL）：backend/.venv/bin/python docs/final/build_final_slides.py [--png 輸出每頁預覽圖]
"""
from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "report"))

import build_slides as bs  # noqa: E402
from build_slides import ACCENT, H, INK, LINE, MUTED, MX, SOFT, W, WHITE, Canvas, footer, header, note  # noqa: E402

sys.path.insert(0, str(HERE))
from final_slides_extra import s_ai_collab, s_challenges, s_dataset, s_tech  # noqa: E402
from final_slides_story import s_future, s_scenario  # noqa: E402

SHOTS = HERE / "screenshots"
FIGS = HERE / "figures"
OUT = HERE / "FINAL_PRESENTATION.pptx"


def retitle(c: Canvas, kicker: str, title: str) -> None:
    """把沿用頁面的頁首（前兩個文字）換成本簡報的章節編號與標題。"""
    texts = [i for i, op in enumerate(c.ops) if op[0] == "text"][:2]
    for i, s in zip(texts, (kicker, title)):
        op = list(c.ops[i])
        op[5] = s
        c.ops[i] = tuple(op)


def two_shots(c: Canvas, items: list[tuple[Path, str]], top: float = 1.75, h: float = 4.35) -> None:
    iw = (W - 2 * MX - 0.45) / 2
    for i, (path, cap) in enumerate(items):
        x = MX + i * (iw + 0.45)
        c.image(path, x, top, iw, h, caption=cap)
        c.text(x, top + h + 0.1, iw, 0.38, cap, 13.5, INK, align="c")


def s_title(c: Canvas):
    c.rect(0, 0, 0.18, H, ACCENT)
    c.text(MX + 0.3, 1.7, 11, 0.4, "智慧加工系統（2026 秋季）期末專題", 16, ACCENT, True)
    c.text(MX + 0.3, 2.3, 11, 1.2, "零件檢驗助理", 54, INK, True)
    c.text(MX + 0.3, 3.55, 11.8, 0.8, "拍照、說一句話：清點一批零件，開成工單", 24, MUTED)
    c.line(MX + 0.3, 4.7, MX + 3.3, 4.7, INK, 2)
    c.text(MX + 0.3, 4.9, 8, 0.4, "P76154278　陳羿錦", 18, INK, True)
    c.text(MX + 0.3, 5.4, 8, 0.4, "指導教授：陳響亮教授", 14, MUTED)


def s_background(c: Canvas):
    header(c, "01　背景", "多樣少量生產：每批零件進來都要清點，並開工單記錄")
    steps = [("一批零件進來", "供應商交貨、產線退回\n或倉庫盤點"), ("清點", "這一批有哪些零件\n各幾個"),
             ("開立工單", "把清點結果記錄下來\n入庫、領料依此進行"), ("移交點交", "下一站拿工單\n核對實物")]
    bw, gap, y = 2.55, 0.42, 1.95
    for i, (a, d) in enumerate(steps):
        x = MX + i * (bw + gap)
        hi = i in (1, 2)
        c.rect(x, y, bw, 1.75, ACCENT if hi else WHITE, line=None if hi else INK)
        c.text(x + 0.25, y + 0.2, bw - 0.5, 0.5, a, 22, WHITE if hi else INK, True)
        c.text(x + 0.25, y + 0.8, bw - 0.5, 0.8, d, 13, WHITE if hi else MUTED)
        if i < 3:
            c.text(x + bw, y + 0.6, gap, 0.5, "→", 22, MUTED, align="c")
    pains = [("外觀相近", "單色、無印字的工業零件，相近料號難分辨"), ("新料號不斷加入", "隨換線增加，新進人員要時間熟悉"),
             ("難以追查", "清點結果多半紙本或口頭交接，事後查不到")]
    cw = (W - 2 * MX - 0.8) / 3
    for i, (a, b) in enumerate(pains):
        x = MX + i * (cw + 0.4)
        c.line(x, 4.15, x + cw, 4.15, INK, 2)
        c.text(x, 4.3, cw, 0.5, a, 20, INK, True)
        c.text(x, 4.85, cw, 0.8, b, 14, MUTED)
    c.rect(MX, 5.85, W - 2 * MX, 0.6, SOFT)
    c.text(MX + 0.3, 5.85, W - 2 * MX - 0.6, 0.6, "清點出錯的代價在後段：少記就停線補料，記錯料號就拆下重工。", 15, INK, True, valign="m")


def s_order(c: Canvas):
    header(c, "02　什麼是工單", "工單＝一批零件要有哪些類別、各幾個")
    c.text(MX, 1.8, 5.2, 0.35, "範例：工單 DEMO-05", 15, INK, True)
    rows = [("零件類別", "數量")] + [(f"類別 {k}", str(v)) for k, v in ((5, 1), (6, 1), (9, 3), (10, 1))]
    for i, (a, b) in enumerate(rows):
        y = 2.25 + i * 0.5
        c.rect(MX, y, 5.0, 0.5, SOFT if i == 0 else WHITE, line=LINE)
        c.text(MX + 0.2, y, 2.6, 0.5, a, 14, INK, i == 0, valign="m")
        c.text(MX + 2.8, y, 2.0, 0.5, b, 14, INK, i == 0, align="r", valign="m")
    c.text(MX, 4.85, 5.2, 0.9, "「類別」相當於料號；T-LESS 沒有料號名稱，\n系統以編號表示。實務工單的產品、交期等欄位\n與影像辨識無關，系統只存「類別 × 數量」。", 12, MUTED)
    x = MX + 5.8
    c.text(x, 1.8, 6, 0.35, "移交時拿工單比對，結果三種", 15, INK, True)
    for i, (a, b) in enumerate([("相符", "種類與數量都一致"), ("不符", "列出哪一類短少或多出幾個"),
                                ("無法確定", "有沒看過或不確定的零件，需人工判斷")]):
        y = 2.25 + i * 0.55
        c.text(x, y, 1.6, 0.5, a, 15, ACCENT, True, valign="m")
        c.text(x + 1.6, y, 4.6, 0.5, b, 13, MUTED, valign="m")
    c.text(x, 4.1, 6, 0.35, "工單的四種來源", 15, INK, True)
    for i, s in enumerate(["由一段對話中已確認的照片開立（主要流程）", "「工單」頁手動建立",
                           "上傳 CSV（工單編號, 類別編號, 數量）", "實驗用：T-LESS 20 個場景換算 W-0001～W-0020"]):
        c.text(x, 4.55 + i * 0.42, 6.3, 0.4, f"{i + 1}. {s}", 13, MUTED)


def s_pipeline(c: Canvas):
    bs.s_pipeline(c)
    retitle(c, "04　方法", "不訓練任何模型，四步推論就能辨識並找出沒看過的零件")


def s_architecture(c: Canvas):
    header(c, "05　架構", "六層分工：助理只能透過 9 個 MCP 工具碰到影像與資料")
    bs.blueprint(c, MX, 1.84, W - 2 * MX)


def s_demo_flow(c: Canvas):
    header(c, "06　展示｜清點與開立工單", "逐張辨識、人工確認，彙整成這批零件的工單；移交時再比對")
    two_shots(c, [(SHOTS / "20_chat_order_from_conversation.png", "彙整這次對話已確認的照片，開立工單"),
                  (SHOTS / "14_chat_order_confirmed.png", "移交時與工單 DEMO-01 比對：相符")])


def s_demo_progress(c: Canvas):
    header(c, "06　展示｜點交進度", "一批零件分次拍照點交，工單頁加總已確認的結果，列出還差哪些")
    two_shots(c, [(FIGS / "slide_orders_top.png", "工單清單：每張工單尚未點交、還差幾個或已到齊"),
                  (FIGS / "slide_order_progress.png", "DEMO-05：逐類列出已確認與還差的數量")])


def s_demo_scene(c: Canvas):
    header(c, "06　展示｜場景與新零件", "看不準的地方標出來；沒看過的零件要人核准才建類別")
    two_shots(c, [(SHOTS / "01_chat_scene_workorder.png", "W-0002 場景：類別 6 被誤判為 5，判為不符"),
                  (SHOTS / "03_chat_unseen_pending_approval.png", "未見零件送審：寫入先暫停，等人按核准")])


def s_demo_manage(c: Canvas):
    header(c, "06　展示｜工單與資料集", "工單可建立、修改、CSV 匯入；換產線就換資料集")
    two_shots(c, [(FIGS / "slide_order_editor.png", "工單頁：修改品項，或用 CSV 一次匯入"),
                  (SHOTS / "19_datasets.png", "資料集頁：zip 或伺服器資料夾匯入，切換使用中")])


def s_demo_report(c: Canvas):
    header(c, "06　展示｜PDF 報表", "主管拿到的是圖表加分析，不只是一張表格")
    for i, (f, cap) in enumerate([("fig_pdf_report_p1.png", "指標與 5 張圖表"),
                                  ("fig_pdf_report_p2.png", "對話模型撰寫的分析＋明細")]):
        x = MX + 0.6 + i * 3.6
        c.image(FIGS / f, x, 1.7, 3.3, 4.55, caption=cap)
        c.text(x, 6.3, 3.3, 0.35, cap, 13, INK, align="c")
    x = MX + 8.1
    for i, (a, b) in enumerate([("數字由系統算", "檢驗、結果、短少與確認率都從資料庫統計"),
                                ("文字由模型寫", "只能引用統計數字，標明撰寫模型"),
                                ("模型掛了也能下載", "改用規則產生的摘要")]):
        y = 2.0 + i * 1.3
        c.line(x, y, W - MX, y, INK, 2)
        c.text(x, y + 0.12, W - MX - x, 0.45, a, 17, INK, True)
        c.text(x, y + 0.6, W - MX - x, 0.6, b, 13, MUTED)


def s_demo_ask(c: Canvas):
    header(c, "06　展示｜問類別與工單", "問外觀，助理看樣本照片描述；問工單，用表格回答")
    two_shots(c, [(SHOTS / "02_chat_class_catalog.png", "易混淆組合與類別 1 的外觀描述"),
                  (SHOTS / "15_chat_orders_table.png", "「類別 9 在哪些工單裡」以表格列出")])


def s_kpis(c: Canvas):
    bs.s_kpis(c)
    retitle(c, "07　結果", "計畫書表 7 六項量測目標，全數達成")


def s_kshot(c: Canvas):
    bs.s_kshot(c)
    retitle(c, "07　結果｜E1 少樣本分類", "樣本越少，DINOv2 的優勢越明顯")


def s_agent(c: Canvas):
    bs.s_agent(c)
    retitle(c, "07　結果｜助理 40 題評測", "雲端 Claude 兩輪皆超過門檻，本機 3B 模型串不起多工具")


def s_human(c: Canvas):
    bs.s_human(c)
    retitle(c, "08　限制", "密集場景工單比對只有 40.67%，所以最後一步交給人")


def s_end(c: Canvas):
    c.rect(0, 0, 0.18, H, ACCENT)
    c.text(MX + 0.3, 1.4, 11, 0.4, "11　結論", 14, ACCENT, True)
    c.text(MX + 0.3, 1.85, 12, 1.0, "系統找候選、標出不確定，人來做決定", 34, INK, True)
    pts = ["完整流程：逐張辨識、人工確認、開立工單、移交比對、PDF 分析報表",
           "不訓練模型：新料號只要加入樣本；計畫書表 7 六項目標全部達成",
           "寫入要核准、點交要確認、每次工具呼叫都有紀錄",
           "未來：接上輸送帶依工單自動分揀；作業員只處理系統沒把握的零件"]
    for i, p in enumerate(pts):
        y = 3.2 + i * 0.7
        c.rect(MX + 0.3, y + 0.14, 0.12, 0.12, ACCENT)
        c.text(MX + 0.65, y, 11.8, 0.6, p, 17, INK)
    c.text(MX + 0.3, 6.15, 6, 0.8, "Q & A", 36, INK, True)


SLIDES = [s_title, s_scenario, s_background, s_order, s_dataset, s_pipeline, s_tech, s_architecture, s_demo_flow, s_demo_progress,
          s_demo_scene, s_demo_ask, s_demo_manage, s_demo_report, s_kpis, s_kshot, s_agent, s_human, s_challenges,
          s_ai_collab, s_future, s_end]

NOTES = {
    "s_dataset": "T-LESS 是 CMP 實驗室公開的工業零件資料集，30 種零件沒有顏色與紋理差異，和工廠單色、無印字的零件很像。我們取 24 種當已知類別、6 種保留當沒看過的新零件；20 個場景換算成 20 張工單。",
    "s_tech": "六項 AI 功能都是預訓練模型直接推論；右欄是程式所在的檔案，可以打開對照。定位器是比較三種做法後選 OWLv2，特徵選 DINOv2 是因為樣本很少時比 ResNet50 好。",
    "s_challenges": "挑幾個講：分不準是改成緊密裁切加逐樣本比對；密集場景還是只有四成，所以設計成人確認；分次拍照就做了點交進度。",
    "s_ai_collab": "我負責規格與驗收標準；實作交給程式代理，再由另一個模型唯讀審查、重跑測試。宣稱完成一定要附證據。",
    "s_title": "一句話：一批零件拍照、問一句，系統辨識分類，人確認後開成工單或歸到工單。",
    "s_scenario": "先講情境：倉庫有一箱混在一起、沒分類的零件，工單一張張進來，寫著要哪些類別、各幾個。人工要一個個拿起來認、再記住每張工單缺什麼，很容易拿錯。用這個系統，不用先碰零件，拍照就分類，助理告訴你該歸到哪張工單。",
    "s_future": "下一步是接上自動化物流：輸送帶上的零件逐一拍照辨識，系統依工單還差的類別，直接把零件分流到該工單的區域。作業員只處理系統沒把握的零件，在電腦前由助理輔助判定。前提是先用真實產線照片驗證。",
    "s_background": "使用情境：每批零件進來都要清點並開工單記錄，之後入庫、領料、移交都依這張工單；清點出錯在後段才付出代價。",
    "s_order": "工單記的是類別乘數量。可以事先由生產管理開立、寫明要哪些零件，也可以清點後由對話開立；比對結果分三種。",
    "s_pipeline": "四步都是推論，新增類別只要拍樣本並經人工核准。",
    "s_architecture": "助理不能直接碰資料庫，全部經過 9 個 MCP 工具；寫入工具先暫停等人核准。",
    "s_demo_flow": "左邊：同一段對話逐張辨識、確認，彙整開成工單；右邊：移交時拿工單比對。",
    "s_demo_progress": "沒指定工單的照片，也可以先看結果，再用照片下方的「歸到工單」選單算進還缺這些零件的工單。單張照片只看得到一部分，所以單張比對可能是不符；工單頁把和這張工單比對、且經人工確認的照片加總，同一張照片只算最後一次確認，直接列出還差哪些類別、各幾個。",
    "s_demo_scene": "場景照片會誤判外觀極近的零件，所以結果是建議；沒看過的零件只會送審，不會自己建類別。",
    "s_demo_ask": "類別外觀描述是讓對話模型看該類 4 張樣本照片產生；工單查詢可以依類別篩選。",
    "s_demo_manage": "工單可以手動建立、修改品項或用 CSV 一次匯入，有一列錯就整批不寫入；資料集頁可以換成其他產線的零件。",
    "s_demo_report": "數字都由系統統計，模型只負責寫分析，而且只能引用這些數字；沒有指定工單的檢驗另列一類。",
    "s_kpis": "六項目標都達成，但目標 3 只代表已知零件很少被誤判，不保證能抓到所有新零件（未見直接檢出 51.67%）。",
    "s_kshot": "優勢集中在新料號剛上線、樣本最少的時候；24 張時 ResNet50 反而較高。",
    "s_agent": "Claude 兩模型名次互換、分不出優劣；本機 3B 模型無法串接多個工具，只作對照。",
    "s_human": "這是設計取捨：視覺還不能取代人工時，系統做高召回，人負責最後數量。",
    "s_end": "謝謝，歡迎提問。",
}


def main() -> None:
    canvases, names = [], []
    for n, fn in enumerate(SLIDES, 1):
        c = Canvas()
        fn(c)
        if fn not in (s_title, s_end):
            footer(c, n, len(SLIDES))
        canvases.append(c)
        names.append(fn.__name__)
    bs.NOTES = NOTES  # to_pptx reads speaker notes from the module
    bs.to_pptx(canvases, names, OUT)
    print(f"已輸出 {OUT.name}（共 {len(SLIDES)} 頁）")
    if "--png" in sys.argv:
        prev = Path(sys.argv[sys.argv.index("--png") + 1])
        prev.mkdir(parents=True, exist_ok=True)
        for n, c in enumerate(canvases, 1):
            bs.export_png(c, W, H, prev / f"slide{n:02d}.png", scale=1.0)
        print("已輸出預覽圖", prev)


if __name__ == "__main__":
    main()
