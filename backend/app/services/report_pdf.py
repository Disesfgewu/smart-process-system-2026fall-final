"""檢驗 PDF 報表：重點數字、圖表、對話模型撰寫的分析與檢驗明細。"""

from __future__ import annotations

import os
import time
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import uuid4
from xml.sax.saxutils import escape

from reportlab.graphics.charts.barcharts import HorizontalBarChart, VerticalBarChart
from reportlab.graphics.charts.piecharts import Pie
from reportlab.graphics.shapes import Drawing, String
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from sqlalchemy.orm import Session

from app.applog import log_event
from app.config import get_settings
from app.services.report_analysis import write_report_analysis
from app.services.report_stats import collect_report_stats

FONT_CANDIDATES = [
    (os.environ.get("REPORT_FONT_PATH", ""), 0),
    ("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc", 2),
    ("/mnt/c/Windows/Fonts/msjh.ttc", 0),
    ("C:/Windows/Fonts/msjh.ttc", 0),
    ("/mnt/c/Windows/Fonts/kaiu.ttf", 0),
    ("C:/Windows/Fonts/kaiu.ttf", 0),
]
PALETTE = [colors.HexColor(c) for c in ("#2563eb", "#dc2626", "#d97706", "#16a34a", "#7c3aed", "#0891b2", "#db2777", "#4b5563")]
INK = colors.HexColor("#1f2937")
MUTED = colors.HexColor("#6b7280")
_font_name = ""


def _font() -> str:
    """註冊中文字型；找不到字型檔時改用 PDF 內建的繁體中文字型。"""
    global _font_name
    if _font_name:
        return _font_name
    for path, index in FONT_CANDIDATES:
        if path and Path(path).is_file():
            try:
                pdfmetrics.registerFont(TTFont("ReportCJK", path, subfontIndex=index))
                _font_name = "ReportCJK"
                return _font_name
            except Exception:
                continue
    pdfmetrics.registerFont(UnicodeCIDFont("MSung-Light"))
    _font_name = "MSung-Light"
    return _font_name


def _styles(font: str) -> dict[str, ParagraphStyle]:
    base = ParagraphStyle("base", fontName=font, fontSize=10.5, leading=16, textColor=INK, wordWrap="CJK")
    return {
        "title": ParagraphStyle("title", parent=base, fontSize=20, leading=28),
        "sub": ParagraphStyle("sub", parent=base, fontSize=9.5, textColor=MUTED),
        "h2": ParagraphStyle("h2", parent=base, fontSize=13.5, leading=20, spaceBefore=10, spaceAfter=4),
        "body": base,
        "bullet": ParagraphStyle("bullet", parent=base, leftIndent=12, bulletIndent=2),
        "cell": ParagraphStyle("cell", parent=base, fontSize=8.5, leading=11.5),
        "kpi": ParagraphStyle("kpi", parent=base, fontSize=17, leading=22, alignment=1),
        "kpi_label": ParagraphStyle("kpi_label", parent=base, fontSize=8.5, textColor=MUTED, alignment=1),
    }


def _caption(d: Drawing, text: str, font: str) -> None:
    d.add(String(d.width / 2, d.height - 12, text, fontName=font, fontSize=10, fillColor=INK, textAnchor="middle"))


def _pie(title: str, data: dict[str, int], font: str) -> Drawing:
    d = Drawing(82 * mm, 62 * mm)
    _caption(d, title, font)
    items = [(k, v) for k, v in data.items() if v > 0]
    if not items:
        d.add(String(d.width / 2, d.height / 2, "無資料", fontName=font, fontSize=9, fillColor=MUTED, textAnchor="middle"))
        return d
    pie = Pie()
    pie.x, pie.y, pie.width, pie.height = 10, 14, 42 * mm, 42 * mm
    pie.data = [v for _k, v in items]
    pie.labels = [f"{k} {v}" for k, v in items]
    pie.simpleLabels = 0
    pie.slices.strokeColor = colors.white
    pie.slices.fontName = font
    pie.slices.fontSize = 8
    pie.sideLabels = True
    for i in range(len(items)):
        pie.slices[i].fillColor = PALETTE[i % len(PALETTE)]
    d.add(pie)
    return d


def _bars(title: str, labels: list[str], values: list[int], font: str, horizontal: bool = False) -> Drawing:
    d = Drawing(170 * mm if not horizontal else 82 * mm, 62 * mm)
    _caption(d, title, font)
    chart = HorizontalBarChart() if horizontal else VerticalBarChart()
    chart.x, chart.y = (40, 18) if horizontal else (28, 26)
    chart.width, chart.height = d.width - chart.x - 12, d.height - chart.y - 24
    chart.data = [values or [0]]
    step = max(1, -(-len(labels) // 16))  # at most about 16 readable labels
    chart.categoryAxis.categoryNames = [n if i % step == 0 else "" for i, n in enumerate(labels)] or ["—"]
    for axis in (chart.categoryAxis, chart.valueAxis):
        axis.labels.fontName = font
        axis.labels.fontSize = 7.5
    chart.valueAxis.valueMin = 0
    top = max(values or [0])
    chart.valueAxis.valueStep = max(1, -(-top // 5))
    chart.valueAxis.valueMax = max(1, chart.valueAxis.valueStep * 5)
    chart.bars[0].fillColor = PALETTE[0]
    chart.bars[0].strokeColor = None
    d.add(chart)
    return d


def _kpis(stats: dict[str, Any], st: dict[str, ParagraphStyle]) -> Table:
    sim = stats["average_similarity_pct"]
    cells = [
        (str(stats["total_inspections"]), "檢驗次數"),
        (str(sum(stats["detections"].values())), "偵測到的零件"),
        (f"{stats['confirm_rate_pct']}%", "人工確認率"),
        (str(stats["corrected"]), "人工更正次數"),
        (f"{sim}%" if sim is not None else "—", "已知零件平均相似度"),
    ]
    row = [[Paragraph(escape(v), st["kpi"]), Paragraph(escape(k), st["kpi_label"])] for v, k in cells]
    table = Table([row], colWidths=[34 * mm] * 5)
    table.setStyle(TableStyle([
        ("BOX", (0, 0), (-1, -1), 0.6, colors.HexColor("#d1d5db")),
        ("INNERGRID", (0, 0), (-1, -1), 0.6, colors.HexColor("#d1d5db")),
        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#f3f4f6")),
        ("TOPPADDING", (0, 0), (-1, -1), 6),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
    ]))
    return table


def _analysis(text: str, st: dict[str, ParagraphStyle]) -> list[Any]:
    out: list[Any] = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        if line.startswith("##"):
            out.append(Paragraph(escape(line.lstrip("# ")), st["h2"]))
        elif line[:2] in ("- ", "• ", "* "):
            out.append(Paragraph(escape(line[2:]), st["bullet"], bulletText="•"))
        else:
            out.append(Paragraph(escape(line), st["body"]))
    return out


def _detail_table(rows: list[dict[str, Any]], st: dict[str, ParagraphStyle]) -> Table:
    head = ["時間", "工單", "結果", "說明", "人工確認"]
    data = [[Paragraph(h, st["cell"]) for h in head]]
    for r in rows:
        data.append([Paragraph(escape(str(r[k])), st["cell"]) for k in ("time", "order", "result", "summary", "confirmed")])
    table = Table(data, colWidths=[22 * mm, 20 * mm, 16 * mm, 94 * mm, 18 * mm], repeatRows=1)
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e5e7eb")),
        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#d1d5db")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f9fafb")]),
    ]))
    return table


def build_report_pdf(stats: dict[str, Any], analysis: str, author: str, out_file: Path) -> None:
    font = _font()
    st = _styles(font)
    unit = "時" if stats["timeline_granularity"] == "hour" else "日"
    story: list[Any] = [
        Paragraph("零件檢驗分析報表", st["title"]),
        Paragraph(escape(f"期間：{stats['period_label']}（{stats['start']} 至 {stats['end']}）　"
                         f"產生時間：{datetime.now().strftime('%Y-%m-%d %H:%M')}"), st["sub"]),
        Spacer(1, 8),
        _kpis(stats, st),
        Paragraph("圖表", st["h2"]),
        Table([[_pie("檢驗結果分布", stats["results"], font), _pie("零件判定分布", stats["detections"], font)]]),
        _bars(f"檢驗次數（每{unit}）", [k for k, _v in stats["timeline"]], [v for _k, v in stats["timeline"]], font),
        Table([[
            _bars("出現最多的類別", [f"類別 {c['class_id']}" for c in stats["top_classes"]][::-1],
                  [c["count"] for c in stats["top_classes"]][::-1], font, horizontal=True),
            _bars("最常短少的類別（次）", [f"類別 {c['class_id']}" for c in stats["most_shortaged"]][::-1],
                  [c["times"] for c in stats["most_shortaged"]][::-1], font, horizontal=True),
        ]]),
        Paragraph("分析", st["h2"]),
        Paragraph(escape(f"以下內容由 {author} 依本報表的統計數字撰寫，數字以圖表與明細為準。"), st["sub"]),
        *_analysis(analysis, st),
        Paragraph("檢驗明細", st["h2"]),
        _detail_table(stats["rows"], st),
    ]

    def footer(canvas: Any, doc: Any) -> None:
        canvas.setFont(font, 8)
        canvas.setFillColor(MUTED)
        canvas.drawRightString(A4[0] - 18 * mm, 10 * mm, f"第 {doc.page} 頁")

    doc = SimpleDocTemplate(str(out_file), pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm,
                            topMargin=16 * mm, bottomMargin=16 * mm, title="零件檢驗分析報表")
    doc.build(story, onFirstPage=footer, onLaterPages=footer)


def generate_pdf_report_service(
    db: Session,
    *,
    period: str = "today",
    start_date: str | None = None,
    end_date: str | None = None,
) -> dict[str, Any]:
    """產生 PDF 報表檔並回傳檔案位置；期間內沒有紀錄時回傳 ERR_NO_INSPECTIONS_IN_RANGE。"""
    t0 = time.perf_counter()
    stats = collect_report_stats(db, period=period, start_date=start_date, end_date=end_date)
    analysis, author = write_report_analysis(db, stats)
    reports_dir = get_settings().data_path / "reports"
    reports_dir.mkdir(parents=True, exist_ok=True)
    filename = f"inspection_report_{period}_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid4().hex[:8]}.pdf"
    build_report_pdf(stats, analysis, author, reports_dir / filename)
    log_event(
        "service.reports.generate_pdf",
        {"period": period, "start_date": start_date, "end_date": end_date},
        {"filename": filename, "rows": stats["total_inspections"], "author": author},
        (time.perf_counter() - t0) * 1000,
    )
    return {"file_path": f"reports/{filename}", "filename": filename, "analysis_author": author}
