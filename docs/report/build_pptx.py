"""產生零件檢驗助理期末成果發表簡報（docs/report/presentation.pptx，16:9 寬螢幕）。"""

from __future__ import annotations

from pathlib import Path

from PIL import Image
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

FONT_CJK = "標楷體"
FONT_LATIN = "Times New Roman"


def set_run_font_pptx(run, size: float, bold: bool = False, color: RGBColor = RGBColor(0x1E, 0x29, 0x3B),
                      latin_font: str = FONT_LATIN, ea_font: str = FONT_CJK) -> None:
    run.font.name = latin_font
    run.font.size = Pt(size)
    run.font.bold = bold
    run.font.color.rgb = color
    rpr = run._r.get_or_add_rPr()
    for tag, face in (("a:ea", ea_font), ("a:cs", latin_font)):
        node = rpr.find(qn(tag))
        if node is None:
            node = OxmlElement(tag)
            rpr.append(node)
        node.set("typeface", face)

# 統一簡報配色
C_NAVY = RGBColor(0x0F, 0x29, 0x4A)
C_NAVY_DEEP = RGBColor(0x0B, 0x1D, 0x36)
C_BLUE = RGBColor(0x25, 0x63, 0xEB)
C_BLUE_LIGHT = RGBColor(0xEB, 0xF3, 0xFF)
C_TEAL = RGBColor(0x0D, 0x94, 0x88)
C_TEAL_LIGHT = RGBColor(0xEC, 0xFD, 0xF5)
C_AMBER = RGBColor(0xD9, 0x77, 0x06)
C_AMBER_LIGHT = RGBColor(0xFF, 0xF7, 0xED)
C_PURPLE = RGBColor(0x7C, 0x3A, 0xED)
C_PURPLE_LIGHT = RGBColor(0xF5, 0xF3, 0xFF)
C_ROSE = RGBColor(0xE1, 0x1D, 0x48)
C_ROSE_LIGHT = RGBColor(0xFF, 0xF1, 0xF2)
C_BG = RGBColor(0xF8, 0xFA, 0xFC)
C_WHITE = RGBColor(0xFF, 0xFF, 0xFF)
C_TEXT = RGBColor(0x1E, 0x29, 0x3B)
C_MUTED = RGBColor(0x64, 0x74, 0x8B)
C_BORDER = RGBColor(0xCB, 0xD5, 0xE1)
C_SOFT_LINE = RGBColor(0xE2, 0xE8, 0xF0)

TOTAL_SLIDES = 16


def new_prs() -> Presentation:
    prs = Presentation()
    prs.slide_width = Inches(13.333)
    prs.slide_height = Inches(7.5)
    prs.core_properties.title = "零件檢驗助理：系統架構與成果發表"
    prs.core_properties.author = "陳羿錦"
    prs.core_properties.subject = "智慧製程系統（2026 秋季）期末專題發表"
    prs.core_properties.comments = ""
    return prs


def set_bg(slide, color: RGBColor) -> None:
    fill = slide.background.fill
    fill.solid()
    fill.fore_color.rgb = color


def add_rect(slide, x: float, y: float, w: float, h: float, fill: RGBColor,
             line: RGBColor | None = None, line_pt: float = 1.0, rounded: bool = True):
    shape_type = MSO_SHAPE.ROUNDED_RECTANGLE if rounded else MSO_SHAPE.RECTANGLE
    sh = slide.shapes.add_shape(shape_type, Inches(x), Inches(y), Inches(w), Inches(h))
    if rounded and hasattr(sh, "adjustments") and len(sh.adjustments) > 0:
        sh.adjustments[0] = 0.06
    sh.fill.solid()
    sh.fill.fore_color.rgb = fill
    if line is None:
        sh.line.fill.background()
    else:
        sh.line.color.rgb = line
        sh.line.width = Pt(line_pt)
    sh.shadow.inherit = False
    return sh


def add_text(slide, x: float, y: float, w: float, h: float, text: str,
             size: float = 14, bold: bool = False, color: RGBColor = C_TEXT,
             align=PP_ALIGN.LEFT, font_name: str = FONT_LATIN, valign=MSO_ANCHOR.TOP):
    tb = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    tf = tb.text_frame
    tf.word_wrap = True
    tf.vertical_anchor = valign
    tf.margin_left = Inches(0.05)
    tf.margin_right = Inches(0.05)
    tf.margin_top = Inches(0.03)
    tf.margin_bottom = Inches(0.03)
    p = tf.paragraphs[0]
    p.alignment = align
    r = p.add_run()
    r.text = text
    set_run_font_pptx(r, size=size, bold=bold, color=color, latin_font=font_name, ea_font=FONT_CJK)
    return tb


def add_bullets(slide, x: float, y: float, w: float, h: float,
                items: list[tuple[str, str]], title_size: float = 13.5, body_size: float = 12.0,
                bullet_color: RGBColor = C_BLUE, space_after: float = 7):
    tb = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    tf = tb.text_frame
    tf.word_wrap = True
    tf.margin_left = Inches(0.04)
    tf.margin_right = Inches(0.04)
    tf.margin_top = Inches(0.02)
    tf.margin_bottom = Inches(0.02)
    for idx, (head, body) in enumerate(items):
        p = tf.paragraphs[0] if idx == 0 else tf.add_paragraph()
        p.space_after = Pt(space_after)
        p.line_spacing = 1.2
        r_dot = p.add_run()
        r_dot.text = "▸ "
        set_run_font_pptx(r_dot, size=title_size, bold=True, color=bullet_color)
        if head:
            r_h = p.add_run()
            r_h.text = head + ("：" if body else "")
            set_run_font_pptx(r_h, size=title_size, bold=True, color=C_NAVY)
        if body:
            r_b = p.add_run()
            r_b.text = body
            set_run_font_pptx(r_b, size=body_size, bold=False, color=C_TEXT)
    return tb


def add_image_fit(slide, img_path: Path, x: float, y: float, max_w: float, max_h: float,
                  border: bool = True) -> None:
    with Image.open(img_path) as im:
        w_px, h_px = im.size
    ratio = w_px / max(h_px, 1)
    if max_w / max(max_h, 0.01) > ratio:
        h = max_h
        w = h * ratio
    else:
        w = max_w
        h = w / ratio
    px = x + (max_w - w) / 2
    py = y + (max_h - h) / 2
    if border:
        add_rect(slide, px - 0.04, py - 0.04, w + 0.08, h + 0.08, C_WHITE, line=C_BORDER, line_pt=0.9, rounded=False)
    slide.shapes.add_picture(str(img_path), Inches(px), Inches(py), width=Inches(w), height=Inches(h))


def add_header_footer(slide, section_tag: str, title: str, slide_no: int) -> None:
    set_bg(slide, C_BG)
    # 頂部裝飾色條
    add_rect(slide, 0, 0, 13.333, 0.1, C_NAVY, rounded=False)
    add_rect(slide, 0, 0, 3.2, 0.1, C_BLUE, rounded=False)
    # 區段標籤膠囊
    badge = add_rect(slide, 0.55, 0.28, 2.35, 0.32, C_BLUE_LIGHT, line=C_BLUE, line_pt=0.8, rounded=True)
    badge.adjustments[0] = 0.45
    add_text(slide, 0.55, 0.28, 2.35, 0.32, section_tag, size=10.5, bold=True, color=C_BLUE,
             align=PP_ALIGN.CENTER, valign=MSO_ANCHOR.MIDDLE)
    # 頁面主標題
    add_text(slide, 3.05, 0.24, 9.75, 0.44, title, size=22, bold=True, color=C_NAVY, valign=MSO_ANCHOR.MIDDLE)
    # 細分隔線
    add_rect(slide, 0.55, 0.78, 12.23, 0.02, C_SOFT_LINE, rounded=False)
    # 頁尾
    add_rect(slide, 0.55, 7.08, 12.23, 0.015, C_SOFT_LINE, rounded=False)
    add_text(slide, 0.55, 7.12, 8.5, 0.3, "零件檢驗助理｜智慧製程系統（2026 秋季）期末專題成果發表",
             size=9.5, color=C_MUTED)
    add_text(slide, 11.4, 7.12, 1.38, 0.3, f"{slide_no} / {TOTAL_SLIDES}",
             size=9.5, bold=True, color=C_NAVY, align=PP_ALIGN.RIGHT)


def add_styled_table(slide, x: float, y: float, w: float, h: float,
                     headers: list[str], rows: list[list[str]],
                     col_widths: list[float] | None = None, font_size: float = 10.5) -> None:
    tbl_shape = slide.shapes.add_table(len(rows) + 1, len(headers), Inches(x), Inches(y), Inches(w), Inches(h))
    tbl = tbl_shape.table
    if col_widths:
        for i, cw in enumerate(col_widths):
            tbl.columns[i].width = Inches(cw)

    for j, htxt in enumerate(headers):
        cell = tbl.cell(0, j)
        cell.fill.solid()
        cell.fill.fore_color.rgb = C_NAVY
        cell.vertical_anchor = MSO_ANCHOR.MIDDLE
        p = cell.text_frame.paragraphs[0]
        p.alignment = PP_ALIGN.CENTER if j > 0 else PP_ALIGN.LEFT
        r = p.add_run()
        r.text = htxt
        set_run_font_pptx(r, size=font_size, bold=True, color=C_WHITE)

    for i, rdata in enumerate(rows):
        bg = C_WHITE if i % 2 == 0 else RGBColor(0xF1, 0xF5, 0xF9)
        for j, val in enumerate(rdata):
            cell = tbl.cell(i + 1, j)
            cell.fill.solid()
            cell.fill.fore_color.rgb = bg
            cell.vertical_anchor = MSO_ANCHOR.MIDDLE
            p = cell.text_frame.paragraphs[0]
            p.alignment = PP_ALIGN.CENTER if j > 0 else PP_ALIGN.LEFT
            r = p.add_run()
            r.text = val
            is_pass = val.startswith("達標")
            set_run_font_pptx(
                r,
                size=font_size - 0.5,
                bold=(j == 0 or is_pass),
                color=C_TEAL if is_pass else C_TEXT,
            )


def build_slides() -> None:
    prs = new_prs()
    blank = prs.slide_layouts[6]

    # =========================================================================
    # Slide 1: Hero Cover
    # =========================================================================
    s1 = prs.slides.add_slide(blank)
    set_bg(s1, C_NAVY_DEEP)
    add_rect(s1, 0, 0, 13.333, 0.16, C_BLUE, rounded=False)
    add_rect(s1, 0, 7.34, 13.333, 0.16, C_TEAL, rounded=False)
    # 右側裝飾幾何區塊
    add_rect(s1, 9.5, 0.85, 3.25, 5.75, C_NAVY, line=C_BLUE, line_pt=1.2, rounded=True)
    add_text(s1, 9.75, 1.15, 2.75, 0.4, "核心交付實績", size=14, bold=True, color=RGBColor(0x93, 0xC5, 0xFD))
    kpi_cover = [
        ("6 / 6 達標", "計畫書表 7 全部量測目標"),
        ("95.63%", "T-LESS 5-shot 免訓練分類"),
        ("1.285 秒", "GTX 1060 單張影像推論"),
        ("95% / 90%", "雲端助理 40 題選對／完成"),
        ("302 / 302", "自動化測試＋T1–T21 驗收"),
    ]
    for idx, (num, lbl) in enumerate(kpi_cover):
        yy = 1.7 + idx * 0.92
        add_rect(s1, 9.72, yy, 2.8, 0.78, RGBColor(0x16, 0x35, 0x5E), rounded=True)
        add_text(s1, 9.88, yy + 0.06, 2.5, 0.36, num, size=17, bold=True, color=C_WHITE)
        add_text(s1, 9.88, yy + 0.42, 2.5, 0.28, lbl, size=10.5, color=RGBColor(0xCB, 0xD5, 0xE1))

    # 左側標題群
    tag = add_rect(s1, 0.75, 1.0, 3.55, 0.42, RGBColor(0x1D, 0x4E, 0xD8), rounded=True)
    tag.adjustments[0] = 0.45
    add_text(s1, 0.75, 1.0, 3.55, 0.42, "智慧製程系統（2026 秋季）期末專題",
             size=12, bold=True, color=C_WHITE, align=PP_ALIGN.CENTER, valign=MSO_ANCHOR.MIDDLE)

    add_text(s1, 0.75, 1.65, 8.3, 1.1, "零件檢驗助理", size=44, bold=True, color=C_WHITE)
    add_text(s1, 0.75, 2.75, 8.3, 1.1,
             "以免訓練開放集視覺管線與 MCP 工具治理\n實現工廠零件點交之人機協作系統",
             size=21, bold=True, color=RGBColor(0x93, 0xC5, 0xFD))

    # 三大技術標籤
    pills = [
        ("純推論免訓練視覺", C_TEAL),
        ("MCP 8 工具安全治理", C_BLUE),
        ("人工確認＋強制核准", C_AMBER),
    ]
    for i, (ptxt, pcol) in enumerate(pills):
        px = 0.75 + i * 2.75
        pbox = add_rect(s1, px, 4.25, 2.55, 0.44, pcol, rounded=True)
        pbox.adjustments[0] = 0.45
        add_text(s1, px, 4.25, 2.55, 0.44, ptxt, size=12, bold=True, color=C_WHITE,
                 align=PP_ALIGN.CENTER, valign=MSO_ANCHOR.MIDDLE)

    add_rect(s1, 0.75, 5.15, 8.1, 0.02, RGBColor(0x33, 0x4E, 0x73), rounded=False)
    add_text(s1, 0.75, 5.38, 8.1, 0.42, "報告人：陳羿錦（學號 P76154278）", size=16, bold=True, color=C_WHITE)
    add_text(s1, 0.75, 5.85, 8.1, 0.4, "資料集：T-LESS 工業無紋理零件 ｜ 發表日期：2026 年 12 月",
             size=12.5, color=RGBColor(0xCB, 0xD5, 0xE1))

    # =========================================================================
    # Slide 2: 問題背景與現場痛點
    # =========================================================================
    s2 = prs.slides.add_slide(blank)
    add_header_footer(s2, "01 專題背景", "工廠無紋理零件點交的四大痛點與設計解法", 2)

    pains = [
        ("外觀無紋理、極易混淆", "金屬／塑膠射出件多為單色幾何件，差異僅在孔位與比例，人工目視點交費時易錯。",
         "解法：DINOv2 自監督視覺特徵＋前景緊密裁切，直接比對細節幾何。", C_BLUE, C_BLUE_LIGHT),
        ("類別頻繁新增、樣本極少", "新料號上線常僅有 3～5 張照片，傳統監督式偵測每次需重標與重訓，維運成本高。",
         "解法：純推論免訓練 1-NN 逐樣本比對＋LOO 自適應門檻，加照即上線。", C_TEAL, C_TEAL_LIGHT),
        ("點交結果須負現場責任", "密集遮擋場景難免漏框或誤框，若直接將模型輸出當點交結論，將導致錯料風險。",
         "解法：高召回候選＋現場人工確認更正／補登與時間戳雙軌紀錄。", C_AMBER, C_AMBER_LIGHT),
        ("對話代理之安全與治理風險", "語言模型若擅自寫入資料庫、繞過停用工具或外洩金鑰，無法於產線實際使用。",
         "解法：MCP 8 工具守衛＋寫入強制核准卡＋跨工具阻斷＋Fernet 加密。", C_PURPLE, C_PURPLE_LIGHT),
    ]
    for i, (t, desc, sol, col, bg) in enumerate(pains):
        col_i = i % 2
        row_i = i // 2
        cx = 0.55 + col_i * 6.22
        cy = 1.02 + row_i * 2.95
        add_rect(s2, cx, cy, 6.0, 2.72, C_WHITE, line=C_BORDER, line_pt=1.0)
        add_rect(s2, cx, cy, 0.14, 2.72, col, rounded=False)
        add_text(s2, cx + 0.3, cy + 0.16, 5.5, 0.4, f"痛點 {i + 1}｜{t}", size=16, bold=True, color=C_NAVY)
        add_text(s2, cx + 0.3, cy + 0.62, 5.45, 0.85, desc, size=12.5, color=C_TEXT)
        add_rect(s2, cx + 0.28, cy + 1.58, 5.48, 0.94, bg, line=col, line_pt=0.8)
        add_text(s2, cx + 0.42, cy + 1.66, 5.2, 0.8, sol, size=12, bold=True, color=col)

    # =========================================================================
    # Slide 3: 產品總覽與核心亮點
    # =========================================================================
    s3 = prs.slides.add_slide(blank)
    add_header_footer(s3, "02 產品總覽", "以純推論視覺＋MCP 治理打造可上線的人機協作點交系統", 3)

    # 上排 4 張 KPI 卡
    kpis = [
        ("95.63%", "5-shot 零件分類準確率", "高於 ResNet50（95.42%）；24-shot 97.71%", C_BLUE),
        ("1.285 秒", "單張影像平均推論時間", "p95 1.373 秒；三模型常駐 727.88 MiB", C_TEAL),
        ("95% / 90%", "雲端助理 40 題實測表現", "零洩題 SPEC A01–A40（5 類 × 8 題）", C_PURPLE),
        ("6 / 6 達標", "計畫書表 7 全部量測目標", "302 項自動測試＋T1–T21 實機驗收通過", C_AMBER),
    ]
    for i, (val, lbl, sub, col) in enumerate(kpis):
        kx = 0.55 + i * 3.11
        add_rect(s3, kx, 1.0, 2.9, 1.72, C_WHITE, line=C_BORDER, line_pt=1.0)
        add_rect(s3, kx, 1.0, 2.9, 0.1, col, rounded=False)
        add_text(s3, kx + 0.15, 1.18, 2.6, 0.55, val, size=26, bold=True, color=col)
        add_text(s3, kx + 0.15, 1.78, 2.6, 0.34, lbl, size=12.5, bold=True, color=C_NAVY)
        add_text(s3, kx + 0.15, 2.14, 2.6, 0.48, sub, size=10.5, color=C_MUTED)

    # 下方左右兩張產品特色卡
    add_rect(s3, 0.55, 2.95, 5.95, 3.92, C_WHITE, line=C_BORDER)
    add_text(s3, 0.78, 3.12, 5.5, 0.4, "六大前端操作畫面（全中文白話介面）", size=15.5, bold=True, color=C_NAVY)
    add_bullets(s3, 0.78, 3.6, 5.5, 3.1, [
        ("問助理", "自然語言＋照片提問、SSE 即時步驟、照片框選「找出一樣的」與核准卡"),
        ("零件類別", "僅以類別編號識別（不臆測名稱）、樣本少於 3 張主動提示補充"),
        ("新類別核准", "集中審核未見候選聚類：核准建類、併入既有類別或不建立"),
        ("檢驗紀錄", "依今日／本週／本月統計短少、匯出 CSV、現場確認更正與漏檢補登"),
        ("助理能做的事", "8 個 MCP 動作開關、最近失敗與處理、兩組五步驟標準作業流程"),
        ("模型設定", "本機 Ollama 與三家雲端模型熱切換、金鑰遮罩保存與一鍵 40 題評測"),
    ], title_size=12, body_size=11, space_after=6)

    add_rect(s3, 6.75, 2.95, 6.03, 3.92, C_WHITE, line=C_BORDER)
    add_text(s3, 6.98, 3.12, 5.6, 0.4, "四大工程架構設計原則", size=15.5, bold=True, color=C_NAVY)
    add_bullets(s3, 6.98, 3.6, 5.6, 3.1, [
        ("純視覺引擎嚴格隔離", "app/vision/ 不存取資料庫與 API，線上服務與 E1–E8 評測共用同一份程式"),
        ("模組化外部規則組裝", "prompts/01–03_*.md 每次對話動態載入，缺檔或空白即拒絕執行"),
        ("流程 Skills 約束步驟", "scene-inspection 與 add-class 五步 SOP，以文字向量匹配防跳步"),
        ("高可維護程式碼紀律", "全部 Python 檔案維持 ≤ 300 行，Alembic 版本遷移可完整升降版"),
    ], title_size=12.5, body_size=11.5, bullet_color=C_TEAL, space_after=11)

    # =========================================================================
    # Slide 4: 系統六層整體架構
    # =========================================================================
    s4 = prs.slides.add_slide(blank)
    add_header_footer(s4, "03 系統架構", "六大分層系統架構設計（附互動式架構圖）", 4)
    add_image_fit(s4, FIG_DIR / "architecture.png", 0.55, 0.94, 9.25, 5.95, border=True)

    add_rect(s4, 9.95, 0.94, 2.83, 5.95, C_WHITE, line=C_BORDER)
    add_text(s4, 10.12, 1.1, 2.5, 0.36, "架構核心亮點", size=14.5, bold=True, color=C_NAVY)
    add_bullets(s4, 10.12, 1.54, 2.5, 5.2, [
        ("前 後 端 解 耦", "React 18＋Vite 透過統一 API 與 SSE 串流串接 FastAPI"),
        ("MCP 雙傳輸", "預設 In-Process Bridge，亦支援獨立 stdio 子行程"),
        ("純 推 論 視 覺", "OWLv2、MobileSAM、DINOv2 本機權重，零微調"),
        ("多 模 型 熱 切", "Anthropic、Google、NVIDIA 與 Ollama 即時切換"),
        ("全 程 可 稽 核", "request_id 串接 API、工具呼叫與模型往返日誌"),
    ], title_size=11.5, body_size=10.5, space_after=10)

    # =========================================================================
    # Slide 5: 資料庫設計 ER Model & Schema
    # =========================================================================
    s5 = prs.slides.add_slide(blank)
    add_header_footer(s5, "04 資料庫設計", "PostgreSQL 16＋pgvector：26 張資料表 ER 模型與綱要", 5)
    add_image_fit(s5, FIG_DIR / "er-diagram.png", 0.55, 0.94, 8.9, 5.95, border=True)

    add_rect(s5, 9.6, 0.94, 3.18, 5.95, C_WHITE, line=C_BORDER)
    add_text(s5, 9.78, 1.1, 2.85, 0.36, "資料庫設計重點", size=14.5, bold=True, color=C_NAVY)
    add_bullets(s5, 9.78, 1.52, 2.85, 5.25, [
        ("26 張表五大分群", "19 張關聯業務表＋6 張向量表＋alembic_version"),
        ("3 組 M:N 關聯表", "expected_item、candidate_image、eval_result 皆採複合主鍵"),
        ("雙維度向量分表", "384 維（ViT-S/14）與 768 維（ViT-B/14），4 個 HNSW 餘弦索引"),
        ("17 個 CHECK 約束", "嚴格鎖定狀態值、相似度區間與唯一索引（含每類單一啟用模型）"),
        ("0002 人工確認遷移", "inspection 新增 confirmed_at／counts／note，保留系統原判"),
        ("Fernet 加密與保護", "金鑰以 BYTEA 密文儲存；刪對話保留檢驗與稽核（SET NULL）"),
    ], title_size=11.5, body_size=10.3, bullet_color=C_TEAL, space_after=8)

    # =========================================================================
    # Slide 6: 免訓練開放集視覺管線（方法創新）
    # =========================================================================
    s6 = prs.slides.add_slide(blank)
    add_header_footer(s6, "05 方法創新", "純推論、免訓練開放集工業零件視覺管線", 6)

    steps_vis = [
        ("1. 零件定位", "OWLv2 0.24", "三組通用提示詞\n停用低分包含抑制\n移除群組大框\n長邊上限 2000 畫素", C_BLUE),
        ("2. 輪廓遮罩", "MobileSAM", "以定位框為提示\n前景緊密裁切去黑邊\n(thr=25, margin=5%)\n對齊場景與樣本尺度", C_TEAL),
        ("3. 影像特徵", "DINOv2", "ViT-S/14（384 維）\n可切 ViT-B/14（768）\nL2 正規化向量\n全程純推論免微調", C_PURPLE),
        ("4. 開放集判定", "1-NN＋LOO", "逐樣本最大相似度\n每類 LOO 第 5 百分位\n上限 0.90／單張 0.75\n寬限 0.05 判不確定", C_AMBER),
        ("5. 未見聚類", "向量分群", "unseen ≥ 0.80 歸同群\n記錄最相近已知類\n≥ 0.85 送審預檢攔截\n核准即時重算門檻", C_ROSE),
    ]
    for i, (st, mod, desc, col) in enumerate(steps_vis):
        sx = 0.55 + i * 2.48
        add_rect(s6, sx, 1.02, 2.3, 2.82, C_WHITE, line=col, line_pt=1.5)
        add_rect(s6, sx, 1.02, 2.3, 0.44, col, rounded=False)
        add_text(s6, sx, 1.04, 2.3, 0.4, st, size=13, bold=True, color=C_WHITE,
                 align=PP_ALIGN.CENTER, valign=MSO_ANCHOR.MIDDLE)
        add_text(s6, sx + 0.1, 1.54, 2.1, 0.36, mod, size=14, bold=True, color=C_NAVY, align=PP_ALIGN.CENTER)
        add_text(s6, sx + 0.12, 1.94, 2.06, 1.8, desc, size=11, color=C_TEXT, align=PP_ALIGN.CENTER)
        if i < 4:
            add_text(s6, sx + 2.28, 2.2, 0.22, 0.4, "▶", size=14, bold=True, color=C_MUTED, align=PP_ALIGN.CENTER)

    # 下方改良對照卡片
    add_rect(s6, 0.55, 4.1, 12.23, 2.75, C_WHITE, line=C_BORDER)
    add_text(s6, 0.8, 4.26, 11.7, 0.4,
             "免訓練改良幅度對照（DINOv2 ViT-S/14、無 TTA：原圖＋平均原型 → 前景緊密裁切＋1-NN）",
             size=14, bold=True, color=C_NAVY)

    lifts = [
        ("單件分類準確率", "89.38% → 97.71%", "+8.33 個百分點", C_BLUE, C_BLUE_LIGHT),
        ("場景裁切準確率", "47.36% → 70.06%", "+22.70 個百分點（尺度對齊關鍵成效）", C_TEAL, C_TEAL_LIGHT),
        ("單件開集 AUROC", "0.7609 → 0.9673", "+0.2064（顯著拉開已知與未見分布）", C_PURPLE, C_PURPLE_LIGHT),
    ]
    for i, (lbl, val, delta, col, bg) in enumerate(lifts):
        lx = 0.8 + i * 3.96
        add_rect(s6, lx, 4.78, 3.76, 1.48, bg, line=col, line_pt=1.0)
        add_text(s6, lx + 0.18, 4.88, 3.4, 0.32, lbl, size=12, bold=True, color=C_NAVY)
        add_text(s6, lx + 0.18, 5.24, 3.4, 0.48, val, size=20, bold=True, color=col)
        add_text(s6, lx + 0.18, 5.78, 3.4, 0.36, delta, size=11, color=C_TEXT)

    add_text(s6, 0.8, 6.42, 11.7, 0.34,
             "※ 方法學誠實註記：上述比較來自 experiments/opt/out/cls_scores.json 之 64 組設定選型比較（使用全部評測集），屬方法選型結果，非獨立保留集無偏估計。",
             size=10, color=C_MUTED)

    # =========================================================================
    # Slide 7: 核心流程（一）場景點交與人工確認
    # =========================================================================
    s7 = prs.slides.add_slide(blank)
    add_header_footer(s7, "06 核心流程", "流程一：多零件場景點交與人工確認雙軌閉環", 7)
    add_image_fit(s7, FIG_DIR / "workflow.png", 0.55, 0.94, 5.55, 5.95, border=True)

    add_rect(s7, 6.3, 0.94, 6.48, 5.95, C_WHITE, line=C_BORDER)
    add_text(s7, 6.55, 1.12, 6.0, 0.4, "端對端五階段關鍵設計", size=16, bold=True, color=C_NAVY)
    add_bullets(s7, 6.55, 1.62, 6.0, 5.05, [
        ("尺寸檢核與自動縮小復原", "照片長邊 > 2000 畫素回傳 image_too_large 與修正提示，代理自動以 allow_downscale=true 重試並告知使用者（T7 實測通過）"),
        ("暗底單件安全保底（非盲猜）", "無定位框時僅對符合保守前景條件之暗底單件回傳保底框；純灰圖則回報 no_parts_found 不猜測（T8 通過；E5 評測停用保底）"),
        ("跨工具停用依賴守衛", "辨識階段無論明示工單或沿用既有 list_id，皆先驗證 get_expected_list 是否啟用，徹底阻斷繞過（T10 實測通過）"),
        ("白話結論與不確定保護", "回覆僅稱「類別 N」、不含英文工具名或 JSON；含不確定或未見零件絕不輕易判為相符，並提醒結果待人工確認"),
        ("現場人工確認與漏檢補登", "現場人員可更正數量、新增系統漏檢之類別並加註備註，以 confirmed_at 時間戳留存，系統原判完整保留可供稽核"),
    ], title_size=12.5, body_size=11.3, bullet_color=C_BLUE, space_after=11)

    # =========================================================================
    # Slide 8: 核心流程（二）未見零件發現與人工核准
    # =========================================================================
    s8 = prs.slides.add_slide(blank)
    add_header_footer(s8, "06 核心流程", "流程二：未見零件聚類、送審預檢與人工核准上線", 8)
    add_image_fit(s8, FIG_DIR / "workflow-2.png", 0.55, 0.94, 5.95, 5.95, border=True)

    add_rect(s8, 6.7, 0.94, 6.08, 5.95, C_WHITE, line=C_BORDER)
    add_text(s8, 6.95, 1.12, 5.6, 0.4, "零微調擴充新類別的安全閉環", size=16, bold=True, color=C_NAVY)
    add_bullets(s8, 6.95, 1.62, 5.6, 5.05, [
        ("自動聚類成候選群組", "判為 unseen 之偵測與待審候選比對，相似度 ≥ 0.80 歸入同群（多視角合併管理），同時記錄最相近已知類別"),
        ("送審前過似攔截（0.85）", "呼叫 propose_class 先驗證候選與既有類別相似度 < 0.85；若過似即回報 too_similar_to_existing 建議改為併入（T17 通過）"),
        ("人工核准卡與逾時保護", "建立 held tool_call 與 pending approval，等待人工點選「核准建類」「併入既有」或「不建立」；逾 10 分鐘自動拒絕（T6 通過）"),
        ("即時重算原型與 LOO 門檻", "核准後以遮罩緊密裁切保存 user 樣本並即時重算向量與門檻，不需離線訓練或重啟服務"),
        ("立即可辨識實測驗證", "依 add-class 第 5 步重測：T5 新建類別 200 換角度重測即判為 known，相似度達 0.9818"),
    ], title_size=12.5, body_size=11.3, bullet_color=C_AMBER, space_after=11)

    # =========================================================================
    # Slide 9: MCP 工具協定與安全治理設計
    # =========================================================================
    s9 = prs.slides.add_slide(blank)
    add_header_footer(s9, "07 MCP 設計", "Model Context Protocol 8 工具與四大安全治理機制", 9)
    add_image_fit(s9, FIG_DIR / "workflow-3.png", 0.55, 0.94, 5.45, 5.95, border=True)

    # 右上：8 工具精簡表
    add_text(s9, 6.2, 0.96, 6.55, 0.34, "MCP 伺服器（part-inspector · JSON-RPC 2.0 · In-Process / stdio）",
             size=13, bold=True, color=C_NAVY)
    add_styled_table(
        s9, 6.2, 1.34, 6.58, 2.72,
        ["工具名稱", "性質", "核心功能與保護"],
        [
            ["locate_parts", "唯讀", "定位（全部／單類／範例）、過大縮小重試"],
            ["classify_parts", "唯讀", "1-NN 分類、未見聚類、工單比對（跨工具檢查）"],
            ["find_similar", "唯讀", "pgvector HNSW 檢索最相近 5 張樣本"],
            ["get_expected_list", "唯讀", "查詢工單，不存在時回傳最接近 3 編號"],
            ["generate_report", "唯讀", "期間統計與 CSV 報表（含工單停用檢查）"],
            ["query_tool_calls", "唯讀", "分頁查詢工具執行紀錄與失敗提示"],
            ["propose_class", "寫入", "提出新類別（預檢 <0.85＋強制人工核准）"],
            ["add_sample", "寫入", "將照片加入既有類別（強制人工核准）"],
        ],
        col_widths=[1.85, 0.78, 3.95],
        font_size=9.5,
    )

    # 右下：四大安全治理
    add_rect(s9, 6.2, 4.22, 6.58, 2.67, C_WHITE, line=C_PURPLE, line_pt=1.1)
    add_text(s9, 6.4, 4.34, 6.2, 0.34, "四大安全治理機制", size=13.5, bold=True, color=C_PURPLE)
    add_bullets(s9, 6.4, 4.72, 6.2, 2.08, [
        ("強制人工核准閘門", "寫入先建 held＋pending approval；評測模式 auto_reject_write 防汙染"),
        ("跨工具停用阻斷", "tools/list 動態過濾＋classify_parts／generate_report 同步驗證工單開關"),
        ("同步驟 3 次上限", "build_step_key 追蹤連續失敗，第 4 次回報 max_retries_exceeded 停止"),
        ("零金鑰與零刪除", "Fernet 加密＋遞迴遮罩；MCP 不曝露任何讀金鑰或刪除資料工具"),
    ], title_size=11.3, body_size=10.5, bullet_color=C_PURPLE, space_after=5)

    # =========================================================================
    # Slide 10: 實機展示（一）辨識、工單點交與同類搜尋
    # =========================================================================
    s10 = prs.slides.add_slide(blank)
    add_header_footer(s10, "08 實機展示", "現場檢驗情境：單件辨識、多零件工單比對與同類搜尋", 10)

    demos_1 = [
        (SHOT_DIR / "t01.png", "T1｜單件辨識與相似檢索",
         "框出類別 48（96%），列出同類樣本與易混淆類別 47（87%），僅稱編號不臆測名稱。"),
        (SHOT_DIR / "t02.png", "T2｜多零件場景與工單 W-0006 比對",
         "逐類列出應有、找到與短少差異，偵測 1 個未見零件並提醒現場人工複核。"),
        (SHOT_DIR / "t15.png", "T15｜照片框選「找出一樣的」",
         "綠框標出 2 個同類零件，附註候選可能有遺漏；未表態前不執行寫入。"),
    ]
    for i, (pimg, cap, desc) in enumerate(demos_1):
        dx = 0.55 + i * 4.15
        add_rect(s10, dx, 0.96, 3.93, 5.9, C_WHITE, line=C_BORDER)
        add_image_fit(s10, pimg, dx + 0.12, 1.08, 3.69, 4.05, border=False)
        add_rect(s10, dx + 0.12, 5.2, 3.69, 0.02, C_SOFT_LINE, rounded=False)
        add_text(s10, dx + 0.16, 5.3, 3.62, 0.36, cap, size=12.5, bold=True, color=C_NAVY)
        add_text(s10, dx + 0.16, 5.68, 3.62, 1.05, desc, size=10.8, color=C_TEXT)

    # =========================================================================
    # Slide 11: 實機展示（二）人工核准、點交確認與樣本提醒
    # =========================================================================
    s11 = prs.slides.add_slide(blank)
    add_header_footer(s11, "08 實機展示", "人機協作閉環：寫入核准卡、點交人工確認與樣本補強", 11)

    demos_2 = [
        (SHOT_DIR / "stage-6-approval-pending.png", "寫入工具人工核准卡",
         "提出新類別即先暫停，右側顯示候選照片與最相近類別，須按「核准建立」才寫入。"),
        (SHOT_DIR / "stage11_confirm.png", "點交確認、漏檢補登與時間戳",
         "可更正數量、新增漏檢類別並留備註，送出後標記「已確認」時間戳，原判保留。"),
        (SHOT_DIR / "stage11_low_sample_tip.png", "零件類別管理與少於 3 張提醒",
         "新類別樣本不足 3 張時主動建議補充多角度照片，並列出高混淆類別組合。"),
    ]
    for i, (pimg, cap, desc) in enumerate(demos_2):
        dx = 0.55 + i * 4.15
        add_rect(s11, dx, 0.96, 3.93, 5.9, C_WHITE, line=C_BORDER)
        add_image_fit(s11, pimg, dx + 0.12, 1.08, 3.69, 4.05, border=False)
        add_rect(s11, dx + 0.12, 5.2, 3.69, 0.02, C_SOFT_LINE, rounded=False)
        add_text(s11, dx + 0.16, 5.3, 3.62, 0.36, cap, size=12.5, bold=True, color=C_NAVY)
        add_text(s11, dx + 0.16, 5.68, 3.62, 1.05, desc, size=10.8, color=C_TEXT)

    # =========================================================================
    # Slide 12: 實機展示（三）工具安全治理與多模型評測
    # =========================================================================
    s12 = prs.slides.add_slide(blank)
    add_header_footer(s12, "08 實機展示", "系統治理介面：MCP 工具開關、失敗稽核與多模型熱切換", 12)

    demos_3 = [
        (SHOT_DIR / "stage-8-tools-overview.png", "助理能做的事｜工具開關與失敗處理",
         "8 個動作白話標示讀寫權限與啟用開關；右側呈現拒絕、逾時、找不到工單與重試達上限之稽核紀錄，下方列出 2 個五步 SOP。"),
        (SHOT_DIR / "stage-9-evaluated.png", "模型設定｜雲端／本機切換與一鍵評測",
         "管理本機與三家雲端模型、Fernet 加密金鑰（儲存後不再顯示）、影像特徵模型（384／768 維）與文字比對模型（圖示為階段 9 之 5 題快測畫面）。"),
    ]
    for i, (pimg, cap, desc) in enumerate(demos_3):
        dx = 0.55 + i * 6.22
        add_rect(s12, dx, 0.96, 6.0, 5.9, C_WHITE, line=C_BORDER)
        add_image_fit(s12, pimg, dx + 0.14, 1.08, 5.72, 4.25, border=False)
        add_rect(s12, dx + 0.14, 5.4, 5.72, 0.02, C_SOFT_LINE, rounded=False)
        add_text(s12, dx + 0.18, 5.48, 5.64, 0.36, cap, size=13.5, bold=True, color=C_NAVY)
        add_text(s12, dx + 0.18, 5.86, 5.64, 0.9, desc, size=11, color=C_TEXT)

    # =========================================================================
    # Slide 13: 計畫書表 7 六大目標達成與視覺實驗（E1–E8）
    # =========================================================================
    s13 = prs.slides.add_slide(blank)
    add_header_footer(s13, "09 實驗成果", "計畫書表 7 六大目標全部達標與視覺實驗（E1–E8）", 13)
    add_image_fit(s13, FIG_DIR / "exp_charts.png", 0.55, 0.94, 7.6, 5.95, border=True)

    add_text(s13, 8.32, 0.96, 4.45, 0.36, "表 7 六大量測目標實測總表（T-LESS）", size=13.5, bold=True, color=C_NAVY)
    add_styled_table(
        s13, 8.32, 1.36, 4.46, 4.1,
        ["目標項目", "實測結果", "判定"],
        [
            ["1. 5-shot ≥85%\n且高於 ResNet50", "95.63% (459/480)\n> ResNet50 95.42%", "達標"],
            ["2. 相似檢索\nTop-1 ≥90%", "Top-1 97.71%\nTop-5 100.0%", "達標"],
            ["3. 已知誤判未見\n≤10%", "ViT-S/14 0.83%\n(4/480)", "達標"],
            ["4. 定位召回\n≥60% (report)", "OWLv2 63.10%\n精確率 80.10%", "達標"],
            ["5. ≤2.0 秒／張\n顯示記憶體 <6 GB", "平均 1.285 秒\n常駐 727.88 MiB", "達標"],
            ["6. 雲端 40 題\n≥85% / ≥80%", "95.0% / 90.0%\n平均 5.27 秒", "達標"],
        ],
        col_widths=[1.7, 1.96, 0.8],
        font_size=9.5,
    )

    add_rect(s13, 8.32, 5.6, 4.46, 1.28, C_AMBER_LIGHT, line=C_AMBER, line_pt=0.9)
    add_text(s13, 8.46, 5.68, 4.2, 1.12,
             "關鍵實驗洞察：\n• E1 5-shot 僅領先 ResNet50 1 張，24-shot 時 ResNet50 較高（98.13%）；DINOv2 優勢在 1–3 張極少樣本。\n• E7 密集遮擋工單正確率 40.67%，印證現場人工確認的必要性。",
             size=10.2, color=C_TEXT)

    # =========================================================================
    # Slide 14: 零洩題五模型助理評測與工程驗證
    # =========================================================================
    s14 = prs.slides.add_slide(blank)
    add_header_footer(s14, "09 實驗成果", "零洩題 SPEC A01–A40 五模型評測與完整工程驗收", 14)

    add_text(s14, 0.55, 0.96, 12.2, 0.36, "五模型 40 題零洩題評測（single／multi／write／refuse／recover 各 8 題，with_skills=True）",
             size=13.5, bold=True, color=C_NAVY)
    add_styled_table(
        s14, 0.55, 1.38, 12.23, 2.85,
        ["受評模型", "run", "工具選對率", "任務完成率", "平均秒", "五類明細（選對／完成）", "判定與備註"],
        [
            ["claude-haiku-5-5", "55", "95.0% (38/40)", "90.0% (36/40)", "5.27", "8/8, 7/7, 8/7, 7/6, 8/8", "達標（現行使用中）"],
            ["claude-sonnet-5-5", "56", "95.0% (38/40)", "82.5% (33/40)", "5.90", "8/8, 6/6, 8/7, 8/7, 8/5", "達標"],
            ["gemini-3.5-flash-lite", "57", "67.5% (27/40)", "57.5% (23/40)", "7.31", "8/7, 3/3, 3/1, 5/4, 8/8", "未達標（A14–A21 遇 429）"],
            ["gemma-4-31b-it", "58", "0.0% (事後校正)", "0.0% (0/40)", "6.49", "0/0 全數服務錯誤", "連線失敗（503／429）"],
            ["qwen2.5:3b（本機）", "59", "0.0% (事後校正)", "0.0% (0/40)", "0.55", "0/0 本機未啟動", "連線失敗（Ollama 未啟）"],
        ],
        col_widths=[2.2, 0.65, 1.7, 1.65, 0.95, 2.55, 2.53],
        font_size=10.0,
    )

    # 下排三張工程品質卡
    eng_cards = [
        ("302 / 302 自動化測試", "stage-final-pytest.txt（104.92 秒）",
         "• 涵蓋單元、API、MCP 守衛、視覺與評測\n• 測試前後 26 表列數快照逐位元一致\n• 評測模式自動拒絕寫入，零資料汙染", C_BLUE),
        ("T1–T21 瀏覽器實機驗收", "Playwright Chromium 全功能驗證",
         "• 涵蓋單件／場景／過大圖／空白圖／停用阻斷\n• 含新類別核准（T5 相似度 0.9818）與拒絕\n• Stage 11 驗收點交人工確認與重新整理保留", C_TEAL),
        ("硬體親和與成本實測", "GTX 1060 6 GB（6143.88 MiB）",
         "• 定位 1104＋遮罩 131＋特徵 46＋分類 4 ms\n• 三模型同時常駐僅 727.88 MiB（11.8%）\n• 完整評測峰值 2596.17 MiB，中小廠易引進", C_PURPLE),
    ]
    for i, (et, es, eb, col) in enumerate(eng_cards):
        ex = 0.55 + i * 4.15
        add_rect(s14, ex, 4.46, 3.93, 2.4, C_WHITE, line=col, line_pt=1.2)
        add_text(s14, ex + 0.18, 4.58, 3.6, 0.36, et, size=14, bold=True, color=col)
        add_text(s14, ex + 0.18, 4.94, 3.6, 0.3, es, size=10.5, bold=True, color=C_MUTED)
        add_text(s14, ex + 0.18, 5.28, 3.6, 1.48, eb, size=11, color=C_TEXT)

    # =========================================================================
    # Slide 15: 方法學誠實揭露、創新價值與評分對應
    # =========================================================================
    s15 = prs.slides.add_slide(blank)
    add_header_footer(s15, "10 價值與反思", "創新價值、評分項目對應與方法學誠實揭露", 15)

    # 左半：四大創新與評分對應
    add_rect(s15, 0.55, 0.96, 6.0, 5.9, C_WHITE, line=C_TEAL, line_pt=1.2)
    add_rect(s15, 0.55, 0.96, 6.0, 0.48, C_TEAL, rounded=False)
    add_text(s15, 0.75, 1.0, 5.6, 0.4, "四大創新性、實務價值與評分對應", size=14.5, bold=True, color=C_WHITE,
             valign=MSO_ANCHOR.MIDDLE)
    add_bullets(s15, 0.78, 1.62, 5.55, 5.05, [
        ("方法創新（免訓練開放集）", "前景緊密裁切對齊尺度＋1-NN 保留多視角＋LOO 類別專屬自適應門檻，新料號零微調即時上線"),
        ("架構與工程價值", "標準 MCP 協定解耦模型與工具、多模型熱切換與一鍵評測、外部化 prompts/*.md、302 項回歸測試"),
        ("現場引進與人機安全", "不把辨識包裝成最終結論：高召回＋人工確認補登、寫入強制核准、跨工具停用阻斷、Fernet 加密"),
        ("低成本與硬體親和", "單張 6 GB 消費級顯示卡 1.285 秒／張、常駐 727.88 MiB，免標註免訓練，顯著降低中小製造業門檻"),
    ], title_size=12.5, body_size=11.3, bullet_color=C_TEAL, space_after=12)

    # 右半：誠實方法學揭露
    add_rect(s15, 6.78, 0.96, 6.0, 5.9, C_WHITE, line=C_AMBER, line_pt=1.2)
    add_rect(s15, 6.78, 0.96, 6.0, 0.48, C_AMBER, rounded=False)
    add_text(s15, 6.98, 1.0, 5.6, 0.4, "研究限制與方法學誠實揭露", size=14.5, bold=True, color=C_WHITE,
             valign=MSO_ANCHOR.MIDDLE)
    add_bullets(s15, 7.0, 1.62, 5.55, 5.05, [
        ("選型偏差揭露（E1–E4）", "64 組分類設定直接於全部評測集上比較選型，未另切獨立保留集；數值屬方法選型結果，非無偏估計"),
        ("轉盤近鄰視角限制", "T-LESS 單件測試與樣本來自同序列轉盤（視角差中位數 15°），真實產線不同光源與遮擋挑戰更大"),
        ("開集與工單實務極限", "未見直接檢出率 51.67%，密集遮擋場景工單正確率 40.67%，故定位為「高召回輔助＋人工複核」"),
        ("服務可用性與評分追溯", "run 57 遇 429、run 58／59 屬服務未就緒，保留原分不美化；後續將為題庫與評分器加上雜湊封存"),
    ], title_size=12.5, body_size=11.3, bullet_color=C_AMBER, space_after=12)

    # =========================================================================
    # Slide 16: 結論、後續展望與 Q&A
    # =========================================================================
    s16 = prs.slides.add_slide(blank)
    set_bg(s16, C_NAVY_DEEP)
    add_rect(s16, 0, 0, 13.333, 0.16, C_BLUE, rounded=False)
    add_rect(s16, 0, 7.34, 13.333, 0.16, C_TEAL, rounded=False)

    add_text(s16, 0.75, 0.65, 11.8, 0.6, "結論與後續展望", size=30, bold=True, color=C_WHITE)
    add_rect(s16, 0.75, 1.32, 11.8, 0.025, C_BLUE, rounded=False)

    # 左：結論
    add_rect(s16, 0.75, 1.62, 5.75, 3.65, C_NAVY, line=C_BLUE, line_pt=1.0)
    add_text(s16, 1.0, 1.82, 5.2, 0.4, "專題總結", size=17, bold=True, color=RGBColor(0x93, 0xC5, 0xFD))
    conclusions = [
        "1. 免訓練管線（OWLv2＋MobileSAM＋DINOv2 1-NN＋LOO）於 T-LESS 達成計畫書表 7 全部六項量測目標。",
        "2. MCP 8 工具與四大安全治理讓多模型可熱切換且受控，兩款雲端模型於 40 題零洩題評測皆達標。",
        "3. 以人工確認、漏檢補登與強制核准補足實景遮擋極限，並以 302 項自動化測試與 T1–T21 確保工程品質。",
    ]
    for i, ctxt in enumerate(conclusions):
        add_text(s16, 1.0, 2.35 + i * 0.92, 5.25, 0.85, ctxt, size=12.5, color=C_WHITE)

    # 右：後續展望
    add_rect(s16, 6.8, 1.62, 5.75, 3.65, C_NAVY, line=C_TEAL, line_pt=1.0)
    add_text(s16, 7.05, 1.82, 5.2, 0.4, "後續展望", size=17, bold=True, color=RGBColor(0x5E, 0xEA, 0xD4))
    futures = [
        "1. 建立獨立保留集與跨類別交叉驗證，並以真實產線不同光源／角度影像重新驗證。",
        "2. 運用 confirmed_counts 人工更正回饋，量化系統與現場差異並主動引導樣本補強。",
        "3. 為評測題庫與評分器加入版本雜湊封存，並探索定位靈敏度分級與本機 GPU 對話推論。",
    ]
    for i, ftxt in enumerate(futures):
        add_text(s16, 7.05, 2.35 + i * 0.92, 5.25, 0.85, ftxt, size=12.5, color=C_WHITE)

    # 底部 Q&A 橫幅
    add_rect(s16, 0.75, 5.62, 11.8, 1.25, RGBColor(0x16, 0x3A, 0x6B), line=C_TEAL, line_pt=1.2)
    add_text(s16, 1.0, 5.74, 11.3, 0.52, "感謝聆聽｜歡迎提問與現場實機展示（Live Demo）",
             size=22, bold=True, color=C_WHITE, align=PP_ALIGN.CENTER, valign=MSO_ANCHOR.MIDDLE)
    add_text(s16, 1.0, 6.32, 11.3, 0.4, "陳羿錦（P76154278）｜互動架構圖：architecture.html ／ er-diagram.html ／ workflow.html",
             size=12, color=RGBColor(0xCB, 0xD5, 0xE1), align=PP_ALIGN.CENTER)

    prs.save(str(OUT_PATH))
    print(f"已輸出 {OUT_PATH.relative_to(REPORT_DIR.parent.parent)}（{OUT_PATH.stat().st_size:,} bytes，共 {len(prs.slides)} 頁）")


if __name__ == "__main__":
    build_slides()
