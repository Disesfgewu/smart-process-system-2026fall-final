"""期末簡報情境頁：使用情境舉例與未來工作（內容與 FINAL_REPORT.md 1.1、9.3 節一致）。

由 build_final_slides.py 匯入；拆成獨立檔案以維持單檔 300 行以內。
"""
from __future__ import annotations

from pathlib import Path

from build_slides import ACCENT, INK, MUTED, MX, SOFT, W, WHITE, Canvas, header

FIGS = Path(__file__).resolve().parent / "figures"


def s_scenario(c: Canvas):
    header(c, "01　背景｜使用情境", "一箱沒分類的零件，工單一張張進來：該怎麼分？")
    c.image(FIGS / "fig_scene_pile.png", MX, 1.75, 3.9, 3.27, caption="一箱混在一起的零件")
    c.text(MX, 5.1, 3.9, 0.35, "一箱混在一起的零件（T-LESS 場景 20）", 12, MUTED, align="c")

    x = MX + 4.3
    c.text(x, 1.75, 3.4, 0.4, "工單持續進來", 16, INK, True)
    orders = [("工單 A", "類別 2 × 3、類別 5 × 1"), ("工單 B", "類別 9 × 2"), ("工單 C", "類別 2 × 1、類別 10 × 2")]
    for i, (code, items) in enumerate(orders):
        y = 2.3 + i * 0.9
        c.rect(x, y, 3.4, 0.75, WHITE, line=INK)
        c.text(x + 0.2, y, 1.1, 0.75, code, 15, INK, True, valign="m")
        c.text(x + 1.3, y, 2.0, 0.75, items, 12.5, MUTED, valign="m")
    c.text(x, 5.1, 3.4, 0.35, "工單寫著：要哪些類別、各幾個", 12, MUTED, align="c")

    x2 = MX + 8.15
    c.text(x2, 1.75, W - MX - x2, 0.4, "用本系統", 16, ACCENT, True)
    steps = ["拍照上傳：不用先碰零件", "系統辨識類別與數量", "助理指出哪張工單還缺", "確認後歸到工單，進度更新"]
    for i, s in enumerate(steps):
        y = 2.3 + i * 0.68
        c.rect(x2, y + 0.08, 0.42, 0.42, ACCENT)
        c.text(x2, y + 0.08, 0.42, 0.42, str(i + 1), 14, WHITE, True, align="c", valign="m")
        c.text(x2 + 0.6, y, W - MX - x2 - 0.6, 0.58, s, 14, INK, valign="m")

    c.rect(MX, 5.6, W - 2 * MX, 0.95, SOFT)
    c.text(MX + 0.3, 5.66, W - 2 * MX - 0.6, 0.4, "人工的難處：外觀相近，要一個個拿起來比對，還要記住每張工單缺什麼", 14, INK)
    c.text(MX + 0.3, 6.06, W - 2 * MX - 0.6, 0.4, "本系統：只看照片就分類，作業員在電腦前由 AI 助理輔助，精準完成分配", 14, ACCENT, True)


def s_future(c: Canvas):
    header(c, "10　未來工作", "從「看照片分類」走向「輸送帶自動分揀到工單」")
    steps = [("輸送帶送料", "零件逐一通過相機\n避免互相遮擋"), ("相機辨識", "判定類別\n標出沒看過的零件"),
             ("對照工單", "哪張工單還缺\n這個類別"), ("分流到工單區", "控制分流機構\n送到指定區域")]
    bw, gap, y = 2.55, 0.42, 1.95
    for i, (a, d) in enumerate(steps):
        x = MX + i * (bw + gap)
        hi = i in (1, 2)
        c.rect(x, y, bw, 1.75, ACCENT if hi else WHITE, line=None if hi else INK)
        c.text(x + 0.25, y + 0.2, bw - 0.5, 0.5, a, 21, WHITE if hi else INK, True)
        c.text(x + 0.25, y + 0.8, bw - 0.5, 0.8, d, 13, WHITE if hi else MUTED)
        if i < 3:
            c.text(x + bw, y + 0.6, gap, 0.5, "→", 22, MUTED, align="c")
    c.text(MX + bw + gap, y + 1.82, 2 * bw + gap, 0.35, "本專題已完成：辨識、點交進度、歸到工單的紀錄", 12, ACCENT, True, align="c")
    cols = [("作業員處理例外", "有把握的自動分揀；沒把握的送到\n電腦前，由 AI 助理輔助判定"),
            ("先補的驗證", "真實產線照片、多視角合併判定（密集場景比對目前僅 40.67%）"),
            ("系統串接", "與生產管理系統同步工單，分揀結果自動回寫點交進度")]
    cw = (W - 2 * MX - 0.8) / 3
    for i, (a, b) in enumerate(cols):
        x = MX + i * (cw + 0.4)
        c.line(x, 4.35, x + cw, 4.35, INK, 2)
        c.text(x, 4.48, cw, 0.5, a, 19, INK, True)
        c.text(x, 5.0, cw, 0.8, b, 13.5, MUTED)
    c.rect(MX, 5.95, W - 2 * MX, 0.6, SOFT)
    c.text(MX + 0.3, 5.95, W - 2 * MX - 0.6, 0.6, "目標：作業員在電腦上透過 AI 助理，精準完成分類與分配。", 15, INK, True, valign="m")
