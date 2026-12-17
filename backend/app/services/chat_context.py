"""問助理多輪對話上下文查詢服務（SPEC 第 6.5 節）。"""

from __future__ import annotations

import time

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.applog import log_event
from app.db.models import Candidate, CandidateImage, Detection, Inspection, Message


def collect_turn_context(
    db: Session, conversation_id: int, current_message_id: int, attached_image_id: int | None
) -> tuple[int | None, list[tuple[str, str, int | None]], int | None, list[int]]:
    """彙整同對話最近訊息、可用照片編號、最近檢驗編號與待審候選編號。"""
    t0 = time.perf_counter()
    prior_msgs = list(
        db.execute(
            select(Message)
            .where(Message.conversation_id == conversation_id, Message.message_id < current_message_id)
            .order_by(Message.message_id.desc())
            .limit(6)
        )
        .scalars()
        .all()
    )
    prior_msgs.reverse()
    recent_turns = [(str(m.role), str(m.content), int(m.image_id) if m.image_id is not None else None) for m in prior_msgs]
    eff_image_id = attached_image_id
    if eff_image_id is None:
        for m in reversed(prior_msgs):
            if m.image_id is not None:
                eff_image_id = int(m.image_id)
                break

    prior_ids = [int(m.message_id) for m in prior_msgs]
    latest_insp_id: int | None = None
    pending_cands: list[int] = []
    if prior_ids:
        latest_insp_id = db.execute(
            select(Inspection.inspection_id)
            .where(Inspection.message_id.in_(prior_ids))
            .order_by(Inspection.inspection_id.desc())
            .limit(1)
        ).scalar_one_or_none()
        if latest_insp_id is not None:
            cids = (
                db.execute(
                    select(Candidate.candidate_id)
                    .join(CandidateImage, CandidateImage.candidate_id == Candidate.candidate_id)
                    .join(Detection, Detection.detection_id == CandidateImage.detection_id)
                    .where(Detection.inspection_id == int(latest_insp_id), Candidate.status == "pending")
                    .order_by(Candidate.candidate_id.asc())
                )
                .scalars()
                .all()
            )
            pending_cands = list(dict.fromkeys(int(c) for c in cids))
    log_event(
        "service.chat.collect_turn_context",
        {"conversation_id": int(conversation_id), "message_id": int(current_message_id)},
        {
            "recent_turns": len(recent_turns),
            "image_id": eff_image_id,
            "inspection_id": latest_insp_id,
            "pending_candidates": len(pending_cands),
        },
        (time.perf_counter() - t0) * 1000,
    )
    return eff_image_id, recent_turns, latest_insp_id, pending_cands
