"""零件類別畫面與資料目錄檔案讀取路由（SPEC 7.3）。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.services.catalog import (
    get_class_detail_service,
    get_classes_summary_service,
    list_classes_service,
    resolve_safe_data_file,
)
from app.services.sample_ops import delete_sample_service

router = APIRouter(prefix="/api", tags=["classes"])


@router.get("/classes/summary")
def get_classes_summary(dataset_id: int | None = Query(None), db: Session = Depends(get_db)):
    return get_classes_summary_service(db, dataset_id=dataset_id)


@router.get("/classes")
def list_classes(
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=500),
    dataset_id: int | None = Query(None),
    db: Session = Depends(get_db),
):
    return list_classes_service(db, page=page, page_size=page_size, dataset_id=dataset_id)


@router.get("/classes/{class_id}")
def get_class_detail(class_id: int, db: Session = Depends(get_db)):
    return get_class_detail_service(db, class_id=class_id)


@router.delete("/samples/{sample_id}")
def delete_sample(sample_id: int, db: Session = Depends(get_db)):
    return delete_sample_service(db, sample_id=sample_id)


@router.get("/files/{file_path:path}")
def get_data_file(file_path: str):
    target = resolve_safe_data_file(file_path)
    return FileResponse(target)
