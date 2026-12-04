"""產生零件檢驗助理期末成果發表簡報（docs/report/presentation.pptx，16:9 大圖焦點＋原生互動連結版）。

設計重點：
1. 大圖優先：架構圖、ER 模型、實驗六合圖各自獨立滿版；三張流程圖以 PIL 自動切成上下兩段焦點圖，
   每段獨佔一頁並拉滿高度；實機截圖每頁最多 2 張大圖。
2. 原生互動：每頁頂部章節導覽膠囊（投影片內部跳轉）＋封面、架構、ER、流程與結論頁的互動網頁按鈕
   （architecture.html／er-diagram.html／workflow.html／presentation.html，同目錄相對路徑）。
3. 字型：中文 Microsoft JhengHei、西文 Segoe UI、程式碼 Consolas。
"""

from __future__ import annotations

import tempfile
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageChops, ImageEnhance, ImageFilter
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.oxml.ns import qn
from pptx.oxml.xmlchemy import OxmlElement
from pptx.util import Inches, Pt

REPORT_DIR = Path(__file__).resolve().parent
FIG_DIR = REPORT_DIR / "figures"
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


# 科技深藍＋純淨白＋青藍配色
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


Run = tuple  # (text, size, bold, color[, font])


def text(slide, x, y, w, h, paras, align=PP_ALIGN.LEFT, anchor=MSO_ANCHOR.TOP,
         space_after: float = 0, line_spacing: float = 1.12, margin: float = 0.04):
    """paras：字串、單一 run tuple，或 [段落=[run,...], ...]。run=(文字, 字級, 粗體, 顏色[, 字型])。"""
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


def link_button(slide, x, y, w, h, t, address: str, fill=CYAN, color=WHITE, size=12):
    sh = pill(slide, x, y, w, h, t, fill, color, size=size)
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


# ---------------------------------------------------------------------------
# PIL 影像前處理：去白邊、流程圖焦點切段
# ---------------------------------------------------------------------------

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


def _row_ink(gray: Image.Image, y: int) -> int:
    hist = gray.crop((0, y, gray.width, y + 1)).histogram()
    return sum(hist[:200])


def _header_end(gray: Image.Image) -> int:
    """偵測泳道標題列（高彩度色塊）的下緣。"""
    limit = int(gray.height * 0.08)
    end = 0
    for y in range(limit):
        if _row_ink(gray, y) > gray.width * 0.45:
            end = y
    return end + 12 if end else 0


def split_workflow(path: Path, cut_frac: float, window: float = 0.006) -> tuple[Path, Path]:
    """在 cut_frac 附近找出墨跡最少的橫向列切成上下兩段；下段補貼泳道標題列，並提高對比與銳利度。"""
    with Image.open(path) as src:
        im = src.convert("RGB")
    gray = im.convert("L")
    h = im.height
    lo, hi = int(h * (cut_frac - window)), int(h * (cut_frac + window))
    cut = min(range(lo, hi + 1), key=lambda yy: (_row_ink(gray, yy), abs(yy - h * cut_frac)))
    head = _header_end(gray)

    top = im.crop((0, 0, im.width, cut))
    body = im.crop((0, cut, im.width, h))
    gap = 10
    bottom = Image.new("RGB", (im.width, head + gap + body.height), im.getpixel((2, 2)))
    if head:
        bottom.paste(im.crop((0, 0, im.width, head)), (0, 0))
    bottom.paste(body, (0, head + gap))

    outs = []
    for tag, part in (("top", top), ("bottom", bottom)):
        part = ImageEnhance.Contrast(part).enhance(1.12)
        part = part.filter(ImageFilter.UnsharpMask(radius=1.4, percent=70, threshold=2))
        out = TMP_DIR / f"{path.stem}_{tag}.png"
        part.save(out)
        outs.append(out)
    return outs[0], outs[1]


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

    def finalize(self) -> None:
        first: dict[str, object] = {}
        for m in self.metas:
            if m.chapter and m.chapter not in first:
                first[m.chapter] = m.slide
        total = len(self.metas)
        for idx, m in enumerate(self.metas, start=1):
            if m.chapter:
                self._nav(m.slide, m.chapter, first)
            if m.footer:
                self._footer(m.slide, idx, total, m.dark)

    def _nav(self, slide, current: str, first: dict) -> None:
        text(slide, MX, 0.1, 3.6, 0.3, ("零件檢驗助理｜期末成果發表", 10, True, MUTED),
             anchor=MSO_ANCHOR.MIDDLE, margin=0)
        widths = {"flow": 1.28, "demo": 1.12, "exp": 1.12, "end": 1.12, "db": 0.98}
        gap = 0.07
        total_w = sum(widths.get(k, 0.86) for k, _ in CHAPTERS) + gap * (len(CHAPTERS) - 1)
        x = SW - MX - total_w
        for key, name in CHAPTERS:
            w = widths.get(key, 0.86)
            active = key == current
            sh = pill(slide, x, 0.1, w, 0.3, name,
                      NAVY if active else CARD, WHITE if active else TEXT,
                      size=10.5, bold=active, line=None if active else LINE)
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


def footer_note(slide, t: str, w: float = 8.6) -> None:
    text(slide, MX, 7.1, w, 0.3, (t, 10, False, MUTED), anchor=MSO_ANCHOR.MIDDLE, margin=0)


def card_title_body(slide, x, y, w, h, title_t, body, accent=NAVY, fill=CARD, title_size=14,
                    body_size=12, line=None):
    rect(slide, x, y, w, h, fill, line=line, radius=0.06)
    text(slide, x + 0.16, y + 0.1, w - 0.32, 0.4, (title_t, title_size, True, accent), margin=0)
    text(slide, x + 0.16, y + 0.5, w - 0.32, h - 0.58, [(body, body_size, False, TEXT)],
         margin=0, line_spacing=1.15)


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
# 各頁內容
# ---------------------------------------------------------------------------

def s_cover(d: Deck) -> None:
    s = d.new(None, dark=True, footer=False,
              notes="開場：一句話說明系統定位——免訓練視覺＋MCP 工具治理＋人工確認的零件點交助理。"
                    "可直接點右下角按鈕開啟互動網頁版簡報。")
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

    # 互動按鈕列
    text(s, 0.75, 5.88, 7.9, 0.3, ("放映中可直接點擊開啟互動網頁（需與本檔放在同一資料夾）", 11, False, ICE), margin=0)
    link_button(s, 0.75, 6.25, 2.7, 0.5, "▶ 互動網頁簡報", "presentation.html", fill=CYAN, size=13.5)
    link_button(s, 3.6, 6.25, 1.6, 0.5, "架構圖 →", "architecture.html", fill=NAVY_3, color=WHITE, size=12)
    link_button(s, 5.32, 6.25, 1.6, 0.5, "ER 模型 →", "er-diagram.html", fill=NAVY_3, color=WHITE, size=12)
    link_button(s, 7.04, 6.25, 1.6, 0.5, "流程圖 →", "workflow.html", fill=NAVY_3, color=WHITE, size=12)

    # 右側成果數值卡
    rect(s, 9.15, 0.85, 3.45, 5.9, NAVY_2, radius=0.05)
    text(s, 9.4, 1.0, 3.0, 0.4, ("核心成果一覽", 14, True, CYAN_BRIGHT), margin=0)
    kpis = [
        ("6 / 6 達標", "計畫書表 7 全部量測目標"),
        ("95.63%", "T-LESS 5-shot 免訓練分類"),
        ("1.285 秒", "GTX 1060 單張影像推論"),
        ("95% / 90%", "雲端助理 40 題選對／完成"),
        ("302 / 302", "自動化測試＋T1–T21 驗收"),
    ]
    for i, (num, lbl) in enumerate(kpis):
        yy = 1.5 + i * 1.03
        rect(s, 9.35, yy, 3.05, 0.9, NAVY_3, radius=0.1)
        text(s, 9.52, yy + 0.06, 2.8, 0.45, (num, 21, True, WHITE), margin=0)
        text(s, 9.52, yy + 0.52, 2.8, 0.3, (lbl, 11, False, ICE), margin=0)


def s_background(d: Deck) -> None:
    s = d.new("bg", "工廠無紋理零件點交：四大痛點與對應設計", "01 背景",
              notes="四個痛點各對應一個設計解法；強調不把辨識結果直接當成點交結論。")
    pains = [
        ("外觀無紋理、極易混淆", "單色金屬／塑膠件差異只在孔位與比例，人工目視點交費時易錯。",
         "DINOv2 自監督特徵＋前景緊密裁切，直接比對幾何細節", BLUE, BLUE_L),
        ("類別頻繁新增、樣本極少", "新料號常只有 3～5 張照片，監督式偵測每次都要重標重訓。",
         "純推論 1-NN 逐樣本比對＋LOO 自適應門檻，加照即上線", TEAL, TEAL_L),
        ("點交結果須負現場責任", "密集遮擋難免漏框誤框，模型輸出若直接當結論會造成錯料。",
         "高召回候選＋現場人工確認更正／補登＋時間戳雙軌紀錄", AMBER, AMBER_L),
        ("對話代理的安全風險", "語言模型若擅自寫入、繞過停用工具或外洩金鑰，無法上線。",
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
        text(s, x + 0.25, y + 0.88, cw - 0.5, 0.75, (pain, 13.5, False, TEXT), margin=0, line_spacing=1.18)
        box = rect(s, x + 0.22, y + 1.72, cw - 0.44, 0.84, light, radius=0.12)
        label_shape(box, "解法｜" + sol, 13.5, True, col, align=PP_ALIGN.LEFT)
    footer_note(s, "研究目的：免訓練少樣本＋開放集辨識、MCP 標準工具封裝、人工確認與人工核准兩條回饋迴路、以表 7 六項量測目標實測")


def s_architecture(d: Deck) -> None:
    s = d.new("arch", "六層系統架構：從前端操作到外部模型的完整資料流", "02 架構",
              notes="由上而下說明六層；強調純視覺層不存取資料庫、MCP 雙傳輸、金鑰 Fernet 加密。"
                    "點右下按鈕可開互動版，點選任一元件醒目標示上下游資料流。")
    img = trim_margin(FIG_DIR / "architecture.png")
    picture_fit(s, img, MX, 0.98, SW - 2 * MX, 6.06)
    text(s, MX, 7.08, 8.25, 0.34,
         [[("重點　", 11, True, CYAN), ("44 個元件｜React 18＋FastAPI＋MCP＋三個本機視覺模型＋PostgreSQL 16／pgvector", 11, False, TEXT)]],
         anchor=MSO_ANCHOR.MIDDLE, margin=0)
    link_button(s, 8.85, 7.07, 2.65, 0.34, "開啟互動版架構圖 →", "architecture.html", size=11)


def s_pipeline(d: Deck) -> None:
    s = d.new("arch", "純推論、免訓練的開放集零件視覺管線（五階段）", "02 方法",
              notes="五階段全部使用公開預訓練權重、零微調；新增類別只需加照片並經人工核准。")
    steps = [
        ("1 零件定位", "OWLv2", ["門檻 0.24、三組通用提示詞", "停用低分包含抑制", "移除群組大框", "長邊上限 2000 畫素"], BLUE),
        ("2 輪廓遮罩", "MobileSAM", ["定位框作為提示", "前景緊密裁切去黑邊", "thr=25、margin=5%", "對齊場景與樣本尺度"], TEAL),
        ("3 影像特徵", "DINOv2", ["ViT-S/14（384 維）", "可切 ViT-B/14（768 維）", "L2 正規化", "12.33 ms／張（S/14）"], VIOLET),
        ("4 開放集判定", "1-NN＋LOO", ["逐樣本最大相似度", "LOO 第 5 百分位門檻", "上限 0.90；單張 0.75", "寬限 0.05 判不確定"], AMBER),
        ("5 未見聚類", "向量分群", ["≥ 0.80 歸入同一候選", "記錄最相近已知類別", "≥ 0.85 送審預檢攔截", "核准即重算門檻"], ROSE),
    ]
    cw, gap = 2.33, 0.145
    for i, (st, mod, lines, col) in enumerate(steps):
        x = MX + i * (cw + gap)
        rect(s, x, 1.1, cw, 3.0, CARD_2, line=col, line_pt=1.4, radius=0.06)
        head = rect(s, x, 1.1, cw, 0.5, col, radius=0.18)
        label_shape(head, st, 14, True, WHITE)
        text(s, x + 0.1, 1.7, cw - 0.2, 0.42, (mod, 17, True, NAVY), align=PP_ALIGN.CENTER, margin=0)
        text(s, x + 0.14, 2.18, cw - 0.28, 1.85, [[(ln, 12, False, TEXT)] for ln in lines],
             align=PP_ALIGN.CENTER, margin=0, space_after=3)

    text(s, MX, 4.3, SW - 2 * MX, 0.4,
         ("免訓練改良幅度（DINOv2 ViT-S/14、無 TTA；基線＝原圖＋平均原型 → 本系統＝前景緊密裁切＋1-NN）", 14, True, NAVY),
         margin=0)
    lifts = [("單件分類準確率", "89.38% → 97.71%", "+8.33 個百分點", BLUE, BLUE_L),
             ("場景裁切準確率", "47.36% → 70.06%", "+22.70 個百分點（尺度對齊）", TEAL, TEAL_L),
             ("單件開集 AUROC", "0.7609 → 0.9673", "+0.2064", VIOLET, VIOLET_L)]
    lw = (SW - 2 * MX - 2 * 0.25) / 3
    for i, (lbl, val, dlt, col, light) in enumerate(lifts):
        x = MX + i * (lw + 0.25)
        rect(s, x, 4.8, lw, 1.55, light, radius=0.08)
        text(s, x + 0.22, 4.9, lw - 0.4, 0.36, (lbl, 13, True, NAVY), margin=0)
        text(s, x + 0.22, 5.26, lw - 0.4, 0.6, (val, 26, True, col), margin=0)
        text(s, x + 0.22, 5.88, lw - 0.4, 0.36, (dlt, 12, False, TEXT), margin=0)
    text(s, MX, 6.48, SW - 2 * MX, 0.5,
         ("誠實註記：上述比較來自 experiments/opt/out/cls_scores.json 之 64 組設定選型（使用全部評測集），屬方法選型結果，非獨立保留集無偏估計。", 11, False, AMBER),
         margin=0)
    footer_note(s, "模組：backend/app/vision/{locate, segment, foreground, embed, classify, cluster, registry}.py（不存取資料庫與 API）")


def s_er(d: Deck) -> None:
    s = d.new("db", "PostgreSQL 16＋pgvector：26 張資料表 ER 模型", "03 資料庫",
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
    link_button(s, cx, 6.22, cw, 0.42, "開啟互動版 ER 模型 →", "er-diagram.html", size=11.5)
    footer_note(s, "0002 遷移新增 confirmed_at／counts／note｜刪對話保留檢驗與稽核（SET NULL）｜金鑰 BYTEA 密文", w=cx - MX - 0.2)


WORKFLOWS = [
    # (檔名, 切點比例, 流程名稱, 上段標題, 上段重點, 下段標題, 下段重點)
    ("workflow.png", 0.5145, "流程一｜場景點交與人工確認",
     "照片 → 定位 → 遮罩 → 特徵 → 寫入（A1–A8）",
     [("A2–A3", "長邊 > 2000 畫素回 image_too_large，代理以 allow_downscale=true 重試（T7）"),
      ("A4", "OWLv2 門檻 0.24、移除群組大框"),
      ("A5f", "無有效框時僅暗底單件保底，否則 no_parts_found 不猜測（T8）"),
      ("A6–A8", "MobileSAM 緊密裁切 → DINOv2 384 維 → 寫入 inspection／detection")],
     "辨識 → 工單比對 → 白話回覆 → 人工確認（A9–A16）",
     [("A10", "跨工具守衛：工單比對需 get_expected_list 啟用（T10）"),
      ("A11", "1-NN＋LOO 門檻判 known／uncertain／unseen"),
      ("A14", "只稱「類別 N」，一律提醒結果待人工確認"),
      ("A15–A16", "更正數量、補登漏檢 → confirmed_at 時間戳，原判保留")]),
    ("workflow-2.png", 0.553, "流程二｜未見零件送審與人工核准",
     "unseen → 聚類 → 送審預檢（B1–B7）",
     [("B2–B3", "相似度 ≥ 0.80 歸入同一候選，寫入 candidate（pending）"),
      ("B4", "使用者未表態先詢問；已明確要求直接 propose_class"),
      ("B6", "預檢：與既有類別 ≥ 0.85 即回報太像、建議併入（T17）"),
      ("B7", "建立 held 的 tool_call＋pending 的 approval")],
     "核准卡 → 人工決策 → 即時重算（B8–B15）",
     [("B8", "核准卡／新類別核准畫面集中審核"),
      ("決策", "核准建類／其實是類別 N／不建立；逾 10 分鐘視為拒絕（T6）"),
      ("B10–B13", "緊密裁切保存樣本，即時重算原型與 LOO 門檻"),
      ("B14", "重新辨識確認：T5 類別 200 判為 known（0.9818）")]),
    ("workflow-3.png", 0.542, "流程三｜MCP 工具治理與多輪代理執行",
     "提示組裝 → 工具清單 → 前兩道守衛（C1–C7）",
     [("C2–C3", "每輪載入 prompts/01–03 與對話狀態，Skills 選 SOP"),
      ("C4", "tools/list 只公開已啟用工具"),
      ("守衛①", "工具停用（含跨工具依賴）→ tool_disabled"),
      ("守衛②", "同步驟連續失敗達 3 次 → max_retries_exceeded")],
     "讀寫分流 → 人工核准 → 稽核與回覆（C9–C16）",
     [("C9", "唯讀工具直接執行服務並寫入 tool_call 紀錄"),
      ("C10", "寫入工具先預檢，再建 held＋pending approval"),
      ("核准", "逾時＝拒絕；評測模式 auto_reject_write"),
      ("C15–C16", "依修正提示決定下一步；回覆不含工具名與 JSON")]),
]


def s_workflow_half(d: Deck, img: Path, flow_name: str, part: str, sub: str, points, idx: int) -> None:
    s = d.new("flow", f"{flow_name}（{part}）", f"04 流程 {idx}",
              notes=f"{flow_name}{part}：{sub}。完整互動版可點右下按鈕開啟 workflow.html，點步驟看對應程式。")
    col_w = 2.55
    _, _, w, _ = picture_fit(s, img, MX, 0.98, SW - 2 * MX - col_w - 0.22, 6.06, halign="left")
    cx = MX + w + 0.22
    cw = SW - MX - cx
    text(s, cx, 1.0, cw, 0.62, (sub, 13, True, NAVY), margin=0, line_spacing=1.1)
    y = 1.72
    ch = 1.06
    for head, body in points:
        rect(s, cx, y, cw, ch, CARD, radius=0.08)
        text(s, cx + 0.12, y + 0.06, cw - 0.24, 0.3, (head, 11.5, True, CYAN, FONT_MONO), margin=0)
        text(s, cx + 0.12, y + 0.34, cw - 0.24, ch - 0.38, (body, 10.5, False, TEXT), margin=0, line_spacing=1.08)
        y += ch + 0.1
    link_button(s, cx, 6.62, cw, 0.4, "開啟互動版流程圖 →", "workflow.html", size=11.5)
    footer_note(s, "圖：figures/" + ("workflow" if idx == 1 else f"workflow-{idx}") + ".png 自動切段放大；完整泳道圖見互動版")


def s_workflows(d: Deck) -> None:
    for idx, (fname, frac, name, t_sub, t_pts, b_sub, b_pts) in enumerate(WORKFLOWS, start=1):
        top, bottom = split_workflow(FIG_DIR / fname, frac)
        s_workflow_half(d, top, name, "上", t_sub, t_pts, idx)
        s_workflow_half(d, bottom, name, "下", b_sub, b_pts, idx)


def s_mcp(d: Deck) -> None:
    s = d.new("flow", "MCP 8 工具（6 唯讀＋2 受控寫入）與四大安全治理", "04 MCP",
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
    govs = [("① 寫入強制人工核准", "held＋pending approval，未核准絕不寫入；逾時 10 分鐘視為拒絕", AMBER),
            ("② 跨工具停用阻斷", "tools/list 動態過濾；classify／report 同步檢查工單開關", BLUE),
            ("③ 同步驟 3 次上限", "第 4 次回 max_retries_exceeded 並停止說明", VIOLET),
            ("④ 零金鑰外洩", "Fernet 加密、遞迴遮罩；MCP 不曝露讀金鑰或刪除工具", TEAL)]
    for i, (t, b, col) in enumerate(govs):
        y = 1.05 + i * 1.42
        rect(s, gx, y, gw, 1.3, CARD, radius=0.08)
        text(s, gx + 0.16, y + 0.1, gw - 0.3, 0.36, (t, 14, True, col), margin=0)
        text(s, gx + 0.16, y + 0.5, gw - 0.3, 0.78, (b, 12, False, TEXT), margin=0, line_spacing=1.12)
    footer_note(s, "統一錯誤格式 {ok:false, code, error_reason, fix_hint}；In-Process Bridge 為預設傳輸，亦可 stdio 子行程")


DEMOS = [
    ("T1 單件辨識 ＋ T2 多零件工單比對", [
        ("t01.png", "T1｜單件辨識與相似檢索",
         "框出類別 48（約 96%），列出同類樣本與易混淆的類別 47（87%）；只稱類別編號，不臆測名稱。"),
        ("t02.png", "T2｜場景與工單 W-0006 比對",
         "找到 3 個、應有 5 個：逐類列出短少，並標出 1 個沒看過的零件；提醒結果可能有遺漏、請人工複核。")]),
    ("T15 找出一樣的 ＋ T16 指定類別計數", [
        ("t15.png", "T15｜照片框選「找出一樣的」",
         "綠框標出 2 個同類零件，附註範本搜尋可能有遺漏；使用者表態前不做任何寫入。"),
        ("t16.png", "T16｜以類別 30 為範例計數",
         "找到 1 個疑似類別 30（相似度約 0.79），仍標「不確定」請人工判斷；另一場景失敗案例保留於 OQ-026。")]),
    ("寫入人工核准卡 ＋ 新類別核准管理", [
        ("stage-6-approval-pending.png", "寫入工具先暫停：人工核准卡",
         "提出新類別即暫停，右側核准卡說明將成為類別 76、最相近為類別 30；按「核准建立」才寫入。"),
        ("stage-7-pending-list.png", "新類別核准：建立／併入／不建立",
         "集中列出 3 個待核准候選（含 2 張照片聚成同群），附最相近已知類別，三種決策一鍵完成。")]),
    ("點交人工確認 ＋ 樣本少於 3 張提醒", [
        ("stage11_confirm.png", "點交確認、漏檢補登與時間戳",
         "可更正各類數量、新增漏檢類別並留備註；送出後顯示「已確認 12/03 21:02」，系統原判保留。"),
        ("stage11_low_sample_tip.png", "樣本少於 3 張主動提醒",
         "類別 200 只有 1 張樣本，提示補充不同角度照片；類別只有編號，編號不重複使用。")]),
    ("工具安全開關 ＋ 多模型設定評測", [
        ("stage-8-tools-overview.png", "助理能做的事：開關與失敗處理",
         "8 個動作標示讀寫與核准需求，可個別停用；右側列出拒絕、逾時、找不到工單、重試達上限的白話紀錄。"),
        ("stage-9-evaluated.png", "模型設定：熱切換與一鍵評測",
         "本機與三家雲端模型切換、金鑰遮罩保存。註：此圖為階段 9 的 5 題快測畫面，最終成績以 40 題評測為準。")]),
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
            text(s, x, 1.05 + ih + 0.14, cw, 0.42, (cap, 16, True, NAVY), margin=0)
            text(s, x, 1.05 + ih + 0.58, cw, 0.95, (desc, 12.5, False, TEXT), margin=0, line_spacing=1.18)
        footer_note(s, "截圖來源：docs/evidence/screenshots/" + "、".join(f for f, _, _ in items))


def s_exp_chart(d: Deck) -> None:
    s = d.new("exp", "視覺與助理評測實驗總覽（E1–E8＋五模型）", "06 實驗",
              notes="依序說明 a–f 六張子圖；特別點出 5-shot 僅領先 1 張、24-shot ResNet50 較高。")
    img = trim_margin(FIG_DIR / "exp_charts.png", pad=8)
    _, _, w, _ = picture_fit(s, img, MX, 0.98, 10.4, 6.06, halign="left")
    cx = MX + w + 0.22
    cw = SW - MX - cx
    notes = [("(a)", "5-shot 95.63% > ResNet50 95.42%，僅領先 1 張；24-shot ResNet50 98.13% 較高"),
             ("(b)", "緊密裁切＋1-NN：單件 89.4→97.7%、場景 47.4→70.1%"),
             ("(c)", "margin 0.05 只把 85 張已知改判不確定，故預設 0.0"),
             ("(d)", "OWLv2 召回 63.10%、精確率 80.10%、FP 1.05／張"),
             ("(e)", "平均 1.285 秒、p95 1.373 秒；常駐 727.88 MiB"),
             ("(f)", "haiku 95.0/90.0、sonnet 95.0/82.5、flash-lite 含 429")]
    y = 1.0
    for head, body in notes:
        rect(s, cx, y, cw, 0.92, CARD, radius=0.08)
        text(s, cx + 0.1, y + 0.05, cw - 0.2, 0.84,
             [[(head + " ", 11.5, True, CYAN), (body, 10.5, False, TEXT)]], margin=0, line_spacing=1.08)
        y += 1.0
    footer_note(s, "來源：data/tless/eval_results.json、docs/evidence/eval-40tasks-5models.json；向量原始檔 figures/exp_charts.svg",
                w=cx - MX - 0.2)


def s_table7(d: Deck) -> None:
    s = d.new("exp", "計畫書表 7：六大量測目標全部達標", "06 實驗",
              notes="六項皆附母數；第 3 項不代表所有未見零件都能檢出；第 5 項不含雲端助理往返。")
    goals = [
        ("1  5-shot 分類 ≥ 85%，且高於 ResNet50", "95.63%", "459/480 ＞ ResNet50 95.42%（458/480）", "僅領先 1 張；24-shot 97.71%"),
        ("2  相似檢索 Top-1 ≥ 90%", "97.71%", "Top-1 469/480；Top-5 100.0%", "ViT-B/14 相同"),
        ("3  已知誤判為未見 ≤ 10%", "0.83%", "ViT-S/14 4/480；ViT-B/14 0.63%", "非保證所有未見皆能檢出"),
        ("4  定位召回 ≥ 60%（report 150 張）", "63.10%", "636/1008；精確率 80.10%", "FP 1.05／張；tune 選參"),
        ("5  ≤ 2.0 秒／張、顯示記憶體 < 6 GB", "1.285 秒", "p95 1.373 秒；常駐 727.88 MiB", "峰值 2596.17 MiB；不含雲端往返"),
        ("6  雲端 40 題 選對 ≥ 85%／完成 ≥ 80%", "95.0% / 90.0%", "claude-haiku-5-5（run 55）", "平均 5.27 秒"),
    ]
    cw = (SW - 2 * MX - 2 * 0.25) / 3
    ch = 2.72
    for i, (g, big, ev, note) in enumerate(goals):
        x = MX + (i % 3) * (cw + 0.25)
        y = 1.08 + (i // 3) * (ch + 0.22)
        rect(s, x, y, cw, ch, CARD_2, line=LINE, radius=0.05)
        text(s, x + 0.2, y + 0.14, cw - 1.2, 0.62, (g, 12.5, True, NAVY), margin=0, line_spacing=1.1)
        pill(s, x + cw - 0.98, y + 0.16, 0.8, 0.34, "達標", TEAL, WHITE, size=12)
        text(s, x + 0.2, y + 0.82, cw - 0.4, 0.72, (big, 30, True, CYAN), margin=0)
        text(s, x + 0.2, y + 1.62, cw - 0.4, 0.4, (ev, 12, True, TEXT), margin=0)
        text(s, x + 0.2, y + 2.04, cw - 0.4, 0.55, (note, 11, False, MUTED), margin=0)
    footer_note(s, "限制：E7 密集遮擋場景工單正確率僅 40.67%（61/150）→ 因此採現場人工確認更正與補登設計", w=10.5)


def s_models(d: Deck) -> None:
    s = d.new("exp", "零洩題 SPEC A01–A40：五模型助理評測與工程驗證", "06 實驗",
              notes="五類各 8 題、with_skills=True、寫入自動拒絕；run 57–59 混合服務可用性，保留原分。")
    rows = [
        ("claude-haiku-5-5", "55", "95.0%（38/40）", "90.0%（36/40）", "5.27", "8/8・7/7・8/7・7/6・8/8", "達標（使用中）"),
        ("claude-sonnet-5-5", "56", "95.0%（38/40）", "82.5%（33/40）", "5.90", "8/8・6/6・8/7・8/7・8/5", "達標"),
        ("gemini-3.5-flash-lite", "57", "67.5%（27/40）", "57.5%（23/40）", "7.31", "8/7・3/3・3/1・5/4・8/8", "未達標（含 429）"),
        ("gemma-4-31b-it", "58", "0.0%（事後校正）", "0.0%（0/40）", "6.49", "全數服務錯誤", "連線失敗 503／429"),
        ("qwen2.5:3b（本機）", "59", "0.0%（事後校正）", "0.0%（0/40）", "0.55", "本機服務未連線", "連線失敗（未啟動）"),
    ]
    heads = ["受評模型", "run", "工具選對", "任務完成", "平均秒", "single・multi・write・refuse・recover", "判定"]
    widths = [2.35, 0.6, 1.65, 1.65, 0.85, 3.0, 2.33]
    tbl = s.shapes.add_table(len(rows) + 1, len(heads), Inches(MX), Inches(1.05), Inches(sum(widths)), Inches(3.0)).table
    for j, cwid in enumerate(widths):
        tbl.columns[j].width = Inches(cwid)
    for j, h in enumerate(heads):
        c = tbl.cell(0, j)
        c.fill.solid()
        c.fill.fore_color.rgb = NAVY
        c.vertical_anchor = MSO_ANCHOR.MIDDLE
        p = c.text_frame.paragraphs[0]
        p.alignment = PP_ALIGN.LEFT if j == 0 else PP_ALIGN.CENTER
        r = p.add_run()
        r.text = h
        set_font(r, 11.5, True, WHITE)
    tbl.rows[0].height = Inches(0.45)
    for i, row in enumerate(rows, start=1):
        tbl.rows[i].height = Inches(0.5)
        ok = row[6].startswith("達標")
        for j, val in enumerate(row):
            c = tbl.cell(i, j)
            c.fill.solid()
            c.fill.fore_color.rgb = TEAL_L if ok else (WHITE if i % 2 else CARD_2)
            c.vertical_anchor = MSO_ANCHOR.MIDDLE
            c.margin_left = c.margin_right = Inches(0.06)
            p = c.text_frame.paragraphs[0]
            p.alignment = PP_ALIGN.LEFT if j == 0 else PP_ALIGN.CENTER
            r = p.add_run()
            r.text = val
            if j == 0:
                set_font(r, 12, True, NAVY, latin=FONT_MONO)
            elif j == 6:
                set_font(r, 11.5, True, TEAL if ok else ROSE)
            else:
                set_font(r, 12 if j in (2, 3) else 11.5, j in (2, 3) and ok, TEXT)
    text(s, MX, 4.12, SW - 2 * MX, 0.62,
         [[("失敗說明　", 11, True, AMBER),
           ("haiku 未完成 A15、A23、A26、A27；sonnet 未完成 A15、A16、A23、A27、A33、A38、A39；flash-lite 的 A14–A21 共 8 題遇 HTTP 429。"
            "run 58／59 原始 JSON 記為 17.5%，係評分器未先阻斷錯誤狀態，已補守衛並事後校正為 0.0%，原始檔保留未改寫；兩者不代表模型能力。", 11, False, TEXT)]],
         margin=0, line_spacing=1.12)
    cards = [("302 / 302", "自動化測試通過", "104.92 秒；測試前後 26 表列數快照一致；評測模式寫入自動拒絕", BLUE),
             ("T1–T21", "瀏覽器實機驗收", "單件／場景／過大圖／空白圖／停用阻斷／核准與拒絕；Stage 11 點交確認", TEAL),
             ("727.88 MiB", "三模型同時常駐", "GTX 1060 6 GB（11.8%）；評測峰值 2596.17 MiB", VIOLET)]
    cw = (SW - 2 * MX - 2 * 0.25) / 3
    for i, (big, lbl, sub, col) in enumerate(cards):
        x = MX + i * (cw + 0.25)
        rect(s, x, 4.92, cw, 2.02, CARD, radius=0.07)
        text(s, x + 0.2, 5.02, cw - 0.4, 0.6, [[(big, 26, True, col), ("  " + lbl, 13, True, NAVY)]], margin=0)
        text(s, x + 0.2, 5.7, cw - 0.4, 1.15, (sub, 12, False, TEXT), margin=0, line_spacing=1.15)
    footer_note(s, "來源：docs/evidence/eval-40tasks-5models.json、eval-40tasks-app.log、stage-final-pytest.txt")


def s_value(d: Deck) -> None:
    s = d.new("end", "創新價值與方法學誠實揭露", "07 價值",
              notes="左邊講價值，右邊主動揭露限制；強調不美化指標。")
    half = (SW - 2 * MX - 0.3) / 2
    rect(s, MX, 1.05, half, 5.9, TEAL_L, radius=0.04)
    text(s, MX + 0.25, 1.15, half - 0.5, 0.45, ("四大創新與實務價值", 17, True, TEAL), margin=0)
    bullet_list(s, MX + 0.25, 1.72, half - 0.5, 5.1, [
        ("方法創新", "前景緊密裁切對齊尺度＋1-NN 保留多視角＋LOO 類別專屬門檻，新料號零微調上線"),
        ("架構與工程", "MCP 標準協定解耦模型與工具、多模型熱切換與一鍵評測、prompts/*.md 外部化、302 項回歸測試"),
        ("現場人機安全", "高召回＋人工確認補登、寫入強制核准、跨工具停用阻斷、Fernet 加密"),
        ("低成本硬體", "6 GB 消費級顯示卡 1.285 秒／張、常駐 727.88 MiB，免標註免訓練"),
    ], size=13.5, mark_color=TEAL, space=12)
    x2 = MX + half + 0.3
    rect(s, x2, 1.05, half, 5.9, AMBER_L, radius=0.04)
    text(s, x2 + 0.25, 1.15, half - 0.5, 0.45, ("研究限制（主動揭露）", 17, True, AMBER), margin=0)
    bullet_list(s, x2 + 0.25, 1.72, half - 0.5, 5.1, [
        ("選型偏差", "64 組設定在全部評測集上選型，E1–E4 非獨立保留集無偏估計"),
        ("轉盤近鄰視角", "測試與樣本同序列，視角差中位數約 15°，相對產線偏樂觀"),
        ("開集與工單極限", "未見直接檢出 51.67%；密集遮擋工單正確率 40.67%"),
        ("群組大框動機", "構想源自 report 場景失敗觀察，但參數仍依 tune F1 選定"),
        ("服務可用性", "run 57 遇 429、run 58／59 服務未就緒，保留原分不美化"),
        ("評分器版本", "A03、A11、A15 檢查條件為空；後續記錄題庫與評分器 SHA-256"),
    ], size=12.5, mark_color=AMBER, space=8)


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
        rect(s, x, 1.5, half, 3.75, NAVY_2, radius=0.05)
        text(s, x + 0.28, 1.65, half - 0.5, 0.45, (title_t, 18, True, col), margin=0)
        text(s, x + 0.28, 2.2, half - 0.5, 3.0,
             [[(f"{i + 1}  ", 13.5, True, col), (t, 13.5, False, WHITE)] for i, t in enumerate(items)],
             margin=0, space_after=10, line_spacing=1.18)
    rect(s, 0.75, 5.5, 11.8, 1.45, NAVY_3, radius=0.08)
    text(s, 1.0, 5.6, 11.3, 0.55, ("感謝聆聽｜歡迎提問與現場實機展示", 24, True, WHITE),
         align=PP_ALIGN.CENTER, anchor=MSO_ANCHOR.MIDDLE, margin=0)
    btns = [("▶ 互動網頁簡報", "presentation.html", CYAN), ("架構圖 →", "architecture.html", BLUE),
            ("ER 模型 →", "er-diagram.html", BLUE), ("流程圖 →", "workflow.html", BLUE)]
    bw = [2.6, 1.9, 1.9, 1.9]
    x = 0.75 + (11.8 - sum(bw) - 0.25 * 3) / 2
    for (t, addr, col), w in zip(btns, bw):
        link_button(s, x, 6.28, w, 0.46, t, addr, fill=col, size=12.5)
        x += w + 0.25


def build() -> None:
    d = Deck()
    s_cover(d)
    s_background(d)
    s_architecture(d)
    s_pipeline(d)
    s_er(d)
    s_workflows(d)
    s_mcp(d)
    s_demos(d)
    s_exp_chart(d)
    s_table7(d)
    s_models(d)
    s_value(d)
    s_conclusion(d)
    import sys
    out_arg = Path(sys.argv[sys.argv.index("--out") + 1]) if "--out" in sys.argv else OUT_PATH
    saved = d.save(out_arg)
    pics = sum(1 for sl in d.prs.slides for sh in sl.shapes if sh.shape_type == 13)
    rel = saved.relative_to(REPORT_DIR.parent.parent) if saved.is_relative_to(REPORT_DIR.parent.parent) else saved
    print(f"已輸出 {rel}"
          f"（{saved.stat().st_size:,} bytes，共 {len(d.prs.slides)} 頁，圖片 {pics} 張）")


if __name__ == "__main__":
    build()
