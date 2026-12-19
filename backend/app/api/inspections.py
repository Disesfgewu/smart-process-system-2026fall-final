"""檢驗紀錄與報表下載路由（SPEC 7.5）。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from fastapi.responses import FileResponse
from pydantic import field_validator
from app.errors import AppError
from pydantic import BaseModel, StrictInt
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db.session import get_db
from app.services.chat_inspections import find_same_in_inspection_service, get_inspection_detail_service
from app.services.inspection_confirm import confirm_inspection_service
from app.services.inspection_order import assign_inspection_order_service, order_suggestions_service
from app.services.report_pdf import generate_pdf_report_service
from app.services.reports import (
    generate_report_service,
    get_inspections_summary_service,
    list_inspections_service,
)

router = APIRouter(prefix="/api", tags=["inspections"])


class ConfirmInspectionBody(BaseModel):
    confirmed_counts: dict[str, StrictInt] | None = None
    confirmed_note: str | None = None
    list_id: StrictInt | None = None

    @field_validator("confirmed_counts", mode="before")
    @classmethod
    def validate_counts(cls, value):
        if value is not None and (not isinstance(value, dict) or any(type(v) is not int for v in value.values())):
            raise AppError("invalid_confirmed_counts", "各類別數量請填寫零或正整數。")
        return value


class FindSameBody(BaseModel):
    detection_id: int


class AssignOrderBody(BaseModel):
    list_id: StrictInt


@router.get("/inspections/summary")
def get_inspections_summary(
    period: str = Query("today"),
    start_date: str | None = Query(None),
    end_date: str | None = Query(None),
    db: Session = Depends(get_db),
):
    return get_inspections_summary_service(
        db, period=period, start_date=start_date, end_date=end_date
    )


@router.get("/inspections")
def list_inspections(
    period: str = Query("today"),
    start_date: str | None = Query(None),
    end_date: str | None = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=200),
    db: Session = Depends(get_db),
):
    return list_inspections_service(
        db,
        period=period,
        start_date=start_date,
        end_date=end_date,
        page=page,
        page_size=page_size,
    )


@router.get("/reports")
def download_report(
    period: str = Query("today"),
    start_date: str | None = Query(None),
    end_date: str | None = Query(None),
    format: str = Query("pdf", pattern="^(pdf|csv)$"),
    db: Session = Depends(get_db),
):
    """預設為含圖表與分析的 PDF 報表；format=csv 時為檢驗明細 CSV。"""
    if format == "csv":
        result = generate_report_service(db, period=period, start_date=start_date, end_date=end_date)
        media_type = "text/csv; charset=utf-8"
    else:
        result = generate_pdf_report_service(db, period=period, start_date=start_date, end_date=end_date)
        media_type = "application/pdf"
    out_file = get_settings().data_path / result["file_path"]
    return FileResponse(out_file, media_type=media_type, filename=result["filename"])


@router.get("/inspections/{inspection_id}")
def get_inspection_detail(
    inspection_id: int,
    db: Session = Depends(get_db),
):
    return get_inspection_detail_service(db, inspection_id)


@router.post("/inspections/{inspection_id}/find-same")
def find_same_parts(
    inspection_id: int,
    body: FindSameBody,
    db: Session = Depends(get_db),
):
    return find_same_in_inspection_service(db, inspection_id, body.detection_id)


@router.post("/inspections/{inspection_id}/confirm")
def confirm_inspection(inspection_id: int, body: ConfirmInspectionBody, db: Session = Depends(get_db)):
    return confirm_inspection_service(db, inspection_id, body.confirmed_counts, body.confirmed_note, body.list_id)


@router.get("/inspections/{inspection_id}/order-suggestions")
def get_order_suggestions(inspection_id: int, db: Session = Depends(get_db)):
    """可歸入的工單，還缺這張照片零件的排前面。"""
    return order_suggestions_service(db, inspection_id)


@router.post("/inspections/{inspection_id}/assign-order")
def assign_order(inspection_id: int, body: AssignOrderBody, db: Session = Depends(get_db)):
    """把沒有指定工單的檢驗歸到既有工單。"""
    return assign_inspection_order_service(db, inspection_id, body.list_id)
