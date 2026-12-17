"""由對話中已確認的檢驗彙整工單草稿：只算已確認、同一張照片取最後一次確認、未確認只計數。"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.db.models import Conversation, Inspection, Message, PartClass, UploadedImage
from app.db.session import get_session_factory
from app.errors import AppError
from app.main import app
from app.services.conversation_order import draft_order_from_conversation_service


def _photo(db, conv_id: int) -> tuple[int, int]:
    img = UploadedImage(file_path=f"uploads/pytest-{uuid.uuid4().hex}.png", width=10, height=10)
    db.add(img)
    db.flush()
    msg = Message(conversation_id=conv_id, role="assistant", content="pytest", image_id=img.image_id)
    db.add(msg)
    db.flush()
    return int(img.image_id), int(msg.message_id)


def _inspection(db, image_id: int, message_id: int, counts: dict[str, int] | None, minutes: int) -> None:
    db.add(Inspection(
        image_id=image_id, message_id=message_id, result="match",
        created_at=datetime.now(timezone.utc) + timedelta(minutes=minutes),
        confirmed_at=datetime.now(timezone.utc) if counts is not None else None,
        confirmed_counts=counts,
    ))
    db.flush()


def test_draft_sums_latest_confirmation_per_photo() -> None:
    with get_session_factory()() as db:
        try:
            a, b = db.execute(select(PartClass.class_id).order_by(PartClass.class_id).limit(2)).scalars().all()
            conv = Conversation()
            db.add(conv)
            db.flush()
            cid = int(conv.conversation_id)
            img1, msg1 = _photo(db, cid)
            _inspection(db, img1, msg1, {str(a): 5}, 0)          # superseded by the later confirmation
            _inspection(db, img1, msg1, {str(a): 1, str(b): 2}, 1)
            img2, msg2 = _photo(db, cid)
            _inspection(db, img2, msg2, {str(a): 1, str(b): 0}, 2)
            img3, msg3 = _photo(db, cid)
            _inspection(db, img3, msg3, None, 3)                  # never confirmed

            draft = draft_order_from_conversation_service(db, cid)
            assert draft["items"] == [{"class_id": a, "quantity": 2}, {"class_id": b, "quantity": 2}]
            assert draft["confirmed_photo_count"] == 2 and draft["unconfirmed_photo_count"] == 1
            assert draft["dataset_id"] is not None and draft["mixed_datasets"] is False
        finally:
            db.rollback()


def test_draft_empty_and_missing_conversation() -> None:
    with get_session_factory()() as db:
        try:
            conv = Conversation()
            db.add(conv)
            db.flush()
            empty = draft_order_from_conversation_service(db, int(conv.conversation_id))
            assert empty["items"] == [] and empty["confirmed_photo_count"] == 0
            with pytest.raises(AppError) as exc:
                draft_order_from_conversation_service(db, 999_999_999)
            assert exc.value.status_code == 404
        finally:
            db.rollback()


def test_order_draft_api_404() -> None:
    with TestClient(app) as client:
        res = client.get("/api/conversations/999999999/order-draft")
        assert res.status_code == 404 and res.json()["code"] == "conversation_not_found"
