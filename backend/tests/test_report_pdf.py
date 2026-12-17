"""PDF 報表：統計、規則摘要退路、PDF 組版與下載 API（不呼叫雲端模型）。"""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app.config import get_settings
from app.db.session import get_session_factory
from app.main import app
from app.services import report_analysis, report_pdf
from app.services.report_stats import collect_report_stats

STATS = {
    "period_label": "今日", "start": "2026-12-16 00:00", "end": "2026-12-16 18:00",
    "total_inspections": 3, "with_work_order": 1,
    "results": {"不符": 1, "不確定": 2}, "detections": {"已知": 4, "不確定": 1, "沒看過": 1},
    "average_similarity_pct": 92.5,
    "top_classes": [{"class_id": 3, "count": 3}, {"class_id": 5, "count": 1}],
    "most_shortaged": [{"class_id": 6, "times": 1}],
    "confirmed": 2, "corrected": 1, "confirm_rate_pct": 66.7,
    "timeline_granularity": "hour", "timeline": [(f"{h:02d}", 1 if h in (9, 10, 16) else 0) for h in range(24)],
    "rows": [{"time": "12/16 09:00", "order": "W-0002", "result": "不符", "summary": "類別 6 少 1 個", "confirmed": "已確認"}],
}


def test_fallback_analysis_when_model_fails(monkeypatch) -> None:
    async def broken(api_cfg: dict, prompt: str) -> str:
        raise RuntimeError("service down")

    monkeypatch.setattr(report_analysis, "resolve_active_chat_model", lambda db: (1, "fake-model", {}))
    monkeypatch.setattr(report_analysis, "_ask", broken)
    text, author = report_analysis.write_report_analysis(None, STATS)
    assert author == "系統規則"
    assert "## 整體狀況" in text and "類別 6" in text and "共檢驗 3 次" in text


def test_model_analysis_is_cleaned(monkeypatch) -> None:
    async def fake(api_cfg: dict, prompt: str) -> str:
        assert "\"total_inspections\": 3" in prompt and "rows" not in prompt
        return "# 整體狀況\n共 **3** 次。\n## 觀察\n- 類別 3 最多"

    monkeypatch.setattr(report_analysis, "resolve_active_chat_model", lambda db: (1, "fake-model", {}))
    monkeypatch.setattr(report_analysis, "_ask", fake)
    text, author = report_analysis.write_report_analysis(None, STATS)
    assert author == "fake-model"
    assert text.startswith("## 整體狀況") and "**" not in text

    async def plain(api_cfg: dict, prompt: str) -> str:
        return "共檢驗 3 次。"

    monkeypatch.setattr(report_analysis, "_ask", plain)
    assert report_analysis.write_report_analysis(None, STATS) == ("## 分析摘要\n共檢驗 3 次。", "fake-model")


def test_build_report_pdf(tmp_path: Path) -> None:
    out = tmp_path / "r.pdf"
    report_pdf.build_report_pdf(STATS, "## 整體狀況\n共檢驗 3 次。\n## 觀察\n- 類別 3 最多", "fake-model", out)
    data = out.read_bytes()
    assert data.startswith(b"%PDF") and len(data) > 5000


def test_pdf_report_api(monkeypatch) -> None:
    monkeypatch.setattr(report_pdf, "write_report_analysis", lambda db, stats: ("## 整體狀況\n測試。", "fake-model"))
    with get_session_factory()() as db:
        stats = collect_report_stats(db, start_date="2020-01-01", end_date="2099-12-31")
    assert stats["total_inspections"] == len(stats["rows"]) > 0
    assert sum(v for _k, v in stats["timeline"]) == stats["total_inspections"]

    reports_dir = get_settings().data_path / "reports"
    before = set(reports_dir.glob("*.pdf")) if reports_dir.exists() else set()
    try:
        with TestClient(app) as client:
            resp = client.get("/api/reports?start_date=2020-01-01&end_date=2099-12-31")
            assert resp.status_code == 200
            assert resp.headers["content-type"] == "application/pdf"
            assert resp.content.startswith(b"%PDF")
            assert client.get("/api/reports?format=xls").status_code in (400, 422)
            empty = client.get("/api/reports?start_date=2020-01-01&end_date=2020-01-02")
            assert empty.status_code == 404 and empty.json()["code"] == "no_inspections_in_range"
    finally:
        for f in set(reports_dir.glob("*.pdf")) - before:
            f.unlink()


def test_inspections_without_order_are_their_own_result() -> None:
    """No work order means nothing was compared; it must not be reported as an uncertain result."""
    import uuid

    from app.db.models import Inspection, UploadedImage
    from app.services.report_stats import NO_ORDER_LABEL

    with get_session_factory()() as db:
        try:
            img = UploadedImage(file_path=f"uploads/pytest-{uuid.uuid4().hex}.png", width=10, height=10)
            db.add(img)
            db.flush()
            db.add(Inspection(image_id=img.image_id, result="undetermined"))
            db.flush()
            stats = collect_report_stats(db, period="today")
            assert stats["results"].get(NO_ORDER_LABEL, 0) >= 1
            assert sum(stats["results"].values()) == stats["total_inspections"]
            assert any(r["result"] == NO_ORDER_LABEL and r["order"] == "—" for r in stats["rows"])
        finally:
            db.rollback()
