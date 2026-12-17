"""工單管理路由：清單、單筆、新增、修改品項、刪除與 CSV 批次匯入。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.services.conversation_order import draft_order_from_conversation_service
from app.services.expected_list_admin import (
    create_work_order_service,
    delete_work_order_service,
    get_work_order_service,
    list_work_orders_service,
    update_work_order_service,
)
from app.services.expected_list_csv import MAX_CSV_BYTES, import_work_orders_csv_service

router = APIRouter(prefix="/api", tags=["expected-lists"])


class CreateOrderBody(BaseModel):
    code: Any = None
    dataset_id: Any = None
    items: Any = None


class UpdateOrderBody(BaseModel):
    items: Any = None


@router.get("/expected-lists")
def list_orders(dataset_id: int | None = Query(None), db: Session = Depends(get_db)):
    return list_work_orders_service(db, dataset_id=dataset_id)


@router.post("/expected-lists/import-csv")
def import_orders_csv(
    dataset_id: int = Form(...),
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
):
    # 多讀 1 位元組讓服務層判斷是否超過上限
    return import_work_orders_csv_service(db, dataset_id, file.file.read(MAX_CSV_BYTES + 1))


@router.get("/conversations/{conversation_id}/order-draft")
def conversation_order_draft(conversation_id: int, db: Session = Depends(get_db)):
    """由此對話已人工確認的照片彙整工單草稿（不寫入，送出時走 POST /expected-lists）。"""
    return draft_order_from_conversation_service(db, conversation_id)


@router.get("/expected-lists/{code}")
def get_order(code: str, db: Session = Depends(get_db)):
    return get_work_order_service(db, code)


@router.post("/expected-lists", status_code=201)
def create_order(body: CreateOrderBody, db: Session = Depends(get_db)):
    return create_work_order_service(db, body.code, body.dataset_id, body.items)


@router.put("/expected-lists/{code}")
def update_order(code: str, body: UpdateOrderBody, db: Session = Depends(get_db)):
    return update_work_order_service(db, code, body.items)


@router.delete("/expected-lists/{code}")
def delete_order(code: str, db: Session = Depends(get_db)):
    return delete_work_order_service(db, code)
