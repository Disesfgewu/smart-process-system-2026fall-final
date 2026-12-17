"""將 docs/report/final-report.md 轉換為正式學術論文排版之 Word 檔，並透過本機 Microsoft Word 更新目錄後轉存 PDF。

產出：
    docs/report/final-report.docx（正式學術論文 Word 檔）
    docs/report/final-report.pdf（由 Word COM 更新目錄、圖目錄、表目錄頁碼後直接轉存）

用法（專案根目錄）：
    backend/.venv/bin/python docs/report/build_docx.py            # 產生 .docx 並轉存 .pdf
    backend/.venv/bin/python docs/report/build_docx.py --no-pdf   # 只產生 .docx
"""

from __future__ import annotations

import base64
import re
import subprocess
import sys
import zipfile
from pathlib import Path

from lxml import etree
from PIL import Image
from docx import Document
from docx.enum.section import WD_SECTION
from docx.enum.table import WD_ALIGN_VERTICAL, WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

REPORT_DIR = Path(__file__).resolve().parent
MD_PATH = REPORT_DIR / "final-report.md"
OUT_DOCX = REPORT_DIR / "final-report.docx"
OUT_PDF = REPORT_DIR / "final-report.pdf"

FONT_CJK = "標楷體"
FONT_LATIN = "Times New Roman"
ALLOWED_FONTS = {FONT_CJK, FONT_LATIN}
BLACK = RGBColor(0x00, 0x00, 0x00)
AUTHOR = "陳羿錦"
DOC_TITLE = "零件檢驗助理：以免訓練開放集視覺管線與 MCP 工具治理實現工廠零件點交之人機協作系統"
RUNNING_TITLE = "零件檢驗助理：免訓練開放集視覺管線與 MCP 工具治理之人機協作點交系統"

FIG_MAX_W_CM = 15.2
FIG_MAX_H_CM = 18.5
TABLE_WIDTH_CM = 15.4  # 版心寬 21.0 − 3.0 − 2.54 = 15.46 cm

# 浮水印與來源標記字樣（開發工具名稱僅允許出現在「AI 協作開發紀錄」章節之敘述中）
BANNED_TERMS = (
    "\x41rchify", "tt-a1i", "Gener\x61ted by", "gener\x61ted by", "\x41I 生成",
    "\u5927\u6a21\u578b", "\u4eba\u5de5\u667a\u80fd", "python-docx",
)

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
M_NS = "http://schemas.openxmlformats.org/officeDocument/2006/math"
CP_NS = "http://schemas.openxmlformats.org/package/2006/metadata/core-properties"
DC_NS = "http://purl.org/dc/elements/1.1/"

FONT_TABLE_XML = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
    f'<w:fonts xmlns:w="{W_NS}">'
    '<w:font w:name="Times New Roman"><w:panose1 w:val="02020603050405020304"/>'
    '<w:charset w:val="00"/><w:family w:val="roman"/><w:pitch w:val="variable"/></w:font>'
    '<w:font w:name="標楷體"><w:panose1 w:val="03000509000000000000"/>'
    '<w:charset w:val="88"/><w:family w:val="script"/><w:pitch w:val="fixed"/></w:font>'
    '</w:fonts>'
)

# OOXML 綱要規定之子元素順序（用於正確插入屬性元素，避免 Word 判定檔案毀損）
PPR_ORDER = [
    "pStyle", "keepNext", "keepLines", "pageBreakBefore", "framePr", "widowControl", "numPr",
    "suppressLineNumbers", "pBdr", "shd", "tabs", "suppressAutoHyphens", "kinsoku", "wordWrap",
    "overflowPunct", "topLinePunct", "autoSpaceDE", "autoSpaceDN", "bidi", "adjustRightInd",
    "snapToGrid", "spacing", "ind", "contextualSpacing", "mirrorIndents", "suppressOverlap", "jc",
    "textDirection", "textAlignment", "textboxTightWrap", "outlineLvl", "divId", "cnfStyle", "rPr",
    "sectPr", "pPrChange",
]
TBLPR_ORDER = [
    "tblStyle", "tblpPr", "tblOverlap", "bidiVisual", "tblStyleRowBandSize", "tblStyleColBandSize",
    "tblW", "jc", "tblCellSpacing", "tblInd", "tblBorders", "shd", "tblLayout", "tblCellMar",
    "tblLook", "tblCaption", "tblDescription",
]
TRPR_ORDER = [
    "cnfStyle", "divId", "gridBefore", "gridAfter", "wBefore", "wAfter", "cantSplit", "trHeight",
    "tblHeader", "tblCellSpacing", "jc", "hidden",
]
TCPR_ORDER = [
    "cnfStyle", "tcW", "gridSpan", "hMerge", "vMerge", "tcBorders", "shd", "noWrap", "tcMar",
    "textDirection", "tcFitText", "vAlign", "hideMark",
]
SECTPR_ORDER = [
    "headerReference", "footerReference", "footnotePr", "endnotePr", "type", "pgSz", "pgMar",
    "paperSrc", "pgBorders", "lnNumType", "pgNumType", "cols", "formProt", "vAlign", "noEndnote",
    "titlePg", "textDirection", "bidi", "rtlGutter", "docGrid", "printerSettings", "sectPrChange",
]


# ───────────────────────────── 低階 XML 工具 ─────────────────────────────

def w_el(tag: str, **attrs) -> OxmlElement:
    el = OxmlElement(f"w:{tag}")
    for key, val in attrs.items():
        el.set(qn(f"w:{key}"), str(val))
    return el


def set_child(parent, child, order: list[str]):
    """依綱要順序插入子元素；若已有同名元素則先移除。"""
    for old in parent.findall(child.tag):
        parent.remove(old)
    idx = order.index(etree.QName(child.tag).localname)
    for existing in parent:
        if not isinstance(existing.tag, str):
            continue
        name = etree.QName(existing.tag).localname
        if name in order and order.index(name) > idx:
            existing.addprevious(child)
            return child
    parent.append(child)
    return child


def apply_rfonts(rpr) -> None:
    """中文一律標楷體、英文與數字一律 Times New Roman（不設 hint、不引用佈景主題字型）。"""
    rfonts = rpr.find(qn("w:rFonts"))
    if rfonts is None:
        rfonts = OxmlElement("w:rFonts")
        rstyle = rpr.find(qn("w:rStyle"))
        if rstyle is not None:
            rstyle.addnext(rfonts)
        else:
            rpr.insert(0, rfonts)
    for key in list(rfonts.attrib):
        del rfonts.attrib[key]
    rfonts.set(qn("w:ascii"), FONT_LATIN)
    rfonts.set(qn("w:hAnsi"), FONT_LATIN)
    rfonts.set(qn("w:eastAsia"), FONT_CJK)
    rfonts.set(qn("w:cs"), FONT_LATIN)


def set_run_font(run, size_pt: float = 12.0, bold: bool = False, italic: bool = False) -> None:
    run.font.size = Pt(size_pt)
    run.font.bold = bold
    run.font.italic = italic
    run.font.color.rgb = BLACK
    apply_rfonts(run._r.get_or_add_rPr())


def format_paragraph(p, align=WD_ALIGN_PARAGRAPH.JUSTIFY, before: float = 0, after: float = 0,
                     spacing: float = 1.5, first_indent: float = 0, left_indent: float = 0,
                     keep_next: bool = False) -> None:
    pf = p.paragraph_format
    pf.alignment = align
    pf.space_before = Pt(before)
    pf.space_after = Pt(after)
    pf.line_spacing = spacing
    pf.first_line_indent = Pt(first_indent)
    pf.left_indent = Pt(left_indent)
    pf.keep_with_next = keep_next


def add_field(paragraph, instr: str, cached: str = "", size: float = 12.0, bold: bool = False) -> None:
    """插入 Word 原生欄位（PAGE、SEQ、TOC），由 Word 更新欄位時填入真實值。"""
    def bare_run():
        r = paragraph.add_run()
        set_run_font(r, size, bold=bold)
        return r

    bare_run()._r.append(w_el("fldChar", fldCharType="begin"))
    instr_el = OxmlElement("w:instrText")
    instr_el.set(qn("xml:space"), "preserve")
    instr_el.text = f" {instr} "
    bare_run()._r.append(instr_el)
    bare_run()._r.append(w_el("fldChar", fldCharType="separate"))
    cached_run = paragraph.add_run(cached)
    set_run_font(cached_run, size, bold=bold)
    bare_run()._r.append(w_el("fldChar", fldCharType="end"))


# ───────────────────────────── 行內 Markdown ─────────────────────────────

INLINE_RE = re.compile(
    r"\*\*(?P<b>.+?)\*\*"
    r"|`(?P<c>[^`]+)`"
    r"|\[(?P<lt>[^\]]+)\]\((?P<lu>[^)]+)\)"
    r"|(?<![*\w])\*(?P<i>[^*\s][^*]*?)\*(?!\*)"
)


def emit(paragraph, text: str, size: float, bold: bool, italic: bool) -> None:
    if text:
        run = paragraph.add_run(text)
        set_run_font(run, size, bold=bold, italic=italic)


def add_inline(paragraph, text: str, size: float = 12.0, bold: bool = False, italic: bool = False) -> None:
    pos = 0
    for m in INLINE_RE.finditer(text):
        emit(paragraph, text[pos:m.start()], size, bold, italic)
        if m.group("b") is not None:
            add_inline(paragraph, m.group("b"), size, True, italic)
        elif m.group("c") is not None:
            emit(paragraph, m.group("c"), size, bold, italic)
        elif m.group("lt") is not None:
            emit(paragraph, m.group("lt").strip("`"), size, bold, italic)
        else:
            add_inline(paragraph, m.group("i"), size, bold, True)
        pos = m.end()
    emit(paragraph, text[pos:], size, bold, italic)


def plain_text(text: str) -> str:
    return re.sub(r"\*\*|`", "", text)


def disp_len(text: str) -> int:
    return sum(2 if ord(ch) >= 0x2E80 else 1 for ch in plain_text(text))


def split_row(line: str) -> list[str]:
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|"):
        s = s[:-1]
    return [c.strip() for c in s.split("|")]


# ───────────────────────────── 樣式與版面 ─────────────────────────────

def setup_styles(doc: Document) -> None:
    styles = doc.styles
    defaults = styles.element.find(qn("w:docDefaults"))
    if defaults is not None:
        for rpr in defaults.iter(qn("w:rPr")):
            apply_rfonts(rpr)

    normal = styles["Normal"]
    normal.font.size = Pt(12)
    normal.font.color.rgb = BLACK
    n_rpr = normal.element.get_or_add_rPr()
    apply_rfonts(n_rpr)
    lang = n_rpr.find(qn("w:lang"))
    if lang is None:
        lang = OxmlElement("w:lang")
        n_rpr.append(lang)
    lang.set(qn("w:val"), "en-US")
    lang.set(qn("w:eastAsia"), "zh-TW")
    npf = normal.paragraph_format
    npf.space_before = Pt(0)
    npf.space_after = Pt(0)
    npf.line_spacing = 1.5

    heading_specs = {
        "Heading 1": (18.0, WD_ALIGN_PARAGRAPH.CENTER, 12, 16, True),
        "Heading 2": (14.0, WD_ALIGN_PARAGRAPH.LEFT, 12, 6, False),
        "Heading 3": (12.5, WD_ALIGN_PARAGRAPH.LEFT, 8, 4, False),
    }
    for name, (size, align, before, after, page_break) in heading_specs.items():
        st = styles[name]
        st.font.size = Pt(size)
        st.font.bold = True
        st.font.italic = False
        st.font.color.rgb = BLACK
        apply_rfonts(st.element.get_or_add_rPr())
        pf = st.paragraph_format
        pf.alignment = align
        pf.space_before = Pt(before)
        pf.space_after = Pt(after)
        pf.line_spacing = 1.15
        pf.first_line_indent = Pt(0)
        pf.keep_with_next = True
        pf.page_break_before = page_break


def set_page_number_format(section, fmt: str) -> None:
    set_child(section._sectPr, w_el("pgNumType", fmt=fmt, start=1), SECTPR_ORDER)


def build_footer(section) -> None:
    footer = section.footer
    footer.is_linked_to_previous = False
    p = footer.paragraphs[0]
    format_paragraph(p, align=WD_ALIGN_PARAGRAPH.CENTER, spacing=1.0)
    add_field(p, "PAGE", "1", size=10.5)


def build_header(section) -> None:
    header = section.header
    header.is_linked_to_previous = False
    p = header.paragraphs[0]
    format_paragraph(p, align=WD_ALIGN_PARAGRAPH.RIGHT, spacing=1.0)
    run = p.add_run(RUNNING_TITLE)
    set_run_font(run, 10)
    pbdr = w_el("pBdr")
    pbdr.append(w_el("bottom", val="single", sz=4, space=1, color="000000"))
    set_child(p._p.get_or_add_pPr(), pbdr, PPR_ORDER)


def setup_page(section) -> None:
    section.page_width = Cm(21.0)
    section.page_height = Cm(29.7)
    section.top_margin = Cm(2.54)
    section.bottom_margin = Cm(2.54)
    section.left_margin = Cm(3.0)
    section.right_margin = Cm(2.54)
    section.header_distance = Cm(1.5)
    section.footer_distance = Cm(1.5)


# ───────────────────────────── 封面 ─────────────────────────────

def parse_cover(lines: list[str]) -> tuple[dict, int]:
    cover = {"zh": "", "en": "", "label": "", "date": "", "meta": []}
    i = 0
    while i < len(lines):
        s = lines[i].strip()
        i += 1
        if s == "---":
            break
        if not s:
            continue
        if s.startswith("# "):
            cover["zh"] = s[2:].strip()
        elif s.startswith("*") and s.endswith("*") and not s.startswith("**"):
            cover["en"] = s.strip("*").strip()
        elif s.startswith("|"):
            if re.match(r"^\|\s*:?-", s):
                continue
            cells = split_row(s)
            if cells[0] in ("欄位", "項目") or len(cells) < 2:
                continue
            cover["meta"].append((cells[0], cells[1]))
        elif s.startswith("中華民國"):
            cover["date"] = s
        else:
            cover["label"] = s
    return cover, i


def set_table_borders(tbl, top: int | None, bottom: int | None) -> None:
    borders = w_el("tblBorders")
    for side, size in (("top", top), ("left", None), ("bottom", bottom), ("right", None),
                       ("insideH", None), ("insideV", None)):
        if size:
            borders.append(w_el(side, val="single", sz=size, space=0, color="000000"))
        else:
            borders.append(w_el(side, val="nil"))
    set_child(tbl._tbl.tblPr, borders, TBLPR_ORDER)


def set_table_geometry(tbl, widths_cm: list[float], pad_lr: int = 80, pad_tb: int = 40) -> None:
    tbl.autofit = False
    tbl_pr = tbl._tbl.tblPr
    total_twips = int(sum(widths_cm) * 567)
    set_child(tbl_pr, w_el("tblW", w=total_twips, type="dxa"), TBLPR_ORDER)
    mar = w_el("tblCellMar")
    for side, val in (("top", pad_tb), ("left", pad_lr), ("bottom", pad_tb), ("right", pad_lr)):
        mar.append(w_el(side, w=val, type="dxa"))
    set_child(tbl_pr, mar, TBLPR_ORDER)
    for j, width in enumerate(widths_cm):
        tbl.columns[j].width = Cm(width)
        for cell in tbl.columns[j].cells:
            cell.width = Cm(width)


def add_cover(doc: Document, cover: dict) -> None:
    p = doc.add_paragraph()
    format_paragraph(p, align=WD_ALIGN_PARAGRAPH.CENTER, before=12, after=0, spacing=1.2)
    set_run_font(p.add_run(cover["label"]), 16, bold=True)

    p = doc.add_paragraph()
    format_paragraph(p, align=WD_ALIGN_PARAGRAPH.CENTER, before=84, after=0, spacing=1.5)
    # 「\n」（字面兩字元）表示封面標題在此換行且不加冒號；否則在全形冒號後換行。
    head, sep, tail = cover["zh"].partition("\\n") if "\\n" in cover["zh"] else cover["zh"].partition("：")
    sep = "" if sep == "\\n" else sep
    run = p.add_run(head + sep)
    set_run_font(run, 20, bold=True)
    if tail:
        run.add_break()
        set_run_font(p.add_run(tail), 20, bold=True)

    p = doc.add_paragraph()
    format_paragraph(p, align=WD_ALIGN_PARAGRAPH.CENTER, before=24, after=0, spacing=1.3)
    set_run_font(p.add_run(cover["en"]), 14, bold=True)

    spacer = doc.add_paragraph()
    format_paragraph(spacer, before=60, after=0, spacing=1.0)

    meta = cover["meta"]
    tbl = doc.add_table(rows=len(meta), cols=2)
    tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
    set_table_borders(tbl, None, None)
    set_table_geometry(tbl, [3.0, 11.4], pad_lr=80, pad_tb=50)
    for i, (key, val) in enumerate(meta):
        c0, c1 = tbl.cell(i, 0), tbl.cell(i, 1)
        for cell in (c0, c1):
            cell.vertical_alignment = WD_ALIGN_VERTICAL.TOP
        p0 = c0.paragraphs[0]
        format_paragraph(p0, align=WD_ALIGN_PARAGRAPH.LEFT, spacing=1.25)
        add_inline(p0, key, 12, bold=True)
        p1 = c1.paragraphs[0]
        format_paragraph(p1, align=WD_ALIGN_PARAGRAPH.LEFT, spacing=1.25)
        add_inline(p1, val, 12)

    p = doc.add_paragraph()
    format_paragraph(p, align=WD_ALIGN_PARAGRAPH.CENTER, before=72, after=0, spacing=1.2)
    set_run_font(p.add_run(cover["date"]), 14, bold=True)


# ───────────────────────────── 內文區塊 ─────────────────────────────

def add_heading(doc: Document, text: str, level: int) -> None:
    size = {1: 18.0, 2: 14.0, 3: 12.5}[level]
    p = doc.add_paragraph(style=f"Heading {level}")
    add_inline(p, text, size, bold=True)


def add_front_lists(doc: Document) -> None:
    for title, instr, placeholder in (
        ("目錄", 'TOC \\o "1-3" \\h \\z \\u', "（目錄將由 Word 更新欄位後自動產生）"),
        ("圖目錄", 'TOC \\h \\z \\c "圖"', "（圖目錄將由 Word 更新欄位後自動產生）"),
        ("表目錄", 'TOC \\h \\z \\c "表"', "（表目錄將由 Word 更新欄位後自動產生）"),
    ):
        add_heading(doc, title, 1)
        p = doc.add_paragraph()
        format_paragraph(p, align=WD_ALIGN_PARAGRAPH.LEFT, spacing=1.5)
        add_field(p, instr, placeholder, size=12)


def add_body_paragraph(doc: Document, text: str, indent: bool = True, before: float = 0) -> None:
    p = doc.add_paragraph()
    format_paragraph(p, before=before, after=6, spacing=1.5, first_indent=24 if indent else 0)
    add_inline(p, text, 12)


def add_list_item(doc: Document, marker: str, text: str) -> None:
    p = doc.add_paragraph()
    format_paragraph(p, after=4, spacing=1.5, left_indent=42, first_indent=-18)
    # 明確的定位點：整行剛好排滿時，Word 不會吃掉編號後的 tab 而讓縮排跑掉
    p.paragraph_format.tab_stops.add_tab_stop(Pt(42))
    emit(p, f"{marker}\t", 12, False, False)
    add_inline(p, text, 12)


def add_reference(doc: Document, text: str) -> None:
    m = re.match(r"^(\[\d+\])\s+(.*)$", text)
    p = doc.add_paragraph()
    format_paragraph(p, align=WD_ALIGN_PARAGRAPH.LEFT, after=8, spacing=1.3,
                     left_indent=30, first_indent=-30)
    p.paragraph_format.tab_stops.add_tab_stop(Pt(30))
    emit(p, f"{m.group(1)}\t", 12, False, False)
    add_inline(p, m.group(2), 12)


def add_code_block(doc: Document, code_lines: list[str]) -> None:
    p = doc.add_paragraph()
    format_paragraph(p, align=WD_ALIGN_PARAGRAPH.LEFT, before=4, after=10, spacing=1.15, left_indent=24)
    set_child(p._p.get_or_add_pPr(), w_el("shd", val="clear", color="auto", fill="F2F2F2"), PPR_ORDER)
    run = p.add_run("\n".join(code_lines))
    set_run_font(run, 10.5)


def add_figure(doc: Document, rel_path: str, caption: str, number: int) -> None:
    img_path = (REPORT_DIR / rel_path).resolve()
    if not img_path.exists():
        raise FileNotFoundError(f"找不到圖檔：{rel_path}")
    with Image.open(img_path) as im:
        w_px, h_px = im.size
    width = FIG_MAX_W_CM
    height = width * h_px / max(w_px, 1)
    if height > FIG_MAX_H_CM:
        height = FIG_MAX_H_CM
        width = height * w_px / max(h_px, 1)

    p = doc.add_paragraph()
    format_paragraph(p, align=WD_ALIGN_PARAGRAPH.CENTER, before=6, after=4, spacing=1.0, keep_next=True)
    run = p.add_run()
    set_run_font(run, 12)
    run.add_picture(str(img_path), width=Cm(width))

    cap = doc.add_paragraph()
    format_paragraph(cap, align=WD_ALIGN_PARAGRAPH.CENTER, before=0, after=12, spacing=1.2)
    emit(cap, "圖 ", 10.5, False, False)
    add_field(cap, "SEQ 圖 \\* ARABIC", str(number), size=10.5)
    add_inline(cap, "　" + caption, 10.5)


def add_table_caption(doc: Document, caption: str, number: int) -> None:
    p = doc.add_paragraph()
    format_paragraph(p, align=WD_ALIGN_PARAGRAPH.LEFT, before=9, after=3, spacing=1.15, keep_next=True)
    emit(p, "表 ", 11, True, False)
    add_field(p, "SEQ 表 \\* ARABIC", str(number), size=11, bold=True)
    add_inline(p, "　" + caption, 11, bold=True)


def table_font_size(ncols: int) -> float:
    if ncols <= 4:
        return 10.5
    if ncols <= 6:
        return 10.0
    if ncols <= 8:
        return 9.5
    if ncols <= 10:
        return 9.0
    return 8.5


def compute_widths(headers: list[str], rows: list[list[str]]) -> list[float]:
    scores = []
    for j, head in enumerate(headers):
        lens = [disp_len(head)] + [disp_len(r[j]) for r in rows]
        score = 0.5 * max(lens) + 0.5 * (sum(lens) / len(lens))
        scores.append(max(6.0, min(70.0, score)))
    total = sum(scores)
    widths = [max(1.25, TABLE_WIDTH_CM * s / total) for s in scores]
    scale = TABLE_WIDTH_CM / sum(widths)
    return [round(w * scale, 3) for w in widths]


def add_academic_table(doc: Document, headers: list[str], rows: list[list[str]]) -> None:
    """正式學術三線表：頂線 1.5pt、表頭底線 0.75pt、表底線 1.5pt，無垂直格線。"""
    ncols = len(headers)
    rows = [(r + [""] * ncols)[:ncols] for r in rows]

    # 「群組」欄之續列（僅寫群組編號）垂直合併為一格
    merges: list[tuple[int, int]] = []
    if headers[0].strip() == "群組":
        start = None
        for i, r in enumerate(rows):
            val = r[0].strip()
            if start is not None and re.fullmatch(r"\d+", val) and rows[start][0].startswith(val):
                r[0] = ""
                merges[-1] = (start, i)
            else:
                start = i
                merges.append((i, i))

    size = table_font_size(ncols)
    widths = compute_widths(headers, rows)
    center_cols = [max(disp_len(r[j]) for r in rows) <= 22 for j in range(ncols)]

    tbl = doc.add_table(rows=1 + len(rows), cols=ncols)
    tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
    set_table_borders(tbl, 12, 12)
    set_table_geometry(tbl, widths, pad_lr=70 if ncols <= 6 else 45)

    hdr = tbl.rows[0]
    tr_pr = hdr._tr.get_or_add_trPr()
    set_child(tr_pr, w_el("cantSplit"), TRPR_ORDER)
    set_child(tr_pr, w_el("tblHeader"), TRPR_ORDER)
    for j, text in enumerate(headers):
        cell = hdr.cells[j]
        tc_pr = cell._tc.get_or_add_tcPr()
        tc_borders = w_el("tcBorders")
        tc_borders.append(w_el("bottom", val="single", sz=6, space=0, color="000000"))
        set_child(tc_pr, tc_borders, TCPR_ORDER)
        set_child(tc_pr, w_el("shd", val="clear", color="auto", fill="F2F2F2"), TCPR_ORDER)
        cell.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
        p = cell.paragraphs[0]
        # 表頭與第一列同頁，避免標題與表頭單獨留在頁底
        format_paragraph(p, align=WD_ALIGN_PARAGRAPH.CENTER, spacing=1.15, keep_next=True)
        add_inline(p, text, size, bold=True)

    keep_whole = len(rows) <= 15  # 短表整張一起換頁，長表才跨頁（跨頁時重複表頭）

    for i, rdata in enumerate(rows):
        row = tbl.rows[i + 1]
        set_child(row._tr.get_or_add_trPr(), w_el("cantSplit"), TRPR_ORDER)
        for j in range(ncols):
            cell = row.cells[j]
            cell.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
            p = cell.paragraphs[0]
            align = WD_ALIGN_PARAGRAPH.CENTER if center_cols[j] else WD_ALIGN_PARAGRAPH.LEFT
            format_paragraph(p, align=align, spacing=1.15, keep_next=keep_whole and i < len(rows) - 1)
            add_inline(p, rdata[j], size)

    for s, e in merges:
        if e > s:
            tbl.cell(s + 1, 0).merge(tbl.cell(e + 1, 0))

    spacer = doc.add_paragraph()
    format_paragraph(spacer, after=0, spacing=1.0)
    spacer.paragraph_format.line_spacing = Pt(8)


# ───────────────────────────── 主轉換流程 ─────────────────────────────

IMG_RE = re.compile(r"^!\[([^\]]*)\]\(([^)]+)\)$")
FIG_CAP_RE = re.compile(r"^圖\s*(\d+)\s+(.+)$")
TAB_CAP_RE = re.compile(r"^\*\*表\s*(\d+)\s+(.+?)\*\*$")


def build_docx() -> dict:
    lines = MD_PATH.read_text(encoding="utf-8").splitlines()
    doc = Document()

    cp = doc.core_properties
    cp.title = DOC_TITLE
    cp.subject = "智慧製程系統（2026 秋季）期末專題論文"
    cp.author = AUTHOR
    cp.last_modified_by = AUTHOR
    cp.comments = ""
    cp.keywords = "免訓練視覺; 開放集辨識; 少樣本分類; DINOv2; OWLv2; Model Context Protocol; 人機協作"
    cp.category = "期末專題論文"

    setup_styles(doc)
    setup_page(doc.sections[0])

    # 第 1 節：封面（無頁碼）
    cover, idx = parse_cover(lines)
    add_cover(doc, cover)

    # 第 2 節：前置頁（頁尾置中羅馬數字頁碼）
    front = doc.add_section(WD_SECTION.NEW_PAGE)
    set_page_number_format(front, "lowerRoman")
    build_footer(front)

    fig_no = tab_no = 0
    main_started = False
    skipping = False
    n = len(lines)
    while idx < n:
        line = lines[idx]
        s = line.strip()

        if s.startswith("```"):
            j = idx + 1
            buf: list[str] = []
            while j < n and not lines[j].strip().startswith("```"):
                buf.append(lines[j])
                j += 1
            if not skipping and s[3:].strip().lower() != "mermaid":
                add_code_block(doc, buf)
            idx = j + 1
            continue

        if s.startswith("# "):
            title = s[2:].strip()
            skipping = False
            if title == "目錄":
                add_front_lists(doc)
                skipping = True
            else:
                if title.startswith("第一章") and not main_started:
                    # 第 3 節：論文正文（阿拉伯數字頁碼自 1 起、頁首論文短題）
                    body = doc.add_section(WD_SECTION.NEW_PAGE)
                    set_page_number_format(body, "decimal")
                    build_header(body)
                    build_footer(body)
                    main_started = True
                add_heading(doc, title, 1)
            idx += 1
            continue

        if skipping or not s or s == "---":
            idx += 1
            continue

        if s.startswith("### "):
            add_heading(doc, s[4:].strip(), 3)
        elif s.startswith("## "):
            add_heading(doc, s[3:].strip(), 2)
        elif m := IMG_RE.match(s):
            fig_no += 1
            cap = FIG_CAP_RE.match(m.group(1).strip())
            if cap and int(cap.group(1)) != fig_no:
                print(f"警告：Markdown 圖號 {cap.group(1)} 與自動編號 {fig_no} 不一致", file=sys.stderr)
            add_figure(doc, m.group(2).strip(), cap.group(2) if cap else m.group(1).strip(), fig_no)
        elif m := TAB_CAP_RE.match(s):
            tab_no += 1
            if int(m.group(1)) != tab_no:
                print(f"警告：Markdown 表號 {m.group(1)} 與自動編號 {tab_no} 不一致", file=sys.stderr)
            add_table_caption(doc, m.group(2).strip(), tab_no)
        elif s.startswith("|") and idx + 1 < n and re.match(r"^\|\s*:?-", lines[idx + 1].strip()):
            headers = split_row(s)
            idx += 2
            rows: list[list[str]] = []
            while idx < n and lines[idx].strip().startswith("|"):
                rows.append(split_row(lines[idx]))
                idx += 1
            add_academic_table(doc, headers, rows)
            continue
        elif re.match(r"^\[\d+\]\s", s):
            add_reference(doc, s)
        elif m := re.match(r"^(\d+)\.\s+(.*)$", s):
            add_list_item(doc, f"{m.group(1)}.", m.group(2))
        elif m := re.match(r"^[-*]\s+(.*)$", s):
            add_list_item(doc, "•", m.group(1))
        elif s.startswith("**關鍵詞**") or s.startswith("**Keywords**"):
            add_body_paragraph(doc, s, indent=False, before=12)
        else:
            add_body_paragraph(doc, s)
        idx += 1

    doc.save(str(OUT_DOCX))
    return {"figures": fig_no, "tables": tab_no}


# ───────────────────────────── 字型與屬性清理 ─────────────────────────────

def _fix_wordml(data: bytes) -> bytes:
    root = etree.fromstring(data)
    for rf in root.iter(f"{{{W_NS}}}rFonts"):
        for key in list(rf.attrib):
            del rf.attrib[key]
        rf.set(f"{{{W_NS}}}ascii", FONT_LATIN)
        rf.set(f"{{{W_NS}}}hAnsi", FONT_LATIN)
        rf.set(f"{{{W_NS}}}eastAsia", FONT_CJK)
        rf.set(f"{{{W_NS}}}cs", FONT_LATIN)
    for mf in list(root.iter(f"{{{M_NS}}}mathFont")):
        mf.getparent().remove(mf)
    return etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)


def _fix_theme(data: bytes) -> bytes:
    root = etree.fromstring(data)
    for tag in ("majorFont", "minorFont"):
        for group in root.iter(f"{{{A_NS}}}{tag}"):
            for child_tag, face in (("latin", FONT_LATIN), ("ea", FONT_CJK), ("cs", FONT_LATIN)):
                el = group.find(f"{{{A_NS}}}{child_tag}")
                if el is not None:
                    for key in list(el.attrib):
                        del el.attrib[key]
                    el.set("typeface", face)
            for extra in group.findall(f"{{{A_NS}}}font"):
                group.remove(extra)
    return etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)


def _fix_core(data: bytes) -> bytes:
    root = etree.fromstring(data)
    for ns, tag, value in ((DC_NS, "creator", AUTHOR), (CP_NS, "lastModifiedBy", AUTHOR),
                           (DC_NS, "description", "")):
        el = root.find(f"{{{ns}}}{tag}")
        if el is None:
            el = etree.SubElement(root, f"{{{ns}}}{tag}")
        el.text = value
    return etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)


def sanitize_docx(path: Path) -> None:
    """統一全檔字型宣告為標楷體／Times New Roman，並確保作者與備註屬性正確。"""
    tmp = path.with_name(path.stem + ".sanitize.tmp")
    with zipfile.ZipFile(path) as zin, zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zout:
        names = set(zin.namelist())
        for item in zin.infolist():
            name = item.filename
            data = zin.read(name)
            if name == "word/fontTable.xml" and "word/_rels/fontTable.xml.rels" not in names:
                data = FONT_TABLE_XML.encode("utf-8")
            elif name.startswith("word/theme/") and name.endswith(".xml"):
                data = _fix_theme(data)
            elif name.startswith("word/") and name.endswith(".xml"):
                data = _fix_wordml(data)
            elif name == "docProps/core.xml":
                data = _fix_core(data)
            zout.writestr(item, data)
    tmp.replace(path)


# ───────────────────────────── Word COM：更新目錄並轉存 PDF ─────────────────────────────

def to_windows_path(path: Path) -> str:
    if sys.platform == "win32":
        return str(path)
    out = subprocess.run(["wslpath", "-w", str(path)], capture_output=True, text=True, check=True)
    return out.stdout.strip()


def export_pdf_via_word(docx_path: Path = OUT_DOCX, pdf_path: Path = OUT_PDF) -> dict:
    """以本機 Word.Application 更新所有欄位、目錄、圖目錄與表目錄後保存 .docx 並匯出 PDF。"""
    win_docx = to_windows_path(docx_path).replace("'", "''")
    win_pdf = to_windows_path(pdf_path).replace("'", "''")
    script = f"""
$ErrorActionPreference = 'Stop'
$docxPath = '{win_docx}'
$pdfPath = '{win_pdf}'
$word = $null
$doc = $null
try {{
    $word = New-Object -ComObject Word.Application
    $word.Visible = $false
    $word.DisplayAlerts = 0
    $doc = $word.Documents.Open($docxPath, $false, $false, $false)
    for ($pass = 1; $pass -le 2; $pass++) {{
        [void]$doc.Fields.Update()
        foreach ($toc in $doc.TablesOfContents) {{ [void]$toc.Update() }}
        foreach ($tof in $doc.TablesOfFigures) {{ [void]$tof.Update() }}
        $doc.Repaginate()
    }}
    $doc.Save()
    $pages = $doc.ComputeStatistics(2)
    $tocEntries = 0
    if ($doc.TablesOfContents.Count -ge 1) {{ $tocEntries = $doc.TablesOfContents.Item(1).Range.Paragraphs.Count }}
    $tofEntries = @()
    foreach ($tof in $doc.TablesOfFigures) {{ $tofEntries += $tof.Range.Paragraphs.Count }}
    try {{
        $doc.SaveAs([ref]$pdfPath, [ref]17)
    }} catch {{
        $doc.ExportAsFixedFormat($pdfPath, 17)
    }}
    Write-Output ("PAGES=" + $pages)
    Write-Output ("TOC_COUNT=" + $doc.TablesOfContents.Count)
    Write-Output ("TOF_COUNT=" + $doc.TablesOfFigures.Count)
    Write-Output ("TOC_ENTRIES=" + $tocEntries)
    Write-Output ("TOF_ENTRIES=" + ($tofEntries -join ','))
}}
finally {{
    if ($doc -ne $null) {{ $doc.Close([ref]0) }}
    if ($word -ne $null) {{
        $word.Quit([ref]0)
        [void][System.Runtime.InteropServices.Marshal]::ReleaseComObject($word)
    }}
    [System.GC]::Collect()
    [System.GC]::WaitForPendingFinalizers()
}}
"""
    encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    proc = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
         "-EncodedCommand", encoded],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=900,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"Word 轉存 PDF 失敗（結束碼 {proc.returncode}）：\n{proc.stdout}\n{proc.stderr}")
    stats: dict[str, str] = {}
    for out_line in proc.stdout.splitlines():
        if "=" in out_line:
            key, _, val = out_line.strip().partition("=")
            stats[key] = val
    return stats


# ───────────────────────────── 自我驗證 ─────────────────────────────

def collect_docx_fonts(path: Path) -> tuple[set[str], list[str]]:
    fonts: set[str] = set()
    issues: list[str] = []
    with zipfile.ZipFile(path) as z:
        for name in z.namelist():
            if not name.endswith(".xml"):
                continue
            root = etree.fromstring(z.read(name))
            for rf in root.iter(f"{{{W_NS}}}rFonts"):
                for key, val in rf.attrib.items():
                    local = etree.QName(key).localname
                    if local.endswith("Theme") or local == "hint":
                        issues.append(f"{name}: rFonts 含 {local}={val}")
                    else:
                        fonts.add(val)
            for font in root.iter(f"{{{W_NS}}}font"):
                fonts.add(font.get(f"{{{W_NS}}}name"))
            for tag in ("latin", "ea", "cs", "font"):
                for el in root.iter(f"{{{A_NS}}}{tag}"):
                    if el.get("typeface"):
                        fonts.add(el.get("typeface"))
            for mf in root.iter(f"{{{M_NS}}}mathFont"):
                fonts.add(mf.get(f"{{{M_NS}}}val"))
    return fonts, issues


def find_banned_terms(path: Path) -> list[str]:
    hits = []
    with zipfile.ZipFile(path) as z:
        for name in z.namelist():
            if name.endswith(".xml"):
                text = z.read(name).decode("utf-8", errors="replace")
                hits += [f"{name}: {t}" for t in BANNED_TERMS if t in text]
    md_text = MD_PATH.read_text(encoding="utf-8")
    hits += [f"final-report.md: {t}" for t in BANNED_TERMS if t in md_text]
    return hits


def pdf_base_fonts(path: Path) -> set[str]:
    data = path.read_bytes()
    return {m.decode("latin-1") for m in re.findall(rb"/BaseFont\s*/([^\s/\[\]<>()]+)", data)}


def main() -> None:
    counts = build_docx()
    sanitize_docx(OUT_DOCX)
    print(f"已輸出 {OUT_DOCX.name}（{OUT_DOCX.stat().st_size:,} bytes；圖 {counts['figures']} 張、表 {counts['tables']} 個）")

    if "--no-pdf" not in sys.argv:
        stats = export_pdf_via_word(OUT_DOCX, OUT_PDF)
        sanitize_docx(OUT_DOCX)  # Word 保存後再次統一字型宣告與作者屬性（不影響版面）
        print(f"已由 Word 更新目錄並輸出 {OUT_PDF.name}（{OUT_PDF.stat().st_size:,} bytes）")
        print(f"Word 統計：總頁數 {stats.get('PAGES')}、目錄 {stats.get('TOC_COUNT')} 份"
              f"（{stats.get('TOC_ENTRIES')} 段）、圖表目錄 {stats.get('TOF_COUNT')} 份（各 {stats.get('TOF_ENTRIES')} 段）")
        if OUT_PDF.stat().st_size == 0 or not OUT_PDF.read_bytes().startswith(b"%PDF"):
            raise RuntimeError("PDF 檔案為空或格式錯誤")
        print(f"PDF 內嵌字型：{', '.join(sorted(pdf_base_fonts(OUT_PDF)))}")

    fonts, issues = collect_docx_fonts(OUT_DOCX)
    print(f"DOCX 字型宣告：{', '.join(sorted(fonts))}")
    extra = fonts - ALLOWED_FONTS
    if extra or issues:
        raise RuntimeError(f"發現不允許之字型設定：{sorted(extra)} {issues[:5]}")
    banned = find_banned_terms(OUT_DOCX)
    if banned:
        raise RuntimeError(f"發現不允許字詞：{banned}")
    print("驗證通過：字型僅含標楷體與 Times New Roman，且無不允許字詞。")


if __name__ == "__main__":
    main()
