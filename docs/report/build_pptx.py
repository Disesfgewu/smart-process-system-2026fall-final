"""產生零件檢驗助理期末成果發表簡報（docs/report/presentation.pptx，16:9，與 presentation.html 19 頁逐頁對應）。

設計重點：
1. 頁序、章節標籤（kicker）與頁碼皆與互動網頁版 presentation.html 一致，共 19 頁。
2. 大圖優先：架構圖、ER 模型、實驗六合圖滿版或近滿版；三大流程圖並排；實機截圖每頁 2 張大圖；
   展示樣本集 30 張縮圖以 10×3 格狀排列，未見類別 A–D 以不同色框區分。
3. 原生互動：每頁頂部章節導覽膠囊（投影片內部跳轉）＋封面、架構、ER、流程與結論頁的互動網頁按鈕
   （architecture.html／er-diagram.html／workflow.html，同目錄相對路徑）。
4. 字型：中文 Microsoft JhengHei、西文 Segoe UI、程式碼 Consolas。
"""

from __future__ import annotations

import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageChops
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.dml import MSO_LINE_DASH_STYLE
from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.oxml.ns import qn
from pptx.oxml.xmlchemy import OxmlElement
from pptx.util import Inches, Pt

REPORT_DIR = Path(__file__).resolve().parent
FIG_DIR = REPORT_DIR / "figures"
SAMPLE_DIR = FIG_DIR / "demo_samples"
SHOT_DIR = REPORT_DIR.parent / "evidence" / "screenshots"
OUT_PATH = REPORT_DIR / "presentation.pptx"
TMP_DIR = Path(tempfile.mkdtemp(prefix="pres_fig_"))

SW, SH = 13.333, 7.5
MX = 0.45  # 左右安全邊距

FONT_EA = "Microsoft JhengHei"
FONT_LATIN = "Segoe UI"
FONT_MONO = "Consolas"


def rgb(hex_str: str) -> RGBColor:
    return RGBColor.from_string(hex_str)


# 科技深藍＋純淨白＋青藍配色（與 presentation.html 之 CSS 變數一致）
NAVY = rgb("0A1F44")
NAVY_2 = rgb("12305F")
NAVY_3 = rgb("1C3F75")
INK = rgb("0F172A")
TEXT = rgb("1E293B")
MUTED = rgb("64748B")
LINE = rgb("D5DEE9")
CARD = rgb("F1F5F9")
CARD_2 = rgb("F8FAFC")
WHITE = rgb("FFFFFF")
CYAN = rgb("0891B2")
CYAN_L = rgb("E0F5FA")
CYAN_BRIGHT = rgb("22D3EE")
BLUE = rgb("2563EB")
BLUE_L = rgb("E8F0FE")
TEAL = rgb("0D9488")
TEAL_L = rgb("E3F7F4")
AMBER = rgb("B45309")
AMBER_L = rgb("FEF3E2")
ROSE = rgb("BE123C")
ROSE_L = rgb("FDECEF")
VIOLET = rgb("6D28D9")
VIOLET_L = rgb("F0EBFE")
ICE = rgb("C9D8F0")

# 展示樣本集：未見類別 A–D 框色（同 presentation.html 之 GCOL）
GROUP_COLORS = {"A": rgb("7C3AED"), "B": rgb("DB2777"), "C": rgb("EA580C"), "D": rgb("0891B2")}

CHAPTERS = [
    ("bg", "背景"),
    ("arch", "架構"),
    ("db", "資料庫"),
    ("flow", "流程與 MCP"),
    ("demo", "實機展示"),
    ("exp", "實驗成果"),
    ("end", "價值結論"),
]


# ---------------------------------------------------------------------------
# 基本繪圖工具
# ---------------------------------------------------------------------------

def set_font(run, size: float, bold: bool = False, color: RGBColor = TEXT,
             latin: str = FONT_LATIN, ea: str = FONT_EA) -> None:
    run.font.name = latin
    run.font.size = Pt(size)
    run.font.bold = bold
    run.font.color.rgb = color
    rpr = run._r.get_or_add_rPr()
    for tag, face in (("a:latin", latin), ("a:ea", ea), ("a:cs", latin)):
        node = rpr.find(qn(tag))
        if node is None:
            node = OxmlElement(tag)
            rpr.append(node)
        node.set("typeface", face)


def set_bg(slide, color: RGBColor) -> None:
    fill = slide.background.fill
    fill.solid()
    fill.fore_color.rgb = color


def rect(slide, x, y, w, h, fill: RGBColor | None, line: RGBColor | None = None,
         line_pt: float = 1.0, radius: float | None = 0.08, shape=None):
    if shape is None:
        shape = MSO_SHAPE.ROUNDED_RECTANGLE if radius else MSO_SHAPE.RECTANGLE
    sh = slide.shapes.add_shape(shape, Inches(x), Inches(y), Inches(w), Inches(h))
    if radius and shape == MSO_SHAPE.ROUNDED_RECTANGLE:
        sh.adjustments[0] = radius
    if fill is None:
        sh.fill.background()
    else:
        sh.fill.solid()
        sh.fill.fore_color.rgb = fill
    if line is None:
        sh.line.fill.background()
    else:
        sh.line.color.rgb = line
        sh.line.width = Pt(line_pt)
    sh.shadow.inherit = False
    return sh


def hline(slide, x1, y, x2, color: RGBColor, pt: float = 0.75, dash: bool = False):
    ln = slide.shapes.add_connector(MSO_CONNECTOR.STRAIGHT, Inches(x1), Inches(y), Inches(x2), Inches(y))
    ln.line.color.rgb = color
    ln.line.width = Pt(pt)
    if dash:
        ln.line.dash_style = MSO_LINE_DASH_STYLE.DASH
    return ln


def text(slide, x, y, w, h, paras, align=PP_ALIGN.LEFT, anchor=MSO_ANCHOR.TOP,
         space_after: float = 0, line_spacing: float = 1.12, margin: float = 0.04):
    """paras：單一 run tuple，或 [段落=[run,...], ...]。run=(文字, 字級, 粗體, 顏色[, 西文字型])。"""
    tb = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    tf = tb.text_frame
    tf.word_wrap = True
    tf.vertical_anchor = anchor
    tf.margin_left = tf.margin_right = Inches(margin)
    tf.margin_top = tf.margin_bottom = Inches(0.02)
    if isinstance(paras, tuple):
        paras = [[paras]]
    for i, para in enumerate(paras):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.alignment = align
        p.space_after = Pt(space_after)
        p.line_spacing = line_spacing
        if isinstance(para, tuple):
            para = [para]
        for run_def in para:
            t, size, bold, color = run_def[:4]
            font = run_def[4] if len(run_def) > 4 else FONT_LATIN
            r = p.add_run()
            r.text = t
            set_font(r, size, bold, color, latin=font)
    return tb


def label_shape(sh, t: str, size: float, bold: bool, color: RGBColor,
                align=PP_ALIGN.CENTER, font: str = FONT_LATIN) -> None:
    tf = sh.text_frame
    tf.word_wrap = True
    tf.vertical_anchor = MSO_ANCHOR.MIDDLE
    tf.margin_left = tf.margin_right = Inches(0.06)
    tf.margin_top = tf.margin_bottom = Inches(0.01)
    p = tf.paragraphs[0]
    p.alignment = align
    r = p.add_run()
    r.text = t
    set_font(r, size, bold, color, latin=font)


def pill(slide, x, y, w, h, t, fill, color, size=11, bold=True, line=None):
    sh = rect(slide, x, y, w, h, fill, line=line, line_pt=0.9, radius=0.5)
    label_shape(sh, t, size, bold, color)
    return sh


def link_button(slide, x, y, w, h, t, address: str, fill=CYAN, color=WHITE, size=12, line=None):
    sh = pill(slide, x, y, w, h, t, fill, color, size=size, line=line)
    sh.click_action.hyperlink.address = address
    return sh


def picture_fit(slide, path: Path, x, y, max_w, max_h, halign="center", valign="middle",
                frame: RGBColor | None = LINE):
    with Image.open(path) as im:
        wpx, hpx = im.size
    ratio = wpx / hpx
    if max_w / max_h > ratio:
        h = max_h
        w = h * ratio
    else:
        w = max_w
        h = w / ratio
    px = x + {"left": 0, "center": (max_w - w) / 2, "right": max_w - w}[halign]
    py = y + {"top": 0, "middle": (max_h - h) / 2, "bottom": max_h - h}[valign]
    pic = slide.shapes.add_picture(str(path), Inches(px), Inches(py), width=Inches(w), height=Inches(h))
    if frame is not None:
        pic.line.color.rgb = frame
        pic.line.width = Pt(0.75)
    return px, py, w, h


def trim_margin(path: Path, pad: int = 14) -> Path:
    """依左上角背景色裁掉外圍留白，讓大圖在投影片上放到最大。"""
    with Image.open(path) as src:
        im = src.convert("RGB")
    bg = Image.new("RGB", im.size, im.getpixel((2, 2)))
    diff = ImageChops.difference(im, bg).convert("L").point(lambda v: 255 if v > 18 else 0)
    box = diff.getbbox()
    if box:
        l, t, r, b = box
        im = im.crop((max(l - pad, 0), max(t - pad, 0), min(r + pad, im.width), min(b + pad, im.height)))
    out = TMP_DIR / f"trim_{path.name}"
    im.save(out)
    return out


def simple_table(slide, x, y, widths, heads, rows, head_h=0.36, row_h=0.36, size=10.0,
                 head_size=10.5, pick_rows=(), mono_cols=(), first_bold=True, center_from: int | None = None):
    """通用表格：表頭深藍、斑馬紋；pick_rows 列以青色底標示採用方案。"""
    tbl = slide.shapes.add_table(len(rows) + 1, len(heads), Inches(x), Inches(y),
                                 Inches(sum(widths)), Inches(head_h + row_h * len(rows))).table
    for j, cw in enumerate(widths):
        tbl.columns[j].width = Inches(cw)

    def _cell(c, val, fill, sz, bold, color, font, align):
        c.fill.solid()
        c.fill.fore_color.rgb = fill
        c.vertical_anchor = MSO_ANCHOR.MIDDLE
        c.margin_left = c.margin_right = Inches(0.06)
        c.margin_top = c.margin_bottom = Inches(0.02)
        p = c.text_frame.paragraphs[0]
        p.alignment = align
        r = p.add_run()
        r.text = val
        set_font(r, sz, bold, color, latin=font)

    for j, htxt in enumerate(heads):
        al = PP_ALIGN.CENTER if center_from is not None and j >= center_from else PP_ALIGN.LEFT
        _cell(tbl.cell(0, j), htxt, NAVY, head_size, True, WHITE, FONT_LATIN, al)
    tbl.rows[0].height = Inches(head_h)
    for i, row in enumerate(rows, start=1):
        tbl.rows[i].height = Inches(row_h)
        pick = (i - 1) in pick_rows
        for j, val in enumerate(row):
            fill = CYAN_L if pick else (WHITE if i % 2 else CARD_2)
            bold = (j == 0 and first_bold) or (pick and j == 1)
            color = NAVY if j == 0 else TEXT
            font = FONT_MONO if j in mono_cols else FONT_LATIN
            al = PP_ALIGN.CENTER if center_from is not None and j >= center_from else PP_ALIGN.LEFT
            _cell(tbl.cell(i, j), val, fill, size, bold, color, font, al)
    return tbl


def column_chart(slide, x, y, w, h, labels, series, ymin=40, ymax=100, step=10,
                 target: float | None = None, label_size=8.5, legend_size=10.5):
    """原生圖形繪製之群組直條圖：series=[(名稱, 顏色, [數值...]), ...]；可加虛線目標線。"""
    lg_h = 0.3
    slot = w / len(series)
    for k, (name, col, _) in enumerate(series):
        lx = x + k * slot
        rect(slide, lx, y + 0.08, 0.2, 0.15, col, radius=None)
        text(slide, lx + 0.26, y, slot - 0.3, lg_h, (name, legend_size, True, TEXT),
             anchor=MSO_ANCHOR.MIDDLE, margin=0)
    axis_w = 0.48
    px, pw = x + axis_w, w - axis_w
    py = y + lg_h + 0.28
    ph = h - lg_h - 0.28 - 0.32
    span = ymax - ymin

    def yv(v):
        return py + ph - (v - ymin) / span * ph

    for v in range(ymin, ymax + 1, step):
        hline(slide, px, yv(v), px + pw, LINE, pt=0.6)
        text(slide, x, yv(v) - 0.11, axis_w - 0.06, 0.22, (f"{v}%", 8.5, False, MUTED),
             align=PP_ALIGN.RIGHT, anchor=MSO_ANCHOR.MIDDLE, margin=0)
    gw = pw / len(labels)
    inner = gw * 0.8
    bw = inner / len(series)
    for gi, lab in enumerate(labels):
        gx = px + gi * gw + (gw - inner) / 2
        for si, (_, col, vals) in enumerate(series):
            v = vals[gi]
            top = yv(v)
            bx = gx + si * bw
            rect(slide, bx + bw * 0.06, top, bw * 0.88, py + ph - top, col, radius=None)
            text(slide, bx - 0.12, top - 0.24, bw + 0.24, 0.22, (f"{v:.2f}", label_size, True, col),
                 align=PP_ALIGN.CENTER, anchor=MSO_ANCHOR.BOTTOM, margin=0)
        text(slide, px + gi * gw, py + ph + 0.04, gw, 0.26, (lab, 11, True, NAVY),
             align=PP_ALIGN.CENTER, anchor=MSO_ANCHOR.MIDDLE, margin=0)
    if target is not None:
        hline(slide, px, yv(target), px + pw, AMBER, pt=1.5, dash=True)
        text(slide, px + pw - 1.3, yv(target) - 0.24, 1.3, 0.22, (f"表 7 目標 {target:g}%", 9, True, AMBER),
             align=PP_ALIGN.RIGHT, margin=0)


# ---------------------------------------------------------------------------
# 版面框架：頂部章節導覽、標題、頁尾
# ---------------------------------------------------------------------------

@dataclass
class SlideMeta:
    slide: object
    chapter: str | None
    dark: bool = False
    footer: bool = True


class Deck:
    def __init__(self) -> None:
        self.prs = Presentation()
        self.prs.slide_width = Inches(SW)
        self.prs.slide_height = Inches(SH)
        cp = self.prs.core_properties
        cp.title = "零件檢驗助理：期末成果發表"
        cp.author = "陳羿錦"
        cp.last_modified_by = "陳羿錦"
        cp.subject = "智慧製程系統（2026 秋季）期末專題成果發表"
        cp.keywords = "免訓練視覺; 開放集辨識; MCP; 人機協作; 零件點交"
        cp.comments = ""
        self.blank = self.prs.slide_layouts[6]
        self.metas: list[SlideMeta] = []
        self.jumps: list[tuple[object, int]] = []  # (圖形, 目標頁碼 1-based)

    def new(self, chapter: str | None, title: str = "", kicker: str = "", dark: bool = False,
            footer: bool = True, notes: str = ""):
        s = self.prs.slides.add_slide(self.blank)
        set_bg(s, NAVY if dark else WHITE)
        self.metas.append(SlideMeta(s, chapter, dark, footer))
        if title:
            runs = []
            if kicker:
                runs.append((kicker + "  ", 15, True, CYAN))
            runs.append((title, 24, True, NAVY))
            text(s, MX, 0.42, SW - 2 * MX, 0.52, [runs], anchor=MSO_ANCHOR.MIDDLE, margin=0)
        if notes:
            s.notes_slide.notes_text_frame.text = notes
        return s

    def jump(self, shape, page: int) -> None:
        self.jumps.append((shape, page))

    def finalize(self) -> None:
        first: dict[str, object] = {}
        for m in self.metas:
            if m.chapter and m.chapter not in first:
                first[m.chapter] = m.slide
        total = len(self.metas)
        for idx, m in enumerate(self.metas, start=1):
            if m.chapter:
                self._nav(m.slide, m.chapter, first, m.dark)
            if m.footer:
                self._footer(m.slide, idx, total, m.dark)
        for shape, page in self.jumps:
            shape.click_action.target_slide = self.metas[page - 1].slide

    def _nav(self, slide, current: str, first: dict, dark: bool) -> None:
        text(slide, MX, 0.1, 3.6, 0.3, ("零件檢驗助理｜期末成果發表", 10, True, ICE if dark else MUTED),
             anchor=MSO_ANCHOR.MIDDLE, margin=0)
        widths = {"flow": 1.28, "demo": 1.12, "exp": 1.12, "end": 1.12, "db": 0.98}
        gap = 0.07
        total_w = sum(widths.get(k, 0.86) for k, _ in CHAPTERS) + gap * (len(CHAPTERS) - 1)
        x = SW - MX - total_w
        for key, name in CHAPTERS:
            w = widths.get(key, 0.86)
            active = key == current
            if dark:
                fill, color, line = (CYAN, WHITE, None) if active else (NAVY_3, ICE, None)
            else:
                fill, color, line = (NAVY, WHITE, None) if active else (CARD, TEXT, LINE)
            sh = pill(slide, x, 0.1, w, 0.3, name, fill, color, size=10.5, bold=active, line=line)
            sh.click_action.target_slide = first[key]
            x += w + gap

    def _footer(self, slide, idx: int, total: int, dark: bool) -> None:
        text(slide, SW - MX - 1.2, 7.1, 1.2, 0.3,
             (f"{idx} / {total}", 10, True, ICE if dark else NAVY),
             align=PP_ALIGN.RIGHT, anchor=MSO_ANCHOR.MIDDLE, margin=0)

    def save(self, out_path: Path | None = None) -> Path:
        self.finalize()
        target = out_path or OUT_PATH
        self.prs.save(str(target))
        return target


def footer_note(slide, t: str, w: float = 10.6) -> None:
    text(slide, MX, 7.1, w, 0.3, (t, 10, False, MUTED), anchor=MSO_ANCHOR.MIDDLE, margin=0)


def bullet_list(slide, x, y, w, h, items, size=12, color=TEXT, mark_color=CYAN, space=5,
                head_color=NAVY):
    paras = []
    for it in items:
        if isinstance(it, tuple):
            head, body = it
            paras.append([("● ", size - 3, True, mark_color), (head, size, True, head_color),
                          ("　" + body if body else "", size, False, color)])
        else:
            paras.append([("● ", size - 3, True, mark_color), (it, size, False, color)])
    return text(slide, x, y, w, h, paras, space_after=space, line_spacing=1.12, margin=0)


# ---------------------------------------------------------------------------
# 1 封面
# ---------------------------------------------------------------------------

def s_cover(d: Deck) -> None:
    s = d.new("bg", dark=True,
              notes="開場：一句話說明系統定位——免訓練視覺＋MCP 工具治理＋人工確認的零件點交助理。"
                    "「開始簡報」跳至第 2 頁；其餘按鈕開啟互動式架構圖、ER 模型與流程圖。")
    pill(s, 0.75, 0.85, 3.9, 0.42, "智慧製程系統（2026 秋季）期末專題成果發表", NAVY_3, ICE, size=12)
    text(s, 0.75, 1.5, 7.9, 1.0, ("零件檢驗助理", 50, True, WHITE), margin=0)
    text(s, 0.75, 2.58, 7.9, 1.05, [[("以免訓練開放集視覺管線與 MCP 工具治理", 21, True, CYAN_BRIGHT)],
                                     [("實現工廠零件點交之人機協作系統", 21, True, CYAN_BRIGHT)]],
         margin=0, line_spacing=1.2)
    tags = [("純推論免訓練視覺", TEAL), ("MCP 8 工具安全治理", BLUE), ("人工確認＋強制核准", AMBER)]
    for i, (t, c) in enumerate(tags):
        pill(s, 0.75 + i * 2.62, 3.92, 2.45, 0.44, t, c, WHITE, size=12.5)
    text(s, 0.75, 4.75, 7.9, 0.45, ("報告人：陳羿錦（P76154278）", 17, True, WHITE), margin=0)
    text(s, 0.75, 5.2, 7.9, 0.4, ("資料集：T-LESS 工業無紋理零件　｜　發表日期：2026 年 12 月", 13, False, ICE),
         margin=0)

    text(s, 0.75, 5.88, 7.9, 0.3, ("放映中可直接點擊按鈕開啟互動網頁（需與本檔放在同一資料夾）", 11, False, ICE), margin=0)
    start = pill(s, 0.75, 6.25, 2.2, 0.5, "開始簡報 →", CYAN, WHITE, size=13.5)
    d.jump(start, 2)
    link_button(s, 3.1, 6.25, 1.75, 0.5, "架構圖 ↗", "architecture.html", fill=NAVY_3, size=12, line=ICE)
    link_button(s, 4.98, 6.25, 1.75, 0.5, "ER 模型 ↗", "er-diagram.html", fill=NAVY_3, size=12, line=ICE)
    link_button(s, 6.86, 6.25, 1.75, 0.5, "流程圖 ↗", "workflow.html", fill=NAVY_3, size=12, line=ICE)

    rect(s, 9.15, 0.85, 3.45, 5.9, NAVY_2, radius=0.05)
    text(s, 9.4, 1.0, 3.0, 0.4, ("核心成果一覽", 14, True, CYAN_BRIGHT), margin=0)
    kpis = [
        ("6 / 6 達標", "計畫書表 7 全部量測目標"),
        ("95.63%", "T-LESS 5-shot 免訓練分類（459/480）"),
        ("1.328 秒", "GTX 1060 單張影像推論（p95 1.417 秒）"),
        ("95% / 90%", "雲端助理 40 題工具選對／任務完成"),
        ("302 / 302", "自動化測試＋T1–T21 瀏覽器實機驗收"),
    ]
    for i, (num, lbl) in enumerate(kpis):
        yy = 1.5 + i * 1.03
        rect(s, 9.35, yy, 3.05, 0.9, NAVY_3, radius=0.1)
        text(s, 9.52, yy + 0.06, 2.8, 0.45, (num, 21, True, WHITE), margin=0)
        text(s, 9.52, yy + 0.52, 2.8, 0.3, (lbl, 10.5, False, ICE), margin=0)


# ---------------------------------------------------------------------------
# 2 背景
# ---------------------------------------------------------------------------

def s_background(d: Deck) -> None:
    s = d.new("bg", "工廠無紋理零件點交：四大痛點與對應設計", "01 背景",
              notes="四個痛點各對應一個設計解法；強調不把辨識結果直接當成點交結論。")
    pains = [
        ("外觀無紋理、極易混淆", "單色金屬／塑膠射出件差異只在孔位、凸緣與比例，人工目視點交費時又容易出錯。",
         "DINOv2 自監督特徵＋前景緊密裁切，直接比對幾何細節", BLUE, BLUE_L),
        ("類別頻繁新增、樣本極少", "新料號上線常只有 3～5 張照片；監督式偵測每次都要重新標註與訓練，維運成本過高。",
         "純推論 1-NN 逐樣本比對＋LOO 自適應門檻，加照即上線", TEAL, TEAL_L),
        ("點交結果須負現場責任", "密集遮擋場景難免漏框或誤框；若把模型輸出直接當成點交結論，就會造成錯料。",
         "高召回候選＋現場人工確認更正／補登＋時間戳雙軌紀錄", AMBER, AMBER_L),
        ("對話代理的安全風險", "語言模型若擅自寫入資料庫、繞過停用工具或外洩金鑰，產線就無法放心使用。",
         "MCP 8 工具守衛＋寫入強制核准＋跨工具阻斷＋Fernet 加密", VIOLET, VIOLET_L),
    ]
    cw, ch = 6.07, 2.78
    for i, (t, pain, sol, col, light) in enumerate(pains):
        x = MX + (i % 2) * (cw + 0.29)
        y = 1.12 + (i // 2) * (ch + 0.24)
        rect(s, x, y, cw, ch, CARD_2, line=LINE, radius=0.05)
        num = rect(s, x + 0.22, y + 0.22, 0.5, 0.5, col, radius=0.5, shape=MSO_SHAPE.OVAL)
        label_shape(num, str(i + 1), 16, True, WHITE)
        text(s, x + 0.86, y + 0.2, cw - 1.05, 0.55, (t, 18, True, NAVY), anchor=MSO_ANCHOR.MIDDLE, margin=0)
        text(s, x + 0.25, y + 0.88, cw - 0.5, 0.78, (pain, 13.5, False, TEXT), margin=0, line_spacing=1.18)
        box = rect(s, x + 0.22, y + 1.72, cw - 0.44, 0.84, light, radius=0.12)
        label_shape(box, "解法｜" + sol, 13.5, True, col, align=PP_ALIGN.LEFT)


# ---------------------------------------------------------------------------
# 3–5 架構、方法、技術選用
# ---------------------------------------------------------------------------

def s_architecture(d: Deck) -> None:
    s = d.new("arch", "六層系統架構：44 個元件與資料流", "02 架構｜互動式架構圖",
              notes="由上而下說明六層；強調純視覺層不存取資料庫、MCP 雙傳輸、金鑰 Fernet 加密。"
                    "點右下按鈕可開互動版，點選任一元件醒目標示上下游資料流。")
    img = trim_margin(FIG_DIR / "architecture.png")
    picture_fit(s, img, MX, 0.98, SW - 2 * MX, 6.06)
    text(s, MX, 7.08, 8.25, 0.34,
         [[("重點　", 11, True, CYAN), ("44 個元件｜React 18＋FastAPI＋MCP＋三個本機視覺模型＋PostgreSQL 16／pgvector", 11, False, TEXT)]],
         anchor=MSO_ANCHOR.MIDDLE, margin=0)
    link_button(s, 8.85, 7.07, 2.65, 0.34, "開啟互動版架構圖 ↗", "architecture.html", size=11)


def s_pipeline(d: Deck) -> None:
    s = d.new("arch", "純推論、免訓練的開放集零件視覺管線", "02 方法",
              notes="五階段全部使用公開預訓練權重、零微調；新增類別只需加照片並經人工核准。")
    steps = [
        ("STEP 1 零件定位", "OWLv2", ["門檻 0.24、三組通用提示詞", "停用低分包含抑制", "移除群組大框", "長邊上限 2000 畫素"], BLUE),
        ("STEP 2 輪廓遮罩", "MobileSAM", ["定位框作為提示", "前景緊密裁切去黑邊", "thr=25、margin=5%", "對齊場景與樣本尺度"], TEAL),
        ("STEP 3 影像特徵", "DINOv2", ["ViT-S/14（384 維）預設", "可切 ViT-B/14（768 維）", "L2 正規化", "15.01 ms／張（S/14）"], VIOLET),
        ("STEP 4 開放集判定", "1-NN＋LOO", ["逐樣本最大相似度", "LOO 第 5 百分位門檻", "上限 0.90；單張 0.75", "寬限 0.05 判不確定"], AMBER),
        ("STEP 5 未見聚類", "向量分群", ["≥ 0.80 歸入同一候選", "記錄最相近已知類別", "≥ 0.85 送審預檢攔截", "核准即重算門檻"], ROSE),
    ]
    cw, gap = 2.33, 0.145
    for i, (st, mod, lines, col) in enumerate(steps):
        x = MX + i * (cw + gap)
        rect(s, x, 1.1, cw, 3.0, CARD_2, line=col, line_pt=1.4, radius=0.06)
        head = rect(s, x, 1.1, cw, 0.5, col, radius=0.18)
        label_shape(head, st, 13, True, WHITE)
        text(s, x + 0.1, 1.7, cw - 0.2, 0.42, (mod, 17, True, NAVY), align=PP_ALIGN.CENTER, margin=0)
        text(s, x + 0.14, 2.18, cw - 0.28, 1.85, [[(ln, 12, False, TEXT)] for ln in lines],
             align=PP_ALIGN.CENTER, margin=0, space_after=3)

    lifts = [("單件分類準確率", "89.38% → 97.71%", "+8.33 個百分點", BLUE, BLUE_L),
             ("場景裁切準確率", "47.36% → 70.06%", "+22.70 個百分點（尺度對齊）", TEAL, TEAL_L),
             ("單件開集 AUROC", "0.7609 → 0.9673", "+0.2064", VIOLET, VIOLET_L)]
    lw = (SW - 2 * MX - 2 * 0.25) / 3
    for i, (lbl, val, dlt, col, light) in enumerate(lifts):
        x = MX + i * (lw + 0.25)
        rect(s, x, 4.4, lw, 1.7, light, radius=0.08)
        text(s, x + 0.22, 4.52, lw - 0.4, 0.36, (lbl, 13.5, True, NAVY), margin=0)
        text(s, x + 0.22, 4.9, lw - 0.4, 0.62, (val, 27, True, col), margin=0)
        text(s, x + 0.22, 5.58, lw - 0.4, 0.36, (dlt, 12.5, False, TEXT), margin=0)
    text(s, MX, 6.3, SW - 2 * MX, 0.6,
         ("誠實註記：改良幅度來自 cls_scores.json 之 64 組設定選型比較（DINOv2 ViT-S/14、無 TTA、使用全部評測集），"
          "屬方法選型結果，非獨立保留集無偏估計。", 12, True, AMBER),
         margin=0, line_spacing=1.15)
    footer_note(s, "模組：backend/app/vision/{locate, segment, foreground, embed, classify, cluster, registry}.py（不存取資料庫與 API）")


def s_tech(d: Deck) -> None:
    s = d.new("arch", "為何選 DINOv2、OWLv2、MobileSAM、pgvector 與 MCP", "02 技術選用",
              notes="左上：影像特徵骨幹在 1／3／5／24-shot 的實測，少樣本才是 DINOv2 的優勢情境，"
                    "5-shot 僅差 1 張、24-shot ResNet50 反而較高，不宣稱全面勝出。右上：五種定位做法，"
                    "設定一律依 tune 切分 F1 選定。下方：其餘系統元件之選用理由與取捨。")
    # 左上：骨幹 × shot 數群組直條圖
    lw = 5.85
    rect(s, MX, 1.0, lw, 2.92, CARD, radius=0.05)
    text(s, MX + 0.15, 1.05, lw - 0.3, 0.3,
         ("影像特徵｜480 張已知單件，相同前處理與 1-NN 比對（E1／E2）", 11, True, MUTED), margin=0)
    column_chart(s, MX + 0.12, 1.36, lw - 0.24, 2.2, ["1-shot", "3-shot", "5-shot", "24-shot"], [
        ("DINOv2 ViT-S/14（預設）", CYAN, [53.96, 92.92, 95.63, 97.71]),
        ("DINOv2 ViT-B/14", BLUE, [54.38, 94.38, 95.63, 97.71]),
        ("ResNet50 監督式", MUTED, [45.83, 88.33, 95.42, 98.13]),
    ], ymin=40, ymax=100, step=20, label_size=8, legend_size=9.5)
    text(s, MX + 0.15, 3.56, lw - 0.3, 0.34,
         ("少樣本優勢明顯；5-shot 僅差 1 張（459 對 458），24-shot ResNet50 較高。預設 ViT-S/14：準確率與 B/14 相同、萃取 15.01 對 37.29 ms。",
          9, False, TEXT), margin=0, line_spacing=1.05)

    # 右上：零件定位做法比較
    rx = MX + lw + 0.2
    rw = SW - MX - rx
    text(s, rx, 1.0, rw, 0.3, ("零件定位｜report 150 張；設定一律依 tune 切分 F1 選定", 11, True, MUTED), margin=0)
    det_rows = [
        ("OWLv2（採用）", "0.8189", "63.10%", "80.10%", "0.7059", "1.05", "1106.3"),
        ("Grounding DINO（tiny）", "0.7981", "64.68%", "74.60%", "0.6929", "1.48", "711.3"),
        ("OWL-ViT（原預設）", "0.6747", "56.55%", "69.43%", "0.6233", "1.67", "103.3"),
        ("OWL-ViT 分塊推論", "0.6572", "57.84%", "63.37%", "0.6048", "2.25", "481.8"),
        ("MobileSAM 自動遮罩", "0.2397", "62.60%", "13.39%", "0.2206", "27.21", "7856.1"),
    ]
    simple_table(s, rx, 1.32, [1.98, 0.76, 0.78, 0.78, 0.72, 0.68, 0.68],
                 ["做法", "tune F1", "召回", "精確", "F1", "FP／張", "ms"], det_rows,
                 head_h=0.33, row_h=0.33, size=9.5, head_size=10, pick_rows=(0,),
                 mono_cols=(1, 2, 3, 4, 5, 6), center_from=1)
    text(s, rx, 3.36, rw, 0.56,
         ("OWLv2 之 tune F1 最高、精確率與 F1 最佳、每張誤報最少；耗時約 OWL-ViT 的 10.7 倍，仍符合每張 2 秒目標（E8 1.328 秒）。"
          "Grounding DINO 召回略高但精確率低；OWL-ViT 原門檻 0.10 召回僅 28.79%。", 9, False, TEXT),
         margin=0, line_spacing=1.05)

    # 下方：系統元件
    comp_rows = [
        ("遮罩分割", "MobileSAM", "原版 SAM", "以定位框為提示；載入只增加 48.88 MiB，平均 133.5 ms", "原版 SAM 未實測"),
        ("向量儲存", "PostgreSQL 16＋pgvector（HNSW）", "獨立向量資料庫", "向量與類別同庫，外鍵 CASCADE 與交易一致；刪樣本即重算門檻", "576 筆規模，大規模效能未驗證"),
        ("工具介面", "MCP（JSON-RPC 2.0，8 工具）", "各家 function calling", "五個對話模型共用同一組工具與 40 題評測；tools/list 即時隱藏停用工具", "須覆寫套件以依資料庫過濾（OQ-017）"),
        ("後端", "FastAPI＋SQLAlchemy＋Alembic", "—", "與 PyTorch 同一行程；SSE 推送步驟、非同步等待核准", "SSE 長連線曾占滿連線池（REC-023）"),
        ("前端", "React 18＋Vite＋TypeScript", "UI 元件庫", "六個畫面、SVG 疊加偵測框、零行內樣式", "樣式須自行維護"),
        ("對話模型", "雲端為預設、本機 Ollama 對照", "僅本機", "本機 CPU：qwen2.5:7b 逾時、3b 每題 23–28 秒且選對僅 50–55%；雲端 Claude 兩輪達標", "受 429／503 影響"),
        ("Skill 選用", "nemotron-3.5-embed-1b", "Google 文字向量", "兩類真實提問皆命中（0.5126、0.7049）", "Google 介面回 HTTP 400（OQ-024）"),
    ]
    simple_table(s, MX, 4.05, [1.0, 2.55, 1.55, 4.65, 2.68],
                 ["項目", "採用", "對照方案", "選用理由（實測依據）", "取捨與限制"], comp_rows,
                 head_h=0.32, row_h=0.38, size=9, head_size=10)


# ---------------------------------------------------------------------------
# 6 資料庫
# ---------------------------------------------------------------------------

def s_er(d: Deck) -> None:
    s = d.new("db", "PostgreSQL 16＋pgvector：26 張資料表", "03 資料庫｜互動式 ER 模型",
              notes="五個群組分色；三組 M:N 以複合主鍵關聯表實現；向量依維度分表並建 HNSW 餘弦索引。")
    img = trim_margin(FIG_DIR / "er-diagram.png")
    _, _, w, _ = picture_fit(s, img, MX, 0.98, 10.2, 6.06, halign="left")
    cx = MX + w + 0.25
    cw = SW - MX - cx
    badges = [("26", "張資料表", "19 業務表＋6 向量表＋版本表", BLUE),
              ("3", "組 M:N", "工單明細／候選照片／評測結果", TEAL),
              ("4", "個 HNSW", "384／768 維向量餘弦索引", VIOLET),
              ("17", "個 CHECK", "狀態值、相似度區間等具名約束", AMBER)]
    for i, (num, unit, sub, col) in enumerate(badges):
        y = 1.0 + i * 1.28
        rect(s, cx, y, cw, 1.18, CARD, radius=0.08)
        text(s, cx + 0.14, y + 0.06, cw - 0.26, 0.58,
             [[(num, 28, True, col), (" " + unit, 13, True, NAVY)]], margin=0)
        text(s, cx + 0.14, y + 0.64, cw - 0.26, 0.5, (sub, 10.5, False, TEXT), margin=0)
    link_button(s, cx, 6.22, cw, 0.42, "開啟互動版 ER 模型 ↗", "er-diagram.html", size=11.5)
    footer_note(s, "0002 遷移新增 confirmed_at／counts／note｜刪對話保留檢驗與稽核（SET NULL）｜金鑰 BYTEA 密文", w=cx - MX - 0.2)


# ---------------------------------------------------------------------------
# 7–8 流程與 MCP
# ---------------------------------------------------------------------------

def s_workflow(d: Deck) -> None:
    s = d.new("flow", "場景點交／未見零件送審／MCP 工具治理", "04 流程｜互動式流程圖（三個分頁）",
              notes="三大核心流程並排：場景點交與人工確認（A1–A16）、未見零件送審與人工核准（B1–B15）、"
                    "MCP 工具治理與多輪代理執行（C1–C16）。點下方按鈕開啟互動版，可切換分頁、點步驟看對應程式。")
    flows = [("workflow.png", "流程一｜場景點交與人工確認", BLUE),
             ("workflow-2.png", "流程二｜未見零件送審與人工核准", TEAL),
             ("workflow-3.png", "流程三｜MCP 工具治理與多輪代理執行", VIOLET)]
    gap = 0.2
    cw = (SW - 2 * MX - 2 * gap) / 3
    for i, (fname, name, col) in enumerate(flows):
        x = MX + i * (cw + gap)
        pill(s, x, 1.0, cw, 0.4, name, col, WHITE, size=12.5)
        img = trim_margin(FIG_DIR / fname, pad=8)
        picture_fit(s, img, x, 1.5, cw, 5.05, valign="top")
    link_button(s, (SW - 3.0) / 2, 6.62, 3.0, 0.4, "開啟互動版流程圖 ↗", "workflow.html", size=12)
    footer_note(s, "互動版可切換三個分頁、點步驟看對應程式", w=4.2)


def s_mcp(d: Deck) -> None:
    s = d.new("flow", "MCP 8 工具與四大安全治理", "04 MCP",
              notes="JSON-RPC 2.0；伺服器 part-inspector；統一錯誤格式含白話原因與修正提示。")
    rows = [
        ("locate_parts", "唯讀", "image_id、find_mode、allow_downscale", "過大 → 縮小重試；no_parts_found 不猜測"),
        ("classify_parts", "唯讀", "inspection_id、expected_list_code", "工單工具停用時阻斷比對"),
        ("find_similar", "唯讀", "detection_id 或 sample_id", "HNSW 取最相近 5 張樣本"),
        ("get_expected_list", "唯讀", "code", "找不到時回最接近 3 個編號（T9）"),
        ("generate_report", "唯讀", "period 或起訖日", "含工單紀錄時檢查工具開關"),
        ("query_tool_calls", "唯讀", "status、tool_name、page", "分頁查詢失敗原因與提示"),
        ("propose_class", "寫入", "candidate_id", "預檢相似度 < 0.85＋人工核准"),
        ("add_sample", "寫入", "detection_id、class_id", "人工核准後才寫入"),
    ]
    tw = 8.35
    tbl = s.shapes.add_table(len(rows) + 1, 4, Inches(MX), Inches(1.05), Inches(tw), Inches(5.6)).table
    widths = [2.0, 0.75, 2.75, 2.85]
    for j, cwid in enumerate(widths):
        tbl.columns[j].width = Inches(cwid)
    heads = ["工具", "性質", "主要輸入參數", "預檢與自動修正提示"]
    for j, htxt in enumerate(heads):
        c = tbl.cell(0, j)
        c.fill.solid()
        c.fill.fore_color.rgb = NAVY
        c.vertical_anchor = MSO_ANCHOR.MIDDLE
        p = c.text_frame.paragraphs[0]
        r = p.add_run()
        r.text = htxt
        set_font(r, 12, True, WHITE)
    tbl.rows[0].height = Inches(0.48)
    for i, (name, kind, args, hint) in enumerate(rows, start=1):
        tbl.rows[i].height = Inches(0.64)
        is_write = kind == "寫入"
        for j, val in enumerate((name, kind, args, hint)):
            c = tbl.cell(i, j)
            c.fill.solid()
            c.fill.fore_color.rgb = (AMBER_L if is_write else (WHITE if i % 2 else CARD_2))
            c.vertical_anchor = MSO_ANCHOR.MIDDLE
            c.margin_left = c.margin_right = Inches(0.08)
            p = c.text_frame.paragraphs[0]
            r = p.add_run()
            r.text = val
            if j == 0:
                set_font(r, 12, True, NAVY, latin=FONT_MONO)
            elif j == 1:
                set_font(r, 12, True, AMBER if is_write else TEAL)
            else:
                set_font(r, 11, False, TEXT, latin=FONT_MONO if j == 2 else FONT_LATIN)

    gx = MX + tw + 0.25
    gw = SW - MX - gx
    govs = [("① 寫入強制人工核准", "held＋pending approval；未核准絕不寫入，逾時 10 分鐘視為拒絕", AMBER),
            ("② 跨工具停用阻斷", "tools/list 動態過濾；classify／report 同步檢查工單開關", BLUE),
            ("③ 同步驟 3 次上限", "第 4 次回 max_retries_exceeded 並停下說明", VIOLET),
            ("④ 零金鑰外洩", "Fernet 加密、遞迴遮罩；MCP 不曝露讀金鑰或刪除工具", TEAL)]
    for i, (t, b, col) in enumerate(govs):
        y = 1.05 + i * 1.42
        rect(s, gx, y, gw, 1.3, CARD, radius=0.08)
        text(s, gx + 0.16, y + 0.1, gw - 0.3, 0.36, (t, 14, True, col), margin=0)
        text(s, gx + 0.16, y + 0.5, gw - 0.3, 0.78, (b, 12, False, TEXT), margin=0, line_spacing=1.12)
    footer_note(s, "JSON-RPC 2.0｜伺服器 part-inspector｜In-Process Bridge（預設）／stdio 子行程｜統一錯誤格式 {ok:false, code, error_reason, fix_hint}")


# ---------------------------------------------------------------------------
# 9–14 實機展示與展示樣本集
# ---------------------------------------------------------------------------

DEMOS = [
    ("單件辨識與多零件工單比對", [
        ("t01.png", "T1｜單件辨識與相似檢索",
         "上傳單件照片問「這是什麼零件？」：框出類別 48（約 96%），列出同類另兩張樣本（91%、85%）與易混淆的類別 47（87%）；"
         "未提供工單故整體標「不確定」，只稱類別編號、不臆測名稱。"),
        ("t02.png", "T2｜場景與工單 W-0006 比對",
         "結論「與工單 W-0006 不相符」：照片找到 3 個、工單應有 5 個，逐類列出類別 29、30 各缺 1、類別 33 需 2 找到 1，"
         "另有 1 個沒看過的零件；提醒結果可能有遺漏、請現場人工複核。")]),
    ("照片框選「找出一樣的」與指定類別計數", [
        ("t15.png", "T15｜照片框選「找出一樣的」",
         "在右側照片點選一個零件按「找出一樣的」：綠框標出 2 個同類零件，助理附註範本搜尋可能有遺漏；"
         "對候選 399 詢問是否送審，並表明使用者表態前不會寫入。"),
        ("t16.png", "T16｜以類別 30 樣本為範例計數",
         "找到 1 個疑似類別 30 的零件（相似度約 0.79），系統仍標「不確定」要求人工判斷；"
         "此為 IoU ≥ 0.5 的成功案例，另一場景以類別 33 搜尋失敗的診斷保留於 OQ-026。")]),
    ("寫入人工核准卡與新類別核准管理", [
        ("stage-6-approval-pending.png", "寫入工具先暫停：人工核准卡",
         "要求把候選 42 建成新類別：步驟面板顯示「會修改類別資料，已先暫停」，右側核准卡說明核准後成為類別 76、"
         "最相近是類別 30，提供「核准建立」與「不建立」。"),
        ("stage-7-pending-list.png", "新類別核准：建立／併入／不建立",
         "集中列出 3 個待核准候選（含 2 張照片歸成同一群），附最相近已知類別相似程度，提供「核准，建立為類別 82」"
         "「其實是類別 29」與「不建立」三種決策。")]),
    ("點交人工確認、補登與樣本少於 3 張提醒", [
        ("stage11_confirm.png", "點交確認、漏檢補登與時間戳",
         "展開「確認／更正」可修改各類數量、補登漏檢類別、填寫備註；按「確認點交結果」後該列顯示「已確認 12/03 21:02」，"
         "其餘維持「待確認」，重新整理後仍正確回填。"),
        ("stage11_low_sample_tip.png", "樣本少於 3 張主動提醒",
         "類別 200 只有 1 張樣本，畫面提示補充不同角度照片以提升辨識穩定度；頂端統計類別、樣本、待核准與容易混淆的類別組合；"
         "類別只有編號且不重複使用。")]),
    ("工具安全開關與多模型設定評測", [
        ("stage-8-tools-overview.png", "助理能做的事：開關與失敗處理",
         "8 個動作標示「只讀取，不需核准」或「會修改資料，需要核准」並可個別停用；右側列出使用者拒絕、逾時、找不到工單、"
         "重試達上限的白話原因；下方為兩組 5 步驟流程。"),
        ("stage-9-evaluated.png", "模型設定：熱切換與一鍵評測",
         "本機與三家雲端模型切換、金鑰遮罩保存；每個模型可一鍵評測。誠實註記：此圖為階段 9 的 5 題快測畫面（80%／80%），"
         "最終成績以 40 題零洩題評測為準。")]),
]


def s_demos(d: Deck) -> None:
    for i, (title, items) in enumerate(DEMOS, start=1):
        s = d.new("demo", title, f"05 實機展示 {i}/5",
                  notes="實機截圖皆為 Playwright Chromium 驗收時擷取（docs/evidence/screenshots/）。")
        cw = (SW - 2 * MX - 0.3) / 2
        ih = cw / 1.5
        for j, (fname, cap, desc) in enumerate(items):
            x = MX + j * (cw + 0.3)
            picture_fit(s, SHOT_DIR / fname, x, 1.05, cw, ih)
            text(s, x, 1.05 + ih + 0.12, cw, 0.4, (cap, 16, True, NAVY), margin=0)
            text(s, x, 1.05 + ih + 0.54, cw, 1.2, (desc, 12, False, TEXT), margin=0, line_spacing=1.15)
        footer_note(s, "截圖來源：docs/evidence/screenshots/" + "、".join(f for f, _, _ in items))


def _sample_items() -> list[tuple[str, str, str, RGBColor]]:
    """回傳 30 張展示樣本 (檔名主幹, 編號, 標籤, 框色)，與 presentation.html 之 buildGallery 相同。"""
    known = [("01", 25), ("02", 26), ("03", 27), ("04", 28), ("05", 29), ("06", 30), ("07", 31), ("08", 32),
             ("09", 33), ("10", 34), ("11", 39), ("12", 43), ("13", 45), ("14", 47), ("15", 48)]
    items = [(f"{no}_known_cls{c}", no, f"類別 {c}", BLUE) for no, c in known]
    unseen = [("16", "A", 1), ("17", "A", 2), ("18", "A", 3), ("19", "B", 1), ("20", "B", 2), ("21", "B", 3),
              ("22", "C", 1), ("23", "C", 2), ("24", "D", 1), ("25", "D", 2)]
    items += [(f"{no}_unseen_{g}_view{v}", no, f"未見 {g}", GROUP_COLORS[g]) for no, g, v in unseen]
    items += [("26_scene_W0002", "26", "工單 W-0002", TEAL),
              ("27_scene_W0006", "27", "工單 W-0006", TEAL),
              ("28_scene_W0001", "28", "工單 W-0001", TEAL),
              ("29_edge_oversized", "29", "超大照片", AMBER),
              ("30_edge_blank", "30", "空白照片", AMBER)]
    return items


def s_samples(d: Deck) -> None:
    s = d.new("demo", "30 張展示樣本：已知、4 組未見類別、場景與邊界", "05 展示",
              notes="展示流程（真實後端）：01–15 已知單件；16 未見 A 判為未見並建立待審候選，送審核准後 17、18 同組其他視角即被辨識；"
                    "19、20 歸入同一候選；26–28 比對工單並現場確認、更正與補登；29 超大照片自動縮小重試；30 空白照片不臆測。"
                    "未見 A–D 分別為 T-LESS 物件 18、28、30、2。")

    # 10 × 3 縮圖格
    cols, gap = 10, 0.1
    tw = (SW - 2 * MX - (cols - 1) * gap) / cols
    lab_h = 0.24
    th = tw + lab_h
    y0 = 1.02
    for k, (stem, no, ans, col) in enumerate(_sample_items()):
        r, c = divmod(k, cols)
        x = MX + c * (tw + gap)
        y = y0 + r * (th + 0.08)
        rect(s, x, y, tw, th, WHITE, line=col, line_pt=2.5, radius=0.05)
        picture_fit(s, SAMPLE_DIR / f"{stem}.jpg", x + 0.05, y + 0.05, tw - 0.1, tw - 0.1, frame=None)
        text(s, x + 0.07, y + tw - 0.01, 0.4, lab_h, (no, 10, True, col, FONT_MONO),
             anchor=MSO_ANCHOR.MIDDLE, margin=0)
        text(s, x + 0.35, y + tw - 0.01, tw - 0.42, lab_h, (ans, 9.5, True, INK),
             align=PP_ALIGN.RIGHT, anchor=MSO_ANCHOR.MIDDLE, margin=0)

    # 下方：組成統計＋展示流程
    by = y0 + 3 * th + 2 * 0.08 + 0.14
    bh = 7.02 - by
    mix = [("15", "已知單件", BLUE, BLUE_L), ("10", "未見 A–D", VIOLET, VIOLET_L),
           ("3", "多零件場景", TEAL, TEAL_L), ("2", "邊界情境", AMBER, AMBER_L)]
    mw, mg = 0.98, 0.08
    chip_h = bh - 0.42
    for i, (num, lbl, col, light) in enumerate(mix):
        x = MX + i * (mw + mg)
        rect(s, x, by, mw, chip_h, light, radius=0.1)
        text(s, x, by + 0.06, mw, 0.5, (num, 22, True, col, FONT_MONO), align=PP_ALIGN.CENTER, margin=0)
        text(s, x, by + chip_h - 0.36, mw, 0.3, (lbl, 10, True, col), align=PP_ALIGN.CENTER, margin=0)
    # 框色圖例（未見 A–D 各一色）
    legend = [("已知", BLUE), ("未見 A", GROUP_COLORS["A"]), ("未見 B", GROUP_COLORS["B"]),
              ("未見 C", GROUP_COLORS["C"]), ("未見 D", GROUP_COLORS["D"]), ("場景", TEAL), ("邊界", AMBER)]
    lgw, lgg = 0.54, 0.053
    for i, (name, col) in enumerate(legend):
        sh = rect(s, MX + i * (lgw + lgg), by + bh - 0.3, lgw, 0.28, WHITE, line=col, line_pt=2.25, radius=0.3)
        label_shape(sh, name, 8.5, True, col)
    fx = MX + 4 * (mw + mg) + 0.14
    fw = SW - MX - fx
    rect(s, fx, by, fw, bh, CARD, radius=0.06)
    text(s, fx + 0.16, by + 0.06, fw - 0.3, 0.3, ("展示流程（真實後端）", 11.5, True, INK), margin=0)
    steps = ["上傳 01–15：框出零件並回覆類別與相似度（0.9368–0.9905）",
             "上傳 16（未見 A）：判為未見並建立待審候選",
             "送審→核准卡→核准建立新類別並重算門檻",
             "上傳同組 17、18：同一零件其他視角即被辨識（T5 實測 0.9818）",
             "連傳 19、20：歸入同一候選（同組相似度 0.9818 > 聚類門檻 0.80）",
             "上傳 26–28 比對工單，現場確認、更正與補登",
             "29 超大照片自動縮小重試；30 空白照片不臆測"]
    half = (fw - 0.4) / 2
    for col_i, chunk in enumerate((steps[:4], steps[4:])):
        base = 1 + col_i * 4
        text(s, fx + 0.16 + col_i * (half + 0.1), by + 0.38, half, bh - 0.42,
             [[(f"{base + j}  ", 9.5, True, CYAN), (t, 9.5, False, TEXT)] for j, t in enumerate(chunk)],
             margin=0, space_after=2, line_spacing=1.05)
    footer_note(s, "同組未見樣本以相同框色標示。場景 1 屬 tune、場景 2 與 6 屬 report 切分，展示不構成獨立測試。"
                   "來源：data/samples/demo_samples/ANSWER_KEY.md")


# ---------------------------------------------------------------------------
# 15–17 實驗成果
# ---------------------------------------------------------------------------

def s_exp_overview(d: Deck) -> None:
    s = d.new("exp", "實驗結果：總覽、表 7 目標與五模型兩輪評測", "06 實驗",
              notes="六合圖重點：(a) 5-shot 95.63% > ResNet50 95.42%，僅領先 1 張；24-shot ResNet50 98.13% 較高。"
                    "(b) 緊密裁切＋1-NN：單件 89.4→97.7%、場景 47.4→70.1%、AUROC 0.761→0.967。"
                    "(c) margin 0.05 只把 85 張已知改判不確定，未見檢出不變，故預設 0.0。"
                    "(d) OWLv2 召回 63.10%、精確率 80.10%、FP 1.05／張（依 tune 選參）。"
                    "(e) 平均 1328 ms、p95 1417 ms；常駐 727.88 MiB、峰值 2596.17 MiB。"
                    "(f) 兩輪：haiku 95.0/90.0→92.5/82.5、sonnet 95.0/82.5→95.0/90.0，皆達標且名次互換；qwen2.5:3b 50.0/32.5、55.0/35.0。"
                    "限制：E7 密集遮擋場景工單正確率僅 40.67%（61/150），因此最終數量由現場人工確認、更正與補登。")
    img = trim_margin(FIG_DIR / "exp_charts.png", pad=8)
    _, _, w, _ = picture_fit(s, img, MX, 1.0, 7.75, 4.86, halign="left", valign="top")

    cx = MX + w + 0.22
    cw = SW - MX - cx
    text(s, cx, 1.0, cw - 1.2, 0.34, ("計畫書表 7 六大量測目標", 13, True, NAVY), anchor=MSO_ANCHOR.MIDDLE, margin=0)
    pill(s, SW - MX - 1.15, 1.02, 1.15, 0.3, "6 / 6 達標", TEAL, WHITE, size=11)
    goals = [
        ("1｜5-shot 分類 ≥ 85% 且高於 ResNet50", "95.63%", "459/480 ＞ ResNet50 95.42%（458/480）"),
        ("2｜相似檢索 Top-1 ≥ 90%", "97.71%", "Top-1 469/480；Top-5 100.0%"),
        ("3｜已知誤判為未見 ≤ 10%", "0.83%", "ViT-S/14 4/480；ViT-B/14 0.63%"),
        ("4｜定位召回 ≥ 60%（report 150 張）", "63.10%", "636/1008；精確率 80.10%"),
        ("5｜≤ 2.0 秒／張、顯示記憶體 < 6 GB", "1.328 秒", "p95 1.417 秒；常駐 727.88 MiB"),
        ("6｜雲端 40 題 選對 ≥ 85%／完成 ≥ 80%", "95.0%／90.0%", "兩個 Claude 模型兩輪皆達標（run 55、69 最佳）"),
    ]
    gh, gg = 0.68, 0.06
    for i, (g, big, ev) in enumerate(goals):
        y = 1.42 + i * (gh + gg)
        rect(s, cx, y, cw, gh, CARD_2, line=LINE, radius=0.08)
        text(s, cx + 0.1, y + 0.05, cw - 1.55, 0.32, (g, 9.5, True, NAVY), margin=0, line_spacing=1.0)
        text(s, cx + cw - 1.5, y + 0.04, 1.4, 0.36, (big, 14, True, CYAN), align=PP_ALIGN.RIGHT, margin=0)
        text(s, cx + 0.1, y + 0.38, cw - 0.2, 0.28, (ev, 9, False, TEXT), margin=0)

    models = [
        ("claude-haiku-5-5", "選對 95.0%／92.5%", "完成 90.0%／82.5%", "run 55／68｜兩輪達標（使用中）", "ok"),
        ("claude-sonnet-5-5", "選對 95.0%／95.0%", "完成 82.5%／90.0%", "run 56／69｜兩輪達標", "ok"),
        ("gemini-3.5-flash-lite", "選對 67.5%／27.5%", "完成 57.5%／25.0%", "run 57／70｜限流與配額", "warn"),
        ("gemma-4-31b-it", "選對 0.0%＊／27.5%", "完成 0.0%／22.5%", "run 58／71｜服務失敗", "bad"),
        ("qwen2.5:3b（本機）", "選對 0.0%＊／50.0%", "完成 0.0%／32.5%", "run 59／66｜未達標", "bad"),
    ]
    style = {"ok": (TEAL_L, TEAL), "warn": (AMBER_L, AMBER), "bad": (ROSE_L, ROSE)}
    my, mh, mg = 6.0, 1.02, 0.15
    mw = (SW - 2 * MX - 4 * mg) / 5
    for i, (name, tc, cp, verdict, k) in enumerate(models):
        x = MX + i * (mw + mg)
        fill, col = style[k]
        rect(s, x, my, mw, mh, fill, radius=0.08)
        text(s, x + 0.1, my + 0.05, mw - 0.2, 0.26, (name, 10.5, True, NAVY, FONT_MONO), margin=0)
        text(s, x + 0.1, my + 0.31, mw - 0.2, 0.44, [[(tc, 9.5, False, TEXT)], [(cp, 9.5, False, TEXT)]],
             margin=0, line_spacing=1.0)
        text(s, x + 0.1, my + 0.75, mw - 0.2, 0.24, (verdict, 9, True, col), margin=0)
    footer_note(s, "五模型 A01–A40 各 8 題×5 類，with_skills=True；斜線前後為第一輪／第二輪。＊run 58／59 原始記為 17.5%，事後校正為 0.0%；"
                   "Google 兩模型兩輪皆受 429／503 影響，不代表模型能力；qwen 重複 run 67 為 55.0%／35.0%")


def s_fewshot(d: Deck) -> None:
    s = d.new("exp", "E1／E2 少樣本分類與 E4–E8 關鍵實測", "06 實驗",
              notes="1-shot DINOv2 明顯領先但三者都遠低於目標；3-shot 自監督特徵優勢最大；5-shot 達標但僅領先 1 張；"
                    "10-shot 差距縮小到數張之內；24-shot ResNet50 反而較高，不能概括為 DINOv2 全面勝出。")
    lw = 7.35
    rect(s, MX, 1.0, lw, 6.0, CARD, radius=0.04)
    text(s, MX + 0.2, 1.08, lw - 0.4, 0.32,
         ("480 張已知單件測試圖，準確率（%）；虛線＝表 7 目標 85%", 12, True, MUTED), margin=0)
    column_chart(s, MX + 0.15, 1.45, lw - 0.3, 3.75, ["1-shot", "3-shot", "5-shot", "10-shot", "24-shot"], [
        ("DINOv2 ViT-S/14", CYAN, [53.96, 92.92, 95.63, 96.25, 97.71]),
        ("DINOv2 ViT-B/14", BLUE, [54.38, 94.38, 95.63, 96.67, 97.71]),
        ("ResNet50（ImageNet）", TEAL, [45.83, 88.33, 95.42, 95.63, 98.13]),
    ], ymin=40, ymax=100, step=10, target=85, label_size=8)
    box = rect(s, MX + 0.2, 5.3, lw - 0.4, 0.62, CYAN_L, radius=0.12)
    label_shape(box, "5-shot（表 7 目標）：95.63%（459）＞ 95.42%（458），達標但僅領先 1 張，差距非常小。",
                12, True, INK, align=PP_ALIGN.LEFT)
    box = rect(s, MX + 0.2, 6.0, lw - 0.4, 0.62, AMBER_L, radius=0.12)
    label_shape(box, "24-shot：ResNet50 98.13%（471）反而高於 DINOv2 97.71%（469），不能概括為 DINOv2 全面勝出。",
                12, True, AMBER, align=PP_ALIGN.LEFT)
    text(s, MX + 0.2, 6.66, lw - 0.4, 0.3,
         ("單張特徵萃取：ViT-S/14 平均 15.01 ms、ViT-B/14 37.29 ms。來源：data/tless/eval_results.json", 9.5, False, MUTED),
         margin=0)

    cards = [
        ("E4 已知誤判為未見", "0.83%", "ViT-S/14 4/480；未見直接檢出 51.67%（62/120）", CARD, INK),
        ("E5 OWLv2 定位（report 150 張）", "63.10%", "召回 636/1008；精確率 80.10%；FP 1.05／張", CARD, INK),
        ("E6 二階段範例計數", "33.33%", "精確計數率（一階段 23.33%）；平均多算 1.57 → 0.05", CARD, INK),
        ("E7 場景工單比對", "40.67%", "61/150；漏框或誤框一個即整張錯 → 人工確認設計", AMBER_L, AMBER),
        ("E8 平均延遲", "1.328 秒", "定位 1144.5＋遮罩 133.5＋特徵 46.1＋分類 3.7 ms；p95 1.417 秒", CARD, INK),
        ("E8 顯示記憶體", "727.88 MiB", "三模型同時常駐；評測峰值 2596.17 MiB（總量 6143.88）", CARD, INK),
    ]
    cx = MX + lw + 0.22
    cw_all = SW - MX - cx
    cw = (cw_all - 0.18) / 2
    ch, cg = 1.88, 0.18
    for i, (hd, big, sub, fill, col) in enumerate(cards):
        x = cx + (i % 2) * (cw + 0.18)
        y = 1.0 + (i // 2) * (ch + cg)
        rect(s, x, y, cw, ch, fill, radius=0.07)
        text(s, x + 0.14, y + 0.1, cw - 0.26, 0.5, (hd, 10.5, True, MUTED), margin=0, line_spacing=1.05)
        text(s, x + 0.14, y + 0.58, cw - 0.26, 0.5, (big, 22, True, col), margin=0)
        text(s, x + 0.14, y + 1.1, cw - 0.26, 0.74, (sub, 9.5, False, TEXT), margin=0, line_spacing=1.1)


TESTS = ["已知單件辨識", "場景與工單 W-0006 比對", "未見零件詢問是否送審", "要求建立新類別",
         "核准後換角度重測：新類別 200 判為 known（0.9818）", "送審後按「不建立」",
         "過大照片（2160×1620）自動縮小重試", "空白照片回報 no_parts_found、不猜測",
         "不存在工單 W-9999 回報最接近三個編號", "停用查詢工單並驗證跨工具阻斷",
         "輸入雲端金鑰並讀取模型清單", "輸入錯誤金鑰之白話錯誤", "切換對話模型並評測後再對話",
         "重啟服務後資料、金鑰與模型設定保留", "點選零件「找出一樣的」", "指定類別範例計數（精準 1 框）",
         "既有零件要求建新類別被擋下（too_similar_to_existing）", "刪除非最後一張樣本",
         "最後一張樣本禁止刪除（409）", "刪除對話後檢驗、候選、類別與工具紀錄保留", "使用中模型之金鑰禁止移除"]


def s_engineering(d: Deck) -> None:
    s = d.new("exp", "302 項自動化測試＋T1–T21 瀏覽器實機驗收", "06 驗證",
              notes="左側為 pytest 全數通過與資料零汙染；右側 21 項 Playwright Chromium 端對端驗收全部通過。")
    lw = 3.7
    rect(s, MX, 1.0, lw, 2.0, BLUE_L, radius=0.07)
    text(s, MX + 0.2, 1.1, lw - 0.4, 0.3, ("stage-final-pytest.txt", 11, True, MUTED, FONT_MONO), margin=0)
    text(s, MX + 0.2, 1.42, lw - 0.4, 0.9, ("302 / 302", 42, True, BLUE), margin=0)
    text(s, MX + 0.2, 2.42, lw - 0.4, 0.4, ("302 passed, 13 warnings in 104.92s", 11.5, False, TEXT, FONT_MONO), margin=0)
    cards = [("資料零汙染", "測試前後 26 表列數快照逐位元一致（證明列數一致，不保證所有欄位未變）；評測模式寫入自動拒絕。"),
             ("Stage 11 與乾淨啟動", "驗收點交人工確認、備註回填、重新整理後保留與樣本少於 3 張提示；/api/health 回傳 db_connected=true、class_count=24。")]
    y = 3.18
    for t, b in cards:
        rect(s, MX, y, lw, 1.82, CARD, radius=0.07)
        text(s, MX + 0.2, y + 0.12, lw - 0.4, 0.36, (t, 14, True, INK), margin=0)
        text(s, MX + 0.2, y + 0.52, lw - 0.4, 1.25, (b, 11.5, False, TEXT), margin=0, line_spacing=1.15)
        y += 1.82 + 0.18

    rx = MX + lw + 0.25
    rw = SW - MX - rx
    rect(s, rx, 1.0, rw, 6.0, CARD, radius=0.04)
    text(s, rx + 0.2, 1.08, rw - 0.4, 0.34,
         ("Playwright Chromium 端對端驗收（verify_stage10_part1／part2）：全部通過", 12, True, MUTED), margin=0)
    cols, gap = 7, 0.1
    tw = (rw - 0.4 - (cols - 1) * gap) / cols
    th = 1.55
    for i, desc in enumerate(TESTS):
        r, c = divmod(i, cols)
        x = rx + 0.2 + c * (tw + gap)
        yy = 1.52 + r * (th + gap)
        rect(s, x, yy, tw, th, CARD_2, line=LINE, radius=0.08)
        text(s, x + 0.08, yy + 0.06, tw - 0.16, 0.34,
             [[(f"T{i + 1}", 13, True, INK, FONT_MONO), (" ✓", 12, True, TEAL)]], margin=0)
        text(s, x + 0.08, yy + 0.42, tw - 0.16, th - 0.48, (desc, 9.5, False, TEXT), margin=0, line_spacing=1.08)
    pill(s, rx + 0.2, 1.52 + 3 * (th + gap) + 0.04, 2.6, 0.38, "21 / 21 項全部通過", TEAL, WHITE, size=12)


# ---------------------------------------------------------------------------
# 18–19 價值與結論
# ---------------------------------------------------------------------------

def s_value(d: Deck) -> None:
    s = d.new("end", "創新價值與方法學誠實揭露", "07 價值",
              notes="左邊講價值，右邊主動揭露限制；強調不美化指標。")
    half = (SW - 2 * MX - 0.3) / 2
    rect(s, MX, 1.05, half, 5.9, TEAL_L, radius=0.04)
    text(s, MX + 0.25, 1.15, half - 0.5, 0.45, ("四大創新與實務價值", 17, True, TEAL), margin=0)
    values = [("方法創新", "前景緊密裁切對齊尺度＋1-NN 保留多視角＋LOO 類別專屬門檻，新料號零微調上線"),
              ("架構與工程", "MCP 標準協定解耦模型與工具、多模型熱切換與一鍵評測、prompts/*.md 外部化、302 項回歸測試"),
              ("現場人機安全", "高召回＋人工確認補登、寫入強制核准、跨工具停用阻斷、Fernet 加密"),
              ("低成本硬體", "6 GB 消費級顯示卡 1.328 秒／張、常駐 727.88 MiB，免標註免訓練，降低中小廠引進門檻")]
    vy = 1.72
    for hd, body in values:
        rect(s, MX + 0.22, vy, half - 0.44, 1.18, WHITE, radius=0.08)
        text(s, MX + 0.4, vy + 0.1, half - 0.8, 1.0,
             [[(hd, 13.5, True, INK), ("　" + body, 13, False, TEXT)]], margin=0, line_spacing=1.18)
        vy += 1.28

    x2 = MX + half + 0.3
    rect(s, x2, 1.05, half, 5.9, AMBER_L, radius=0.04)
    text(s, x2 + 0.25, 1.15, half - 0.5, 0.45, ("研究限制（主動揭露）", 17, True, AMBER), margin=0)
    limits = [
        ("分類設定於實驗集上選型", "cls_bench.py 比較 64 組設定時直接使用全部 600 張單件與 200 張場景裁切，未另切獨立驗證集；E1–E4 屬方法選型結果，不是獨立保留集的無偏估計。"),
        ("T-LESS 轉盤近鄰視角", "單件測試圖與最近樣本來自同一段轉盤序列，視角差中位數約 15°、最小 3.9°；單件分數相對真實產線偏樂觀。"),
        ("未見類挑選與開集極限", "未見類別 28、30 依規則挑選外觀較獨特者；未見直接檢出率 51.67%，高相似度新零件仍可能被判為已知。"),
        ("密集遮擋工單比對", "E7 report 150 張工單正確率 40.67%（61/150）；漏框或誤框一個即整張錯，故定位為「高召回輔助＋人工複核」。"),
        ("群組大框動機來源", "構想源自 T16（report 場景）失敗觀察；但門檻 0.24 與開關組合仍嚴格依 tune 5 場景 F1（0.8189 ＞ 0.8096）選定。"),
        ("雲端服務可用性", "Google 兩模型兩輪皆受 HTTP 429／503 與配額影響（run 57、58、70、71），保留原分不美化；qwen 第一輪未啟動，第二輪已重測取得真實分數。"),
        ("評測粒度與評分器版本", "A03、A11、A15 檢查條件為空、評分偏寬；錯誤狀態守衛於第一輪後補上（run 55、56 皆 0 次模型錯誤，不受影響），第二輪已保存題庫與評分器 SHA-256。"),
    ]
    text(s, x2 + 0.25, 1.68, half - 0.5, 5.2,
         [[(f"{i + 1}　{t}", 11.5, True, AMBER), ("　" + b, 10.5, False, TEXT)] for i, (t, b) in enumerate(limits)],
         margin=0, space_after=5, line_spacing=1.1)


def s_conclusion(d: Deck) -> None:
    s = d.new("end", dark=True, notes="收尾：三點結論、三點展望，接著 Q&A 與現場展示。")
    text(s, 0.75, 0.6, 11.8, 0.7, ("結論與後續展望", 32, True, WHITE), margin=0)
    half = 5.75
    for k, (title_t, col, items) in enumerate([
        ("專題總結", CYAN_BRIGHT, [
            "免訓練管線（OWLv2＋MobileSAM＋DINOv2 1-NN＋LOO）在 T-LESS 達成表 7 全部六項量測目標",
            "MCP 8 工具＋四大治理讓多模型可熱切換且受控，兩款雲端模型 40 題皆達標",
            "以人工確認、漏檢補登與強制核准補足遮擋極限；302 項測試＋T1–T21 確保品質"]),
        ("後續展望", rgb("5EEAD4"), [
            "建立獨立保留集與跨類別交叉驗證，以真實產線照片重新評估",
            "以 confirmed_counts 人工更正量化系統與現場差異，引導樣本補強",
            "評測題庫與評分器雜湊封存；研究定位靈敏度分級與本機 GPU 對話推論"]),
    ]):
        x = 0.75 + k * (half + 0.3)
        rect(s, x, 1.5, half, 3.6, NAVY_2, radius=0.05)
        text(s, x + 0.28, 1.65, half - 0.5, 0.45, (title_t, 18, True, col), margin=0)
        text(s, x + 0.28, 2.2, half - 0.5, 2.85,
             [[(f"{i + 1}  ", 13.5, True, col), (t, 13.5, False, WHITE)] for i, t in enumerate(items)],
             margin=0, space_after=10, line_spacing=1.18)
    rect(s, 0.75, 5.3, 11.8, 1.72, NAVY_3, line=rgb("3B7FA8"), radius=0.08)
    text(s, 1.0, 5.38, 11.3, 0.55, ("感謝聆聽｜歡迎提問與現場實機展示", 24, True, WHITE),
         align=PP_ALIGN.CENTER, anchor=MSO_ANCHOR.MIDDLE, margin=0)
    btns = [("互動架構圖 ↗", "architecture.html"), ("互動 ER 模型 ↗", "er-diagram.html"),
            ("互動流程圖 ↗", "workflow.html")]
    bw = [2.1, 2.1, 2.1, 1.7]
    x = 0.75 + (11.8 - sum(bw) - 0.25 * 3) / 2
    for (t, addr), w in zip(btns, bw):
        link_button(s, x, 6.0, w, 0.44, t, addr, fill=CYAN, size=12.5)
        x += w + 0.25
    back = pill(s, x, 6.0, bw[-1], 0.44, "回到封面", NAVY_3, WHITE, size=12.5, line=ICE)
    d.jump(back, 1)
    text(s, 1.0, 6.56, 11.3, 0.36, ("陳羿錦（P76154278）｜智慧製程系統（2026 秋季）期末專題", 12, False, ICE),
         align=PP_ALIGN.CENTER, anchor=MSO_ANCHOR.MIDDLE, margin=0)


def build() -> None:
    d = Deck()
    s_cover(d)          # 1
    s_background(d)     # 2
    s_architecture(d)   # 3
    s_pipeline(d)       # 4
    s_tech(d)           # 5
    s_er(d)             # 6
    s_workflow(d)       # 7
    s_mcp(d)            # 8
    s_demos(d)          # 9–13
    s_samples(d)        # 14
    s_exp_overview(d)   # 15
    s_fewshot(d)        # 16
    s_engineering(d)    # 17
    s_value(d)          # 18
    s_conclusion(d)     # 19
    out_arg = Path(sys.argv[sys.argv.index("--out") + 1]) if "--out" in sys.argv else OUT_PATH
    saved = d.save(out_arg)
    pics = sum(1 for sl in d.prs.slides for sh in sl.shapes if sh.shape_type == 13)
    rel = saved.relative_to(REPORT_DIR.parent.parent) if saved.is_relative_to(REPORT_DIR.parent.parent) else saved
    print(f"已輸出 {rel}"
          f"（{saved.stat().st_size:,} bytes，共 {len(d.prs.slides)} 頁，圖片 {pics} 張）")


if __name__ == "__main__":
    build()
