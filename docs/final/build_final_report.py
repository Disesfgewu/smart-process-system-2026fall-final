"""將 docs/final/FINAL_REPORT.md 轉為 Word 與 PDF（沿用 docs/report/build_docx.py 之排版與 Word 轉檔）。

FINAL_REPORT.md 以 GitHub 閱讀為主（章為 `##`），本程式先轉成 build_docx 所需之格式
（章為 `#`、封面欄位、插入目錄），再呼叫其排版、字型檢查與 Word COM 匯出 PDF。

用法（Windows，需 python-docx、lxml、pillow 與本機 Microsoft Word）：
    python docs/final/build_final_report.py            # 產生 .docx 與 .pdf
    python docs/final/build_final_report.py --no-pdf   # 只產生 .docx
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "report"))

import build_docx as bd  # noqa: E402
from docx import Document  # noqa: E402

SOURCE = HERE / "FINAL_REPORT.md"
TITLE_ZH = "結合 MCP 工具與 DINOv2 特徵之對話式零件檢驗助理\\n期末成果報告"
COVER_LABEL = "智慧加工系統（2026 秋季）期末專題"
COVER_DATE = "中華民國 115 年 12 月"


def to_builder_markdown(text: str) -> str:
    """把 GitHub 閱讀用之 Markdown 轉為 build_docx 之格式。"""
    lines = text.splitlines()
    cover_end = lines.index("---")
    out: list[str] = [f"# {TITLE_ZH}", ""]
    for line in lines[1:cover_end]:
        if line.startswith(">"):
            continue  # 閱讀說明只放在 Markdown 版
        out.append(line)
    out += [COVER_LABEL, "", COVER_DATE, "", "---", ""]

    for line in lines[cover_end + 1:]:
        if line.startswith("## 第一章"):
            out += ["# 目錄", ""]
        if line.startswith("#### "):
            line = "### " + line[5:]
        elif line.startswith("### "):
            line = "## " + line[4:]
        elif line.startswith("## "):
            line = "# " + line[3:]
        elif line.startswith("> "):
            line = line[2:]
        out.append(line)
    return "\n".join(out) + "\n"


def main() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        md = Path(tmp) / "final-report-for-docx.md"
        md.write_text(to_builder_markdown(SOURCE.read_text(encoding="utf-8")), encoding="utf-8")

        bd.REPORT_DIR = HERE  # 圖檔路徑相對於 docs/final
        bd.MD_PATH = md
        # --stem 另存新檔名，避免覆蓋使用者正在 Word 中編輯的 FINAL_REPORT.docx
        stem = sys.argv[sys.argv.index("--stem") + 1] if "--stem" in sys.argv else "FINAL_REPORT"
        bd.OUT_DOCX = HERE / f"{stem}.docx"
        bd.OUT_PDF = HERE / f"{stem}.pdf"
        bd.DOC_TITLE = TITLE_ZH.replace("\\n", "：")
        bd.RUNNING_TITLE = "對話式零件檢驗助理　期末成果報告"

        counts = bd.build_docx()
        doc = Document(str(bd.OUT_DOCX))
        doc.core_properties.subject = "智慧加工系統（2026 秋季）期末成果報告"
        doc.core_properties.category = "期末成果報告"
        doc.core_properties.keywords = "Model Context Protocol; DINOv2; 少樣本分類; 開放集辨識; 人機協作; 零件點交"
        doc.save(str(bd.OUT_DOCX))
        bd.sanitize_docx(bd.OUT_DOCX)
        print(f"已輸出 {bd.OUT_DOCX.name}（圖 {counts['figures']} 張、表 {counts['tables']} 個）")

        if "--no-pdf" not in sys.argv:
            stats = bd.export_pdf_via_word(bd.OUT_DOCX, bd.OUT_PDF)
            bd.sanitize_docx(bd.OUT_DOCX)
            if not bd.OUT_PDF.read_bytes().startswith(b"%PDF"):
                raise RuntimeError("PDF 檔案格式錯誤")
            print(f"已輸出 {bd.OUT_PDF.name}：{stats.get('PAGES')} 頁；目錄 {stats.get('TOC_ENTRIES')} 段")

        fonts, issues = bd.collect_docx_fonts(bd.OUT_DOCX)
        if fonts - bd.ALLOWED_FONTS or issues:
            raise RuntimeError(f"不允許之字型設定：{sorted(fonts - bd.ALLOWED_FONTS)} {issues[:5]}")
        banned = bd.find_banned_terms(bd.OUT_DOCX)
        if banned:
            raise RuntimeError(f"發現不允許字詞：{banned}")
        print("驗證通過：字型僅含標楷體與 Times New Roman。")


if __name__ == "__main__":
    main()
