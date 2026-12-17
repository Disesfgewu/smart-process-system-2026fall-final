"""資料集管理路由：清單、切換使用中、zip／伺服器資料夾匯入與刪除。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, File, Form, UploadFile
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.services.dataset_import import start_folder_import_service, start_zip_import_service
from app.services.datasets import activate_dataset_service, delete_dataset_service, list_datasets_service

router = APIRouter(prefix="/api", tags=["datasets"])


class ImportFolderBody(BaseModel):
    name: str | None = None
    description: str | None = None
    folder: str | None = None


@router.get("/datasets")
def list_datasets(db: Session = Depends(get_db)):
    return list_datasets_service(db)


@router.post("/datasets/import-zip", status_code=202)
def import_dataset_zip(
    name: str = Form(...),
    description: str | None = Form(None),
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
):
    return start_zip_import_service(db, name, description, file.file)


@router.post("/datasets/import-folder", status_code=202)
def import_dataset_folder(body: ImportFolderBody, db: Session = Depends(get_db)):
    return start_folder_import_service(db, body.name, body.description, body.folder)


@router.post("/datasets/{dataset_id}/activate")
def activate_dataset(dataset_id: int, db: Session = Depends(get_db)):
    return activate_dataset_service(db, dataset_id)


@router.delete("/datasets/{dataset_id}")
def delete_dataset(dataset_id: int, db: Session = Depends(get_db)):
    return delete_dataset_service(db, dataset_id)
