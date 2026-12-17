"""階段 4 唯讀 API、資料目錄安全沙箱與前端規範驗證測試。"""

from __future__ import annotations

import re
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.config import get_settings
from app.db.models import ExpectedList, Inspection
from app.db.session import get_session_factory
from app.main import app
from tests.stage5_helpers import cleanup_uploaded_image_and_deps, make_synthetic_image


def test_classes_endpoints_and_file_sandbox() -> None:
    with TestClient(app) as client:
        sum_resp = client.get("/api/classes/summary")
        assert sum_resp.status_code == 200
        sdata = sum_resp.json()
        assert sdata["class_count"] == 24
        assert sdata["sample_count"] == 576
        assert sdata["confusing_pair_count"] >= 0

        list_resp = client.get("/api/classes?page=1&page_size=50")
        assert list_resp.status_code == 200
        ldata = list_resp.json()
        assert ldata["total"] == 24
        assert len(ldata["items"]) == 24
        first_cid = ldata["items"][0]["class_id"]

        detail_resp = client.get(f"/api/classes/{first_cid}")
        assert detail_resp.status_code == 200
        ddata = detail_resp.json()
        assert ddata["class_id"] == first_cid
        assert ddata["sample_count"] == 24
        assert len(ddata["samples"]) == 24

        missing_cls = client.get("/api/classes/999999")
        assert missing_cls.status_code == 404
        assert missing_cls.json()["code"] == "class_not_found"

        img_url = ddata["samples"][0]["image_url"]
        assert img_url.startswith("/api/files/")
        img_resp = client.get(img_url)
        assert img_resp.status_code == 200
        assert img_resp.headers["content-type"].startswith("image/png")

        for bad_url in (
            "/api/files/..%2F.env",
            "/api/files/%2e%2e/%2e%2e/etc/passwd",
            "/api/files//etc/passwd",
        ):
            bad_resp = client.get(bad_url)
            assert bad_resp.status_code in (403, 404)
            assert "OPENAI" not in bad_resp.text and "ANTHROPIC" not in bad_resp.text


def test_inspections_endpoints_and_report_download() -> None:
    reports_dir = get_settings().data_path / "reports"
    before_files = set(reports_dir.glob("*.csv")) if reports_dir.exists() else set()
    sf = get_session_factory()
    temp_img_id: int | None = None
    temp_img_path: Path | None = None
    try:
        temp_img_id, temp_img_path = make_synthetic_image((640, 480), use_scene_copy=True)
        with sf() as db:
            w2_id = int(db.execute(select(ExpectedList.list_id).where(ExpectedList.code == "W-0002")).scalar_one())
            db.add(Inspection(image_id=temp_img_id, list_id=w2_id, result="mismatch"))
            db.commit()
        with TestClient(app) as client:
            for period in ("today", "week", "month"):
                sum_p = client.get(f"/api/inspections/summary?period={period}")
                assert sum_p.status_code == 200
                list_p = client.get(f"/api/inspections?period={period}&page=1&page_size=20")
                assert list_p.status_code == 200

            # 使用不依賴執行日期的起訖區間驗證有資料的清單、結構化明細與 CSV 下載
            all_list = client.get("/api/inspections?start_date=2020-01-01&end_date=2099-12-31&page=1&page_size=20")
            assert all_list.status_code == 200
            ldata = all_list.json()
            assert ldata["total"] >= 1
            row0 = ldata["items"][0]
            assert row0["result"] in ("match", "mismatch", "undetermined")
            assert "summary" not in row0
            details = row0["details"]
            assert isinstance(details["has_expected_list"], bool)
            assert isinstance(details["shortages"], list)
            assert isinstance(details["extras"], list)

            bad_period = client.get("/api/inspections?period=invalid_range")
            assert bad_period.status_code == 400
            assert bad_period.json()["code"] == "invalid_period"

            rep_resp = client.get("/api/reports?start_date=2020-01-01&end_date=2099-12-31&format=csv")
            assert rep_resp.status_code == 200
            assert "text/csv" in rep_resp.headers["content-type"]
            csv_text = rep_resp.content.decode("utf-8-sig")
            assert "檢驗時間,工單編號,結果,說明" in csv_text
            assert "W-0002" in csv_text

            empty_rep = client.get("/api/reports?start_date=2020-01-01&end_date=2020-01-02")
            assert empty_rep.status_code == 404
            assert empty_rep.json()["code"] == "no_inspections_in_range"
    finally:
        if temp_img_id is not None and temp_img_path is not None:
            with sf() as db:
                cleanup_uploaded_image_and_deps(db, temp_img_id, temp_img_path)
        if reports_dir.exists():
            for f in reports_dir.glob("*.csv"):
                if f not in before_files:
                    f.unlink(missing_ok=True)


def test_frontend_code_rules_and_line_limits() -> None:
    repo_root = Path(__file__).resolve().parents[2]
    cjk_or_fullwidth_re = re.compile(r"[\u3000-\u303F\u4e00-\u9fff\uFF00-\uFFEF]")
    color_re = re.compile(r"(#[0-9A-Fa-f]{3,8}\b|rgba?\s*\()")

    for py_file in (repo_root / "backend" / "app").rglob("*.py"):
        assert len(py_file.read_text(encoding="utf-8").splitlines()) < 300, py_file.name

    frontend_src = repo_root / "frontend" / "src"
    for f in frontend_src.rglob("*"):
        if f.suffix not in (".ts", ".tsx", ".css"):
            continue
        text = f.read_text(encoding="utf-8")
        lines = text.splitlines()
        assert len(lines) < 300, f"{f.name} exceeds 300 lines ({len(lines)})"
        if f.name != "tokens.css":
            assert not color_re.search(text), f"Hardcoded color in {f.name}"
        if f.suffix in (".tsx",) or f.parent.name == "api":
            assert "style=" not in text, f"Inline style= found in {f.name}"
            for line_no, line in enumerate(lines, start=1):
                code_part = line.split("//")[0]
                assert not cjk_or_fullwidth_re.search(code_part), f"Hardcoded CJK/punct in {f.name}:{line_no}"
