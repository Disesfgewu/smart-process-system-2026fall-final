"""依期末專題計畫書內容產生約 3 分鐘之提案簡報（HTML＋PPTX）與講稿。

沿用 build_slides.py 的繪圖與輸出模組，風格相同：白底、灰階、單一強調色。
執行：backend/.venv/bin/python docs/report/build_proposal.py
"""
from __future__ import annotations

import build_slides as bs
from build_slides import ACCENT, GRAY, H, INK, LINE, MUTED, MX, SOFT, W, WHITE, Canvas, _badge, _box, footer, header

HERE = bs.HERE


def p_title(c: Canvas):
    c.rect(0, 0, 0.18, H, ACCENT)
    c.text(MX + 0.3, 1.55, 11, 0.4, "智慧製程系統 2026 秋季｜期末專題提案", 16, ACCENT, True)
    c.text(MX + 0.3, 2.15, 11.8, 1.6, "結合 MCP 工具與 DINOv2 特徵之\n對話式零件檢驗助理", 40, INK, True)
    c.text(MX + 0.3, 3.95, 11.5, 0.5, "主題二　MCP 智慧製造助理　×　主題八　DINOv2 視覺特徵", 18, MUTED)
    c.line(MX + 0.3, 4.85, MX + 3.3, 4.85, INK, 2)
    c.text(MX + 0.3, 5.05, 8, 0.4, "P76154278　陳羿錦", 18, INK, True)


def p_problem(c: Canvas):
    header(c, "01　問題", "多樣少量的產線上，零件一直在變，現有做法跟不上")
    items = [("新零件要重訓", "監督式分類模型每加一種零件，就要重新蒐集、標註與訓練"),
             ("輸出看不懂", "方框、分數與特徵向量，現場人員無法直接使用"),
             ("沒看過的被誤判", "封閉集合分類器會把新零件硬塞進既有類別，形成品管風險"),
             ("結論無法追溯", "系統直接下結論，沒有人工把關，也查不到判斷依據")]
    cw, ch = (W - 2 * MX - 0.5) / 2, 1.75
    for i, (a, b) in enumerate(items):
        x = MX + (i % 2) * (cw + 0.5)
        y = 2.0 + (i // 2) * (ch + 0.35)
        c.line(x, y, x + cw, y, INK, 2)
        c.text(x, y + 0.2, 0.6, 0.6, f"{i + 1}", 28, ACCENT, True)
        c.text(x + 0.65, y + 0.25, cw - 0.7, 0.5, a, 22, INK, True)
        c.text(x + 0.65, y + 0.85, cw - 0.7, 0.8, b, 15, MUTED)


def p_goal(c: Canvas):
    header(c, "02　目標", "拍一張照片、說一句話，助理就能辨識零件並比對工單")
    flow = [("拍照＋提問", "現場人員上傳照片\n以自然語言提問"), ("助理選工具", "語言模型經 MCP\n呼叫影像工具"),
            ("影像推論", "定位、分割、\n特徵擷取、判定"), ("回覆＋確認", "文字與標示後影像\n由人確認定案")]
    bw, gap, y = 2.6, 0.38, 1.95
    for i, (a, b) in enumerate(flow):
        x = MX + i * (bw + gap)
        c.rect(x, y, bw, 1.6, ACCENT if i == 3 else WHITE, line=None if i == 3 else INK)
        col, sub = (WHITE, "DBEAFE") if i == 3 else (INK, MUTED)
        c.text(x + 0.25, y + 0.22, bw - 0.5, 0.45, a, 21, col, True)
        c.text(x + 0.25, y + 0.8, bw - 0.5, 0.7, b, 13, sub)
        if i < 3:
            c.text(x + bw, y + 0.55, gap, 0.5, "→", 22, MUTED, align="c")
    c.text(MX, 4.05, 6, 0.4, "三個設計原則", 14, MUTED, True)
    rules = [("不訓練任何模型", "只用公開預訓練模型推論；新增類別只需加入樣本"),
             ("沒看過的交給人", "相似度不足即視為未見零件，分群後由人工核准才成為新類別"),
             ("每個結論可追溯", "修改資料必經核准，每一次工具執行都留存紀錄")]
    for i, (a, b) in enumerate(rules):
        yy = 4.5 + i * 0.6
        _badge(c, MX + 0.17, yy + 0.2, i + 1, d=0.32)
        c.text(MX + 0.55, yy + 0.02, 3.0, 0.4, a, 16, INK, True)
        c.text(MX + 3.6, yy + 0.04, 8.3, 0.4, b, 14, MUTED)


def p_arch(c: Canvas):
    header(c, "03　系統架構", "語言模型只能透過 8 個 MCP 工具操作，修改資料一律等人核准")
    rows = [("前端", "React＋TypeScript", [("問助理",), ("零件類別",), ("新類別核准",), ("檢驗紀錄",), ("助理能做的事",), ("模型設定",)], "n"),
            ("後端服務", "FastAPI", [("對話與即時步驟推送",), ("核准等待",), ("模型設定與金鑰加密",)], "n"),
            ("對話助理", "agent-client-template", [("雲端語言模型", "Anthropic／Google／NVIDIA"), ("Skill 流程說明", "場景檢驗、新增類別")], "n"),
            ("MCP 工具", "8 個工具", [("讀取類 6 個", "定位、辨識、相似檢索、工單、報表、紀錄", "a"),
                                    ("修改類 2 個", "建立新類別、新增樣本：須人工核准", "f")], "a"),
            ("影像流程", "只推論、不訓練", [("定位", "OWL-ViT"), ("分割", "MobileSAM"), ("特徵", "DINOv2"), ("判定", "代表特徵＋門檻")], "n"),
            ("資料庫", "PostgreSQL＋pgvector", [("類別、樣本、工單、檢驗",), ("工具執行與核准紀錄",), ("特徵向量",)], "n")]
    lw, rh, g, y0 = 2.0, 0.6, 0.15, 1.85
    mx, mw = MX + lw + 0.15, W - 2 * MX - lw - 0.15
    for i, (name, tech, items, st) in enumerate(rows):
        y = y0 + i * (rh + g)
        c.text(MX, y + 0.06, lw, 0.3, name, 14, ACCENT if st == "a" else INK, True)
        c.text(MX, y + 0.34, lw, 0.24, tech, 9.5, MUTED)
        gap = 0.32 if name == "影像流程" else 0.12
        bw = (mw - (len(items) - 1) * gap) / len(items)
        for j, it in enumerate(items):
            bx = mx + j * (bw + gap)
            _box(c, bx, y, bw, rh, *it)
            if name == "影像流程" and j < len(items) - 1:
                c.text(bx + bw, y, gap, rh, "→", 13, MUTED, align="c", valign="m")
    c.line(MX + lw + 0.05, y0, MX + lw + 0.05, y0 + 6 * rh + 5 * g, LINE)


def p_method(c: Canvas):
    header(c, "04　判定規則", "判定分三種，兩條後續流程最後都由人定案")
    c.text(MX, 1.95, 6, 0.4, "門檻不訓練，由每類自己的樣本算出", 16, INK, True)
    c.text(MX, 2.4, 11.9, 0.7, "每張樣本輪流取出，與其餘樣本的平均特徵計算相似度，取第 5 百分位數作為該類門檻；"
                               "第一名與第二名類別差距過小時，最高只判為「不確定」。", 14, MUTED)
    outs = [("已知", "相似度高於門檻", "進入工單點交輔助：逐類列出數量與差異", True),
            ("不確定", "落在門檻附近或差距過小", "標示出來，交由現場人員判斷", False),
            ("沒看過", "相似度不足", "分群為新類別候選，人工核准後才建立", False)]
    cw = (W - 2 * MX - 0.8) / 3
    for i, (a, b, d, hi) in enumerate(outs):
        x = MX + i * (cw + 0.4)
        c.rect(x, 3.45, cw, 0.62, ACCENT if hi else WHITE, line=None if hi else INK)
        c.text(x, 3.45, cw, 0.62, a, 20, WHITE if hi else INK, True, align="c", valign="m")
        c.text(x, 4.25, cw, 0.35, b, 13, MUTED, align="c")
        c.text(x + 0.1, 4.7, cw - 0.2, 0.8, d, 15, INK, align="c")
    c.rect(MX, 5.7, W - 2 * MX, 0.7, SOFT)
    c.text(MX + 0.3, 5.7, W - 2 * MX - 0.6, 0.7, "點交結果標示為「待人工確認」，人員確認或更正後才定案，並記錄操作時間。", 16, INK, True, valign="m")


def p_eval(c: Canvas):
    header(c, "05　評估計畫", "以公開資料集 T-LESS 驗證，並先訂下可檢驗的目標")
    c.text(MX, 1.95, 5.2, 0.4, "資料：T-LESS 無紋理工業零件", 16, INK, True)
    data = ["30 種零件：24 種當已知類別、6 種保留當未見零件", "每類 24 張樣本；單件測試 600 張、場景 200 張",
            "5 個場景調整門檻，其餘 15 個只用來報告結果"]
    for i, t in enumerate(data):
        c.text(MX, 2.45 + i * 0.45, 5.4, 0.4, "・" + t, 13, MUTED)
    c.text(MX, 3.95, 5.2, 0.4, "實驗", 16, INK, True)
    exps = ["影像 8 項：少樣本分類、與 ResNet50 比較、相似檢索、", "　新類別發現、三種定位做法、範例找零件、點交、速度",
            "助理 40 題：單一工具、多工具、修改資料、拒絕、失敗重試"]
    for i, t in enumerate(exps):
        c.text(MX, 4.45 + i * 0.45, 5.6, 0.4, ("・" if not t.startswith("　") else "") + t, 13, MUTED)
    x = MX + 6.3
    c.text(x, 1.95, 5.5, 0.4, "計畫書表 7：暫定目標", 16, INK, True)
    tg = [("每類 5 張樣本分類正確率", "≥ 85%，高於監督式"), ("相似檢索第一名同類", "≥ 90%"),
          ("已知零件誤判為未見", "≤ 10%"), ("零件定位召回率", "≥ 60%"), ("每張照片處理時間", "≤ 2 秒"),
          ("雲端助理工具選對／任務完成", "≥ 85%／≥ 80%")]
    for i, (a, b) in enumerate(tg):
        y = 2.45 + i * 0.58
        c.line(x, y - 0.06, W - MX, y - 0.06, LINE)
        c.text(x, y, 3.3, 0.45, a, 13, INK, valign="m")
        c.text(x + 3.3, y, W - MX - x - 3.3, 0.45, b, 14, ACCENT, True, align="r", valign="m")
    bs.note(c, "未達目標的項目將如實報告並分析原因，不以調整門檻或更改資料取用方式使數值達標。", 6.3)


def p_close(c: Canvas):
    header(c, "06　預期成果與風險", "交付一套可以實際操作、可以追溯的整合系統")
    c.text(MX, 1.95, 5.6, 0.4, "預期成果", 16, INK, True)
    outs = ["可執行的系統：6 個畫面、8 個 MCP 工具、2 份 Skill", "影像 8 項與助理 40 題的實測結果",
            "不訓練前提下，預訓練模型用於工業零件的可行範圍與限制", "報告、簡報與原始程式碼"]
    for i, t in enumerate(outs):
        _badge(c, MX + 0.15, 2.62 + i * 0.62, i + 1, d=0.3)
        c.text(MX + 0.5, 2.44 + i * 0.62, 5.4, 0.5, t, 14, INK)
    x = MX + 6.4
    c.line(x - 0.35, 1.95, x - 0.35, 5.6, LINE)
    c.text(x, 1.95, 5.4, 0.4, "主要風險與因應", 16, INK, True)
    risks = [("偵測模型在無紋理零件上找不全", "比較三種不需訓練的定位做法；點交一律人工確認"),
             ("未見零件被歸入既有類別", "加入相似度差距條件；新類別一律人工核准"),
             ("6 GB 顯示卡載不下三個模型", "先實測用量，不足時改為依需要載入")]
    for i, (a, b) in enumerate(risks):
        y = 2.45 + i * 1.05
        c.text(x, y, 5.5, 0.4, a, 14, INK, True)
        c.text(x, y + 0.4, 5.5, 0.5, b, 13, MUTED)
    c.rect(MX, 5.85, W - 2 * MX, 0.6, SOFT)
    c.text(MX + 0.3, 5.85, W - 2 * MX - 0.6, 0.6, "謝謝聆聽，敬請指教。", 16, INK, True, valign="m")


SLIDES = [p_title, p_problem, p_goal, p_arch, p_method, p_eval, p_close]
SCRIPT = {
    "p_title": ("約 15 秒", "各位老師、同學好，我是陳羿錦。我的期末專題是「結合 MCP 工具與 DINOv2 特徵的對話式零件檢驗助理」，"
                "以課程主題二的 MCP 智慧製造助理為主軸，並用主題八的 DINOv2 作為影像核心。"),
    "p_problem": ("約 30 秒", "在多樣少量的產線上，零件種類一直在變，現在的做法有四個問題。第一，每加一種新零件，監督式模型就要重新標註、重新訓練。"
                  "第二，影像模型輸出的方框和分數，現場人員看不懂。第三，沒看過的零件會被硬塞進某個既有類別，這是品管風險。"
                  "第四，系統自己下結論，沒有人把關，也查不到依據。"),
    "p_goal": ("約 25 秒", "所以我要做的是：現場人員拍一張照片、說一句話，語言模型就透過 MCP 呼叫影像工具，完成定位、分割、特徵擷取和判定，"
               "再用文字加上標示後的影像回覆，最後由人確認。設計上有三個原則：不訓練任何模型；沒看過的零件交給人核准；每一個結論都留紀錄、可以追溯。"),
    "p_arch": ("約 35 秒", "系統分成六層。前端有六個畫面；後端用 FastAPI 把提問交給對話助理，助理依照 Skill 流程說明，呼叫 MCP 工具伺服器上的八個工具。"
               "其中六個是讀取類，可以直接執行；另外兩個會修改資料，也就是建立新類別和新增樣本，執行前一定暫停，等使用者核准。"
               "工具內部執行影像流程，類別樣本、紀錄和特徵向量都存在 PostgreSQL 加 pgvector，每一步的執行狀況也會即時推送到畫面上。"),
    "p_method": ("約 30 秒", "判定的門檻不需要訓練，而是用每一類自己的樣本輪流留一算出來。結果分成三種：已知的零件進入工單點交輔助，"
                 "逐類列出數量差異；不確定的標示出來給人判斷；沒看過的零件會分群成候選，經過人工核准才成為新類別。兩條流程最後都由人定案。"),
    "p_eval": ("約 30 秒", "評估使用公開的 T-LESS 無紋理工業零件資料集，三十種零件裡二十四種當已知類別、六種保留當沒看過的零件。"
               "影像部分規劃八項實驗，包含少樣本分類、和監督式 ResNet50 的比較，以及三種定位做法的比較；助理部分自建四十題、五種任務類型。"
               "我先訂下目標，例如每類五張樣本分類正確率八成五以上、每張兩秒以內；沒達到的項目會如實報告。"),
    "p_close": ("約 20 秒", "最大的風險是偵測模型在無紋理零件上可能找不全，所以我會比較三種不需訓練的定位做法，並把點交定位成需要人工確認的輔助功能。"
                "預期交付一套可以實際操作、可以追溯的整合系統。以上是我的提案，謝謝。"),
}


def main() -> None:
    canvases, names = [], []
    for n, fn in enumerate(SLIDES, 1):
        c = Canvas()
        fn(c)
        if fn is not p_title:
            footer(c, n, len(SLIDES))
        canvases.append(c); names.append(fn.__name__)
    out_dir = HERE / "proposal-pitch"
    out_dir.mkdir(exist_ok=True)
    html = bs.to_html(canvases).replace("零件檢驗助理｜期末發表", "零件檢驗助理｜期末專題提案")
    (out_dir / "proposal-pitch.html").write_text(html, encoding="utf-8")
    bs.NOTES.clear()
    bs.NOTES.update({k: f"（{t}）{s}" for k, (t, s) in SCRIPT.items()})
    bs.to_pptx(canvases, names, out_dir / "proposal-pitch.pptx")
    total = sum(len(s) for _, s in SCRIPT.values())
    lines = ["# 期末專題提案簡報講稿（約 3 分鐘）", "",
             f"全文約 {total} 字，以每分鐘約 280 字的語速估算約 {total / 280:.1f} 分鐘。", ""]
    titles = ["封面", "問題", "目標", "系統架構", "判定規則", "評估計畫", "預期成果與風險"]
    for i, (fn, title) in enumerate(zip(SLIDES, titles), 1):
        t, s = SCRIPT[fn.__name__]
        lines += [f"## 第 {i} 頁　{title}（{t}）", "", s, ""]
    (out_dir / "proposal-pitch-script.md").write_text("\n".join(lines), encoding="utf-8")
    print(f"已輸出 {out_dir.name}/ 下的 HTML、PPTX 與講稿（{len(SLIDES)} 頁，講稿 {total} 字）")


if __name__ == "__main__":
    main()
