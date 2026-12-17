"""新類別核准畫面 API 路由（SPEC 第 7.4 節）。"""

from __future__ import annotations

from fastapi import APIRouter, Body, Depends, Query
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.services.candidate import (
    approve_candidate_service,
    merge_candidate_service,
    reject_candidate_service,
)
from app.services.candidate_queries import get_candidate_detail_service, list_candidates_service

router = APIRouter(prefix="/api", tags=["candidates"])


class MergeCandidateRequest(BaseModel):
    class_id: int | None = None


@router.get("/candidates")
def list_candidates(
    status: str = Query("all"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
):
    return list_candidates_service(db, status=status, page=page, page_size=page_size)


@router.get("/candidates/{candidate_id}")
def get_candidate_detail(candidate_id: int, db: Session = Depends(get_db)):
    return get_candidate_detail_service(db, candidate_id=candidate_id)


@router.post("/candidates/{candidate_id}/approve")
def approve_candidate(candidate_id: int, db: Session = Depends(get_db)):
    return approve_candidate_service(db, candidate_id=candidate_id)


@router.post("/candidates/{candidate_id}/merge")
def merge_candidate(
    candidate_id: int,
    payload: MergeCandidateRequest | None = Body(default=None),
    db: Session = Depends(get_db),
):
    target_cid = payload.class_id if payload is not None else None
    return merge_candidate_service(db, candidate_id=candidate_id, target_class_id=target_cid)


@router.post("/candidates/{candidate_id}/reject")
def reject_candidate(candidate_id: int, db: Session = Depends(get_db)):
    return reject_candidate_service(db, candidate_id=candidate_id)
