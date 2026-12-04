"""將 docs/report/final-report.md 轉換為正式學術排版之 Word 報告書（docs/report/final-report.docx）。"""

from __future__ import annotations

import re
from pathlib import Path

from PIL import Image
from docx import Document
from docx.enum.table import WD_ALIGN_VERTICAL, WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import nsdecls, qn
from docx.shared import Cm, Inches, Pt, RGBColor

REPORT_DIR = Path(__file__).resolve().parent
MD_PATH = REPORT_DIR / "final-report.md"
OUT_PATH = REPORT_DIR / "final-report.docx"

FONT_CJK = "標楷體"
FONT_LATIN = "Times New Roman"

NAVY = RGBColor(0x1E, 0x3A, 0x5F)
BLUE = RGBColor(0x25, 0x63, 0xEB)
TEXT_DARK = RGBColor(0x1F, 0x29, 0x37)
MUTED = RGBColor(0x64, 0x74, 0x8B)
WHITE = RGBColor(0xFF, 0xFF, 0xFF)


def set_run_font(run, font_name: str = FONT_LATIN, size_pt: float = 12.0, bold: bool = False,
                 italic: bool = False, color: RGBColor = TEXT_DARK) -> None:
    run.font.name = font_name
    run.font.size = Pt(size_pt)
    run.bold = bold
    run.italic = italic
    run.font.color.rgb = color
    rpr = run._r.get_or_add_rPr()
    rfonts = rpr.find(qn("w:rFonts"))
    if rfonts is None:
        rfonts = OxmlElement("w:rFonts")
        rpr.insert(0, rfonts)
    rfonts.set(qn("w:ascii"), font_name)
    rfonts.set(qn("w:hAnsi"), font_name)
    rfonts.set(qn("w:eastAsia"), FONT_CJK)
    rfonts.set(qn("w:cs"), font_name)


def set_cell_shading(cell, fill_hex: str) -> None:
    shading = parse_xml(f'<w:shd {nsdecls("w")} w:fill="{fill_hex}"/>')
    cell._tc.get_or_add_tcPr().append(shading)


def set_cell_margins(cell, top: int = 80, bottom: int = 80, left: int = 110, right: int = 110) -> None:
    tc_pr = cell._tc.get_or_add_tcPr()
    tc_mar = OxmlElement("w:tcMar")
    for side, val in (("top", top), ("bottom", bottom), ("left", left), ("right", right)):
        node = OxmlElement(f"w:{side}")
        node.set(qn("w:w"), str(val))
        node.set(qn("w:type"), "dxa")
        tc_mar.append(node)
    tc_pr.append(tc_mar)


def set_table_borders(table, border_hex: str = "CBD5E1") -> None:
    tbl_pr = table._tbl.tblPr
    borders = parse_xml(
        f'<w:tblBorders {nsdecls("w")}>'
        f'  <w:top w:val="single" w:sz="6" w:space="0" w:color="1E3A5F"/>'
        f'  <w:bottom w:val="single" w:sz="6" w:space="0" w:color="1E3A5F"/>'
        f'  <w:left w:val="none"/>'
        f'  <w:right w:val="none"/>'
        f'  <w:insideH w:val="single" w:sz="4" w:space="0" w:color="{border_hex}"/>'
        f'  <w:insideV w:val="single" w:sz="4" w:space="0" w:color="{border_hex}"/>'
        f'</w:tblBorders>'
    )
    tbl_pr.append(borders)


def set_paragraph_border_bottom(paragraph, color_hex: str = "2563EB", sz: str = "10") -> None:
    ppr = paragraph._p.get_or_add_pPr()
    pbdr = parse_xml(
        f'<w:pBdr {nsdecls("w")}>'
        f'  <w:bottom w:val="single" w:sz="{sz}" w:space="4" w:color="{color_hex}"/>'
        f'</w:pBdr>'
    )
    ppr.append(pbdr)


def set_callout_style(paragraph, border_hex: str = "2563EB", fill_hex: str = "F1F5F9") -> None:
    ppr = paragraph._p.get_or_add_pPr()
    pbdr = parse_xml(
        f'<w:pBdr {nsdecls("w")}>'
        f'  <w:left w:val="single" w:sz="18" w:space="8" w:color="{border_hex}"/>'
        f'</w:pBdr>'
    )
    shd = parse_xml(f'<w:shd {nsdecls("w")} w:fill="{fill_hex}"/>')
    ppr.append(pbdr)
    ppr.append(shd)


def add_page_number_field(run) -> None:
    fld_begin = OxmlElement("w:fldChar")
    fld_begin.set(qn("w:fldCharType"), "begin")
    instr = OxmlElement("w:instrText")
    instr.set(qn("xml:space"), "preserve")
    instr.text = "PAGE"
    fld_sep = OxmlElement("w:fldChar")
    fld_sep.set(qn("w:fldCharType"), "separate")
    fld_end = OxmlElement("w:fldChar")
    fld_end.set(qn("w:fldCharType"), "end")
    run._r.append(fld_begin)
    run._r.append(instr)
    run._r.append(fld_sep)
    run._r.append(fld_end)


INLINE_TOKEN_RE = re.compile(
    r'(\*\*[^*]+\*\*|`[^`]+`|\[([^\]]+)\]\(([^)]+)\))'
)


def append_inline_runs(paragraph, text: str, size_pt: float = 12.0,
                       default_color: RGBColor = TEXT_DARK, base_bold: bool = False) -> None:
    pos = 0
    for m in INLINE_TOKEN_RE.finditer(text):
        if m.start() > pos:
            r = paragraph.add_run(text[pos:m.start()])
            set_run_font(r, FONT_LATIN, size_pt, bold=base_bold, color=default_color)
        token = m.group(0)
        if token.startswith("**") and token.endswith("**"):
            inner = token[2:-2]
            if "`" in inner:
                append_inline_runs(paragraph, inner, size_pt=size_pt, default_color=default_color, base_bold=True)
            else:
                r = paragraph.add_run(inner)
                set_run_font(r, FONT_LATIN, size_pt, bold=True, color=default_color)
        elif token.startswith("`") and token.endswith("`"):
            r = paragraph.add_run(token[1:-1])
            set_run_font(r, FONT_LATIN, max(size_pt - 0.5, 9.0), bold=base_bold, color=NAVY)
        elif token.startswith("["):
            label = m.group(2).strip("`")
            r = paragraph.add_run(label)
            set_run_font(r, FONT_LATIN, size_pt, bold=base_bold, color=BLUE)
        pos = m.end()
    if pos < len(text):
        r = paragraph.add_run(text[pos:])
        set_run_font(r, FONT_LATIN, size_pt, bold=base_bold, color=default_color)


def add_cover_page(doc: Document, title: str, meta_rows: list[tuple[str, str]]) -> None:
    # 頂部留白與課程標示
    p_top = doc.add_paragraph()
    p_top.paragraph_format.space_before = Pt(36)
    p_top.paragraph_format.space_after = Pt(12)
    p_top.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r = p_top.add_run("智慧製程系統（2026 秋季）")
    set_run_font(r, FONT_LATIN, 16, bold=True, color=BLUE)

    p_sub = doc.add_paragraph()
    p_sub.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p_sub.paragraph_format.space_after = Pt(28)
    r = p_sub.add_run("期末專題報告書")
    set_run_font(r, FONT_LATIN, 26, bold=True, color=NAVY)

    # 裝飾分隔線
    p_rule = doc.add_paragraph()
    p_rule.paragraph_format.space_after = Pt(28)
    set_paragraph_border_bottom(p_rule, color_hex="2563EB", sz="18")

    # 主標題
    p_title = doc.add_paragraph()
    p_title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p_title.paragraph_format.space_before = Pt(8)
    p_title.paragraph_format.space_after = Pt(16)
    p_title.paragraph_format.line_spacing = 1.35
    parts = title.split("：", 1)
    r1 = p_title.add_run(parts[0])
    set_run_font(r1, FONT_LATIN, 24, bold=True, color=NAVY)
    if len(parts) == 2:
        p_t2 = doc.add_paragraph()
        p_t2.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p_t2.paragraph_format.space_after = Pt(40)
        p_t2.paragraph_format.line_spacing = 1.4
        r2 = p_t2.add_run(parts[1])
        set_run_font(r2, FONT_LATIN, 15, bold=True, color=TEXT_DARK)

    # 基本資訊表
    tbl = doc.add_table(rows=len(meta_rows), cols=2)
    tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
    set_table_borders(tbl, border_hex="CBD5E1")
    col_widths = [Cm(3.6), Cm(12.2)]
    for idx, (k, v) in enumerate(meta_rows):
        row = tbl.rows[idx]
        tr_pr = row._tr.get_or_add_trPr()
        tr_pr.append(OxmlElement("w:cantSplit"))
        c0, c1 = row.cells[0], row.cells[1]
        c0.width, c1.width = col_widths[0], col_widths[1]
        set_cell_shading(c0, "EEF2FF")
        set_cell_shading(c1, "FFFFFF" if idx % 2 == 0 else "F8FAFC")
        set_cell_margins(c0, top=100, bottom=100, left=140, right=120)
        set_cell_margins(c1, top=100, bottom=100, left=140, right=140)
        c0.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
        c1.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
        p0 = c0.paragraphs[0]
        p0.paragraph_format.space_before = Pt(0)
        p0.paragraph_format.space_after = Pt(0)
        rk = p0.add_run(k)
        set_run_font(rk, FONT_LATIN, 11.5, bold=True, color=NAVY)
        p1 = c1.paragraphs[0]
        p1.paragraph_format.space_before = Pt(0)
        p1.paragraph_format.space_after = Pt(0)
        append_inline_runs(p1, v, size_pt=11.5, default_color=TEXT_DARK)

    p_foot = doc.add_paragraph()
    p_foot.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p_foot.paragraph_format.space_before = Pt(56)
    rf = p_foot.add_run("中華民國 115 年 12 月")
    set_run_font(rf, FONT_LATIN, 13, bold=False, color=MUTED)

    doc.add_page_break()


def add_markdown_table(doc: Document, headers: list[str], rows: list[list[str]]) -> None:
    ncols = len(headers)
    tbl = doc.add_table(rows=1 + len(rows), cols=ncols)
    tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
    tbl.autofit = True
    set_table_borders(tbl)

    font_size = 10.0 if ncols <= 5 else (9.0 if ncols <= 8 else 8.0)
    pad_lr = 90 if ncols <= 5 else (55 if ncols <= 8 else 40)

    # 表頭列
    hdr_row = tbl.rows[0]
    tr_pr = hdr_row._tr.get_or_add_trPr()
    tr_pr.append(OxmlElement("w:tblHeader"))
    tr_pr.append(OxmlElement("w:cantSplit"))
    for j, text in enumerate(headers):
        cell = hdr_row.cells[j]
        set_cell_shading(cell, "1E3A5F")
        set_cell_margins(cell, top=80, bottom=80, left=pad_lr, right=pad_lr)
        cell.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
        p = cell.paragraphs[0]
        p.paragraph_format.space_before = Pt(0)
        p.paragraph_format.space_after = Pt(0)
        p.paragraph_format.line_spacing = 1.15
        append_inline_runs(p, text.strip(), size_pt=font_size, default_color=WHITE, base_bold=True)

    # 資料列
    for i, rdata in enumerate(rows):
        row = tbl.rows[i + 1]
        row._tr.get_or_add_trPr().append(OxmlElement("w:cantSplit"))
        bg = "FFFFFF" if i % 2 == 0 else "F8FAFC"
        for j in range(ncols):
            val = rdata[j].strip() if j < len(rdata) else ""
            cell = row.cells[j]
            set_cell_shading(cell, bg)
            set_cell_margins(cell, top=65, bottom=65, left=pad_lr, right=pad_lr)
            cell.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
            p = cell.paragraphs[0]
            p.paragraph_format.space_before = Pt(0)
            p.paragraph_format.space_after = Pt(0)
            p.paragraph_format.line_spacing = 1.15
            append_inline_runs(p, val, size_pt=font_size, default_color=TEXT_DARK)

    sp = doc.add_paragraph()
    sp.paragraph_format.space_before = Pt(0)
    sp.paragraph_format.space_after = Pt(6)


def add_figure(doc: Document, rel_path: str, alt_text: str) -> None:
    img_path = (REPORT_DIR / rel_path).resolve()
    if not img_path.exists():
        p = doc.add_paragraph()
        r = p.add_run(f"[找不到圖檔：{rel_path}]")
        set_run_font(r, FONT_LATIN, 10.0, color=MUTED)
        return

    with Image.open(img_path) as im:
        w_px, h_px = im.size

    max_w_in = 6.25  # 約 15.88 cm，A4 減去左右 2.5 cm 邊界
    max_h_in = 7.4   # 避免單張高圖跨頁裁切（特別是直式流程圖）
    aspect = h_px / max(w_px, 1)
    width_in = max_w_in
    height_in = width_in * aspect
    if height_in > max_h_in:
        height_in = max_h_in
        width_in = height_in / aspect

    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.space_before = Pt(6)
    p.paragraph_format.space_after = Pt(4)
    p.paragraph_format.keep_with_next = True
    run = p.add_run()
    run.add_picture(str(img_path), width=Inches(width_in))


def split_table_row(line: str) -> list[str]:
    stripped = line.strip()
    if stripped.startswith("|"):
        stripped = stripped[1:]
    if stripped.endswith("|"):
        stripped = stripped[:-1]
    return [c.strip() for c in stripped.split("|")]


def build_docx() -> None:
    raw = MD_PATH.read_text(encoding="utf-8")
    lines = raw.splitlines()

    doc = Document()

    # 檔案中繼資料（不含任何 AI 標籤）
    doc.core_properties.title = "零件檢驗助理：期末專題報告書"
    doc.core_properties.author = "陳羿錦"
    doc.core_properties.subject = "智慧製程系統期末專題報告書"
    doc.core_properties.comments = ""

    # 頁面設定：A4、2.5 cm 邊界、封面首頁不同頁首頁尾
    section = doc.sections[0]
    section.page_width = Cm(21.0)
    section.page_height = Cm(29.7)
    section.top_margin = Cm(2.3)
    section.bottom_margin = Cm(2.3)
    section.left_margin = Cm(2.4)
    section.right_margin = Cm(2.4)
    section.different_first_page_header_footer = True

    # 內文頁首與頁尾
    hdr = section.header.paragraphs[0]
    hdr.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    rh = hdr.add_run("零件檢驗助理｜智慧製程系統期末專題報告書")
    set_run_font(rh, FONT_LATIN, 9.5, color=MUTED)
    set_paragraph_border_bottom(hdr, color_hex="CBD5E1", sz="4")

    ftr = section.footer.paragraphs[0]
    ftr.alignment = WD_ALIGN_PARAGRAPH.CENTER
    rf1 = ftr.add_run("第 ")
    set_run_font(rf1, FONT_LATIN, 9.5, color=MUTED)
    rf_num = ftr.add_run()
    set_run_font(rf_num, FONT_LATIN, 9.5, color=MUTED)
    add_page_number_field(rf_num)
    rf2 = ftr.add_run(" 頁")
    set_run_font(rf2, FONT_LATIN, 9.5, color=MUTED)

    # 基礎 Normal 樣式（中文標楷體、英文 Times New Roman）
    normal = doc.styles["Normal"]
    normal.font.name = FONT_LATIN
    normal.font.size = Pt(12.0)
    normal.font.color.rgb = TEXT_DARK
    n_rfonts = normal._element.get_or_add_rPr().get_or_add_rFonts()
    n_rfonts.set(qn("w:ascii"), FONT_LATIN)
    n_rfonts.set(qn("w:hAnsi"), FONT_LATIN)
    n_rfonts.set(qn("w:eastAsia"), FONT_CJK)
    n_rfonts.set(qn("w:cs"), FONT_LATIN)

    # 解析封面標題與基本資訊表（前 14 行）
    title = lines[0].lstrip("# ").strip()
    meta_rows: list[tuple[str, str]] = []
    idx = 1
    while idx < len(lines):
        ln = lines[idx].strip()
        if ln == "---":
            idx += 1
            break
        if ln.startswith("|") and not re.match(r"^\|\s*-+", ln):
            cols = split_table_row(ln)
            if len(cols) >= 2 and cols[0] != "項目":
                meta_rows.append((cols[0], cols[1]))
        idx += 1

    add_cover_page(doc, title, meta_rows)

    # 逐行解析 Markdown 內文
    in_code = False
    code_lang = ""
    code_buf: list[str] = []
    chapter_started = False

    while idx < len(lines):
        line = lines[idx]
        stripped = line.strip()

        # 程式碼區塊
        if stripped.startswith("```"):
            if not in_code:
                in_code = True
                code_lang = stripped[3:].strip().lower()
                code_buf = []
            else:
                in_code = False
                # Mermaid 區塊改以報告中已嵌入的高解析度圖檔呈現，不在 Word 中印出原始語法
                if code_lang != "mermaid" and code_buf:
                    p_code = doc.add_paragraph()
                    p_code.paragraph_format.space_before = Pt(4)
                    p_code.paragraph_format.space_after = Pt(8)
                    p_code.paragraph_format.left_indent = Cm(0.4)
                    p_code.paragraph_format.line_spacing = 1.15
                    set_callout_style(p_code, border_hex="64748B", fill_hex="F8FAFC")
                    r = p_code.add_run("\n".join(code_buf))
                    set_run_font(r, FONT_LATIN, 10.0, color=NAVY)
                code_lang = ""
                code_buf = []
            idx += 1
            continue

        if in_code:
            code_buf.append(line)
            idx += 1
            continue

        # 空行或分隔線
        if not stripped or stripped == "---":
            idx += 1
            continue

        # 圖片 ![alt](path)
        m_img = re.match(r"^!\[([^\]]*)\]\(([^)]+)\)$", stripped)
        if m_img:
            add_figure(doc, m_img.group(2).strip(), m_img.group(1).strip())
            idx += 1
            continue

        # H2 章標題
        if stripped.startswith("## "):
            heading_text = stripped[3:].strip()
            if chapter_started and any(
                heading_text.startswith(prefix)
                for prefix in ("壹、", "貳、", "參、", "肆、", "伍、", "陸、", "柒、", "附錄")
            ):
                doc.add_page_break()
            if heading_text.startswith("壹、"):
                chapter_started = True
            p = doc.add_paragraph()
            p.paragraph_format.space_before = Pt(10)
            p.paragraph_format.space_after = Pt(8)
            p.paragraph_format.keep_with_next = True
            set_paragraph_border_bottom(p, color_hex="2563EB", sz="10")
            r = p.add_run(heading_text)
            set_run_font(r, FONT_LATIN, 16.5, bold=True, color=NAVY)
            idx += 1
            continue

        # H3 節標題
        if stripped.startswith("### "):
            heading_text = stripped[4:].strip()
            # 跳過純「二、ER 模型（Mermaid）」小節標題，避免下方無圖顯得突兀（改以圖 2 說明承接）
            if "Mermaid" in heading_text:
                idx += 1
                continue
            p = doc.add_paragraph()
            p.paragraph_format.space_before = Pt(12)
            p.paragraph_format.space_after = Pt(5)
            p.paragraph_format.keep_with_next = True
            r = p.add_run(heading_text)
            set_run_font(r, FONT_LATIN, 13.5, bold=True, color=BLUE)
            idx += 1
            continue

        # H4 小節標題
        if stripped.startswith("#### "):
            heading_text = stripped[5:].strip()
            p = doc.add_paragraph()
            p.paragraph_format.space_before = Pt(8)
            p.paragraph_format.space_after = Pt(4)
            p.paragraph_format.keep_with_next = True
            r = p.add_run(heading_text)
            set_run_font(r, FONT_LATIN, 12.0, bold=True, color=NAVY)
            idx += 1
            continue

        # 引用區塊（多用於圖說）
        if stripped.startswith("> "):
            quote_text = stripped[2:].strip()
            p = doc.add_paragraph()
            p.paragraph_format.space_before = Pt(2)
            p.paragraph_format.space_after = Pt(8)
            p.paragraph_format.left_indent = Cm(0.3)
            p.paragraph_format.right_indent = Cm(0.3)
            p.paragraph_format.line_spacing = 1.3
            set_callout_style(p, border_hex="2563EB", fill_hex="F1F5F9")
            append_inline_runs(p, quote_text, size_pt=10.5, default_color=TEXT_DARK)
            idx += 1
            continue

        # Markdown 表格
        if stripped.startswith("|") and idx + 1 < len(lines) and re.match(r"^\|\s*[-:]+", lines[idx + 1].strip()):
            headers = split_table_row(stripped)
            idx += 2
            rows: list[list[str]] = []
            while idx < len(lines) and lines[idx].strip().startswith("|"):
                rows.append(split_table_row(lines[idx]))
                idx += 1
            add_markdown_table(doc, headers, rows)
            continue

        # 無序清單
        m_ul = re.match(r"^(\s*)- (.+)$", line)
        if m_ul:
            indent_level = len(m_ul.group(1)) // 2
            item_text = m_ul.group(2).strip()
            p = doc.add_paragraph()
            p.paragraph_format.left_indent = Cm(0.6 + indent_level * 0.5)
            p.paragraph_format.first_line_indent = Cm(-0.35)
            p.paragraph_format.space_before = Pt(1.5)
            p.paragraph_format.space_after = Pt(3)
            p.paragraph_format.line_spacing = 1.35
            bullet = "• " if indent_level == 0 else "◦ "
            rb = p.add_run(bullet)
            set_run_font(rb, FONT_LATIN, 11.5, bold=True, color=BLUE)
            append_inline_runs(p, item_text, size_pt=11.5)
            idx += 1
            continue

        # 有序清單
        m_ol = re.match(r"^(\s*)(\d+)\. (.+)$", line)
        if m_ol:
            indent_level = len(m_ol.group(1)) // 2
            num_str = m_ol.group(2)
            item_text = m_ol.group(3).strip()
            p = doc.add_paragraph()
            p.paragraph_format.left_indent = Cm(0.75 + indent_level * 0.5)
            p.paragraph_format.first_line_indent = Cm(-0.45)
            p.paragraph_format.space_before = Pt(1.5)
            p.paragraph_format.space_after = Pt(3.5)
            p.paragraph_format.line_spacing = 1.35
            rn = p.add_run(f"{num_str}. ")
            set_run_font(rn, FONT_LATIN, 11.5, bold=True, color=NAVY)
            append_inline_runs(p, item_text, size_pt=11.5)
            idx += 1
            continue

        # 一般段落（含表標題如 **表 2-1 ...**）
        p = doc.add_paragraph()
        is_table_title = stripped.startswith("**表 ")
        p.paragraph_format.space_before = Pt(8 if is_table_title else 2)
        p.paragraph_format.space_after = Pt(4 if is_table_title else 6)
        p.paragraph_format.line_spacing = 1.4
        if is_table_title:
            p.paragraph_format.keep_with_next = True
        append_inline_runs(p, stripped, size_pt=12.0, default_color=NAVY if is_table_title else TEXT_DARK)
        idx += 1

    doc.save(str(OUT_PATH))
    print(f"已輸出 {OUT_PATH.relative_to(REPORT_DIR.parent.parent)}（{OUT_PATH.stat().st_size:,} bytes）")


if __name__ == "__main__":
    build_docx()
