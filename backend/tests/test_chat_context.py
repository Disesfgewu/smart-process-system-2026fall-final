"""多輪對話上下文查詢服務測試（所有暫時資料僅 flush，結束時 rollback）。"""

from __future__ import annotations

from uuid import uuid4

from app.db.models import Candidate, CandidateImage, Conversation, Detection, Inspection, Message, UploadedImage
from app.db.session import get_session_factory
from app.services.chat_context import collect_turn_context


def _add(db, row):
    db.add(row)
    db.flush()
    return row


def _image(db) -> int:
    path = f"uploads/test_ctx_{uuid4().hex[:8]}.png"
    return int(_add(db, UploadedImage(file_path=path, width=720, height=540)).image_id)


def _message(db, conversation_id: int, content: str, *, role: str = "user", image_id: int | None = None) -> int:
    row = Message(conversation_id=conversation_id, role=role, content=content, image_id=image_id)
    return int(_add(db, row).message_id)


def _inspection(db, image_id: int, message_id: int) -> int:
    row = Inspection(image_id=image_id, message_id=message_id, result="undetermined")
    return int(_add(db, row).inspection_id)


def _candidate(db, inspection_id: int, *, status: str, detections: int = 1) -> int:
    cand = _add(db, Candidate(status=status))
    for _ in range(detections):
        det = _add(db, Detection(
            inspection_id=inspection_id, decision="unseen", similarity=0.5,
            bbox_x=0, bbox_y=0, bbox_w=10, bbox_h=10, find_mode="all",
        ))
        _add(db, CandidateImage(candidate_id=cand.candidate_id, detection_id=det.detection_id))
    return int(cand.candidate_id)


def test_first_message_has_empty_context() -> None:
    with get_session_factory()() as db:
        try:
            cid = int(_add(db, Conversation()).conversation_id)
            mid = _message(db, cid, "第一句")
            assert collect_turn_context(db, cid, mid, None) == (None, [], None, [])
        finally:
            db.rollback()


def test_recent_turns_are_limited_ordered_and_carry_image() -> None:
    with get_session_factory()() as db:
        try:
            cid = int(_add(db, Conversation()).conversation_id)
            older, newer, attached = _image(db), _image(db), _image(db)
            _message(db, cid, "m0", image_id=older)
            _message(db, cid, "m1", image_id=newer)
            for i in range(2, 7):
                _message(db, cid, f"m{i}", role="assistant")
            mid = _message(db, cid, "目前這則")

            image_id, turns, _, _ = collect_turn_context(db, cid, mid, None)
            assert [content for _, content, _ in turns] == [f"m{i}" for i in range(1, 7)]
            assert turns[0] == ("user", "m1", newer)
            assert image_id == newer
            assert collect_turn_context(db, cid, mid, attached)[0] == attached
        finally:
            db.rollback()


def test_latest_inspection_and_its_pending_candidates() -> None:
    with get_session_factory()() as db:
        try:
            cid = int(_add(db, Conversation()).conversation_id)
            image_id = _image(db)
            first = _message(db, cid, "第一次檢查", image_id=image_id)
            second = _message(db, cid, "再檢查一次")
            old_inspection = _inspection(db, image_id, first)
            _candidate(db, old_inspection, status="pending")
            new_inspection = _inspection(db, image_id, second)
            pending_a = _candidate(db, new_inspection, status="pending", detections=2)
            _candidate(db, new_inspection, status="rejected")
            pending_b = _candidate(db, new_inspection, status="pending")
            mid = _message(db, cid, "目前這則")

            _, _, latest, pending = collect_turn_context(db, cid, mid, None)
            assert latest == new_inspection
            assert pending == [pending_a, pending_b]
        finally:
            db.rollback()
