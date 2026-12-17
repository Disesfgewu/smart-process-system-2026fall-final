"""新類別候選驗證與核准建立類別服務（SPEC 第 5.4、5.6、6.3 節）。"""

from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import Any

import numpy as np
from sqlalchemy import event, select, text
from sqlalchemy.orm import Session

from app.applog import log_event
from app.db.models import Approval, Candidate, CandidateImage, Detection, PartClass, ToolCall
from app.errors import (
    ERR_APPROVAL_DENIED,
    ERR_CANDIDATE_ALREADY_DECIDED,
    ERR_CLASS_NOT_FOUND,
    ERR_NO_MERGE_TARGET,
    ERR_RECORD_NOT_FOUND,
    ERR_TOO_SIMILAR_TO_EXISTING,
    AppError,
)
from app.services.approval import notify_external_decision
from app.services.catalog import CONFUSION_PAIR_THRESHOLD
from app.services.dataset_scope import dataset_id_for_candidate
from app.services.inspection_classify import commit_and_log
from app.services.sample_ops import recompute_class_prototype, save_detection_crop_as_sample
from app.services.vision_db import get_active_image_model_name, get_vector_models, load_active_prototypes
from app.vision.cluster import find_nearest_known
from app.vision.embed import l2_normalize_rows


def _load_pending_candidate(db: Session, candidate_id: int) -> Candidate:
    # 鎖定候選列：核准頁與對話核准同時決議時，後到者會看到已決議而非重複建立類別
    cand = db.get(Candidate, candidate_id, with_for_update=True, populate_existing=True)
    if cand is None:
        raise AppError(ERR_RECORD_NOT_FOUND.code, ERR_RECORD_NOT_FOUND.message, ERR_RECORD_NOT_FOUND.hint, 404)
    if cand.status != "pending":
        raise AppError(
            ERR_CANDIDATE_ALREADY_DECIDED.code,
            ERR_CANDIDATE_ALREADY_DECIDED.message,
            ERR_CANDIDATE_ALREADY_DECIDED.hint,
            ERR_CANDIDATE_ALREADY_DECIDED.status_code,
        )
    return cand


def _load_candidate_detections(db: Session, candidate_id: int) -> list[Detection]:
    dets = list(
        db.execute(
            select(Detection)
            .join(CandidateImage, CandidateImage.detection_id == Detection.detection_id)
            .where(CandidateImage.candidate_id == candidate_id)
            .order_by(Detection.detection_id.asc())
        )
        .scalars()
        .all()
    )
    if not dets:
        raise AppError(ERR_RECORD_NOT_FOUND.code, ERR_RECORD_NOT_FOUND.message, ERR_RECORD_NOT_FOUND.hint, 404)
    return dets


def _sync_pending_approvals_for_candidate(
    db: Session,
    candidate_id: int,
    *,
    approved: bool,
    pending_logs: list[tuple[str, object, str]],
) -> None:
    """若該候選尚有對話流程留下的待核准紀錄，於核准頁決議後一併同步關閉。"""
    now = datetime.now(timezone.utc)
    rows = db.execute(
        select(Approval).where(
            Approval.candidate_id == candidate_id,
            Approval.status == "pending",
        )
    ).scalars().all()
    for ap in rows:
        ap.status = "approved" if approved else "rejected"
        ap.decided_at = now
        pending_logs.append(("approval", int(ap.approval_id), "update"))
        tc = db.get(ToolCall, int(ap.call_id))
        if tc is not None and tc.status == "held":
            tc.status = "ok" if approved else "denied"
            if not approved:
                tc.error_reason = ERR_APPROVAL_DENIED.message
                tc.fix_hint = ERR_APPROVAL_DENIED.hint
            pending_logs.append(("tool_call", int(tc.call_id), "update"))
    ids = [int(ap.approval_id) for ap in rows]
    if ids:  # 提交後才喚醒對話中的等待者，等待者重讀時即可看到已決議狀態
        event.listen(db, "after_commit", lambda _s: notify_external_decision(ids, approved=approved), once=True)


def get_next_class_id_preview(db: Session) -> int:
    """預測下一個建立的新類別編號（不預先推進 PostgreSQL 序列）。"""
    seq_name = db.execute(text("SELECT pg_get_serial_sequence('part_class', 'class_id')")).scalar_one_or_none()
    if seq_name:
        row = db.execute(text(f"SELECT last_value, is_called FROM {seq_name}")).first()
        if row is not None:
            last_val, is_called = int(row[0]), bool(row[1])
            return last_val + 1 if is_called else last_val
    max_id = db.execute(text("SELECT COALESCE(MAX(class_id), 0) FROM part_class")).scalar_one()
    return int(max_id) + 1


def validate_propose_class_service(db: Session, candidate_id: int) -> dict[str, Any]:
    """送審前檢查候選狀態、照片數與是否與既有類別過於相似。"""
    cand = db.get(Candidate, candidate_id)
    if cand is None:
        raise AppError(ERR_RECORD_NOT_FOUND.code, ERR_RECORD_NOT_FOUND.message, ERR_RECORD_NOT_FOUND.hint, 404)
    if cand.status != "pending":
        raise AppError(
            ERR_CANDIDATE_ALREADY_DECIDED.code,
            ERR_CANDIDATE_ALREADY_DECIDED.message,
            ERR_CANDIDATE_ALREADY_DECIDED.hint,
            ERR_CANDIDATE_ALREADY_DECIDED.status_code,
        )

    det_ids = list(
        db.execute(
            select(CandidateImage.detection_id)
            .where(CandidateImage.candidate_id == candidate_id)
            .order_by(CandidateImage.detection_id.asc())
        )
        .scalars()
        .all()
    )
    if not det_ids:
        raise AppError(ERR_RECORD_NOT_FOUND.code, ERR_RECORD_NOT_FOUND.message, ERR_RECORD_NOT_FOUND.hint, 404)

    near_cid = cand.nearest_class_id
    near_sim = cand.nearest_similarity
    if near_sim is None:
        model_name = get_active_image_model_name(db)
        _s, _p, det_tbl = get_vector_models(model_name)
        emb_rows = db.execute(select(det_tbl.embedding).where(det_tbl.detection_id.in_(det_ids))).scalars().all()
        if emb_rows:
            mean_vec = l2_normalize_rows(np.mean([list(e) for e in emb_rows], axis=0))
            try:
                prototypes = load_active_prototypes(db, model_name, dataset_id_for_candidate(db, cand))
                near_cid, near_sim = find_nearest_known(mean_vec, prototypes)
            except AppError:
                near_cid, near_sim = None, None

    if near_cid is not None and near_sim is not None and float(near_sim) >= CONFUSION_PAIR_THRESHOLD:
        raise AppError(
            ERR_TOO_SIMILAR_TO_EXISTING.code,
            ERR_TOO_SIMILAR_TO_EXISTING.message.format(class_id=int(near_cid)),
            ERR_TOO_SIMILAR_TO_EXISTING.hint.format(class_id=int(near_cid)),
            ERR_TOO_SIMILAR_TO_EXISTING.status_code,
        )

    return {
        "candidate_id": int(candidate_id),
        "image_count": len(det_ids),
        "nearest_class_id": int(near_cid) if near_cid is not None else None,
        "nearest_similarity": float(near_sim) if near_sim is not None else None,
    }


def approve_candidate_service(db: Session, candidate_id: int) -> dict[str, Any]:
    """核准建立新類別：新增類別、裁切儲存樣本、重算代表特徵並更新候選狀態。"""
    t0 = time.perf_counter()
    cand = _load_pending_candidate(db, candidate_id)
    dets = _load_candidate_detections(db, candidate_id)

    model_name = get_active_image_model_name(db)
    pending_logs: list[tuple[str, object, str]] = []

    new_cls = PartClass(status="active", dataset_object_id=None, dataset_id=dataset_id_for_candidate(db, cand))
    db.add(new_cls)
    db.flush()
    new_class_id = int(new_cls.class_id)
    pending_logs.append(("part_class", new_class_id, "insert"))

    sample_ids = [
        save_detection_crop_as_sample(db, det, new_class_id, model_name, pending_logs)
        for det in dets
    ]
    threshold, sample_count = recompute_class_prototype(db, new_class_id, model_name, pending_logs)

    cand.status = "approved"
    cand.result_class_id = new_class_id
    cand.decided_at = datetime.now(timezone.utc)
    pending_logs.append(("candidate", int(cand.candidate_id), "update"))
    _sync_pending_approvals_for_candidate(db, candidate_id, approved=True, pending_logs=pending_logs)

    commit_and_log(db, pending_logs)
    payload = {
        "class_id": new_class_id,
        "candidate_id": int(cand.candidate_id),
        "status": "approved",
        "sample_ids": sample_ids,
        "sample_count": sample_count,
        "threshold": round(threshold, 6),
    }
    log_event(
        "service.candidate.approve",
        {"candidate_id": candidate_id},
        {"class_id": new_class_id, "sample_count": sample_count},
        (time.perf_counter() - t0) * 1000,
    )
    return payload


def merge_candidate_service(
    db: Session,
    candidate_id: int,
    target_class_id: int | None = None,
) -> dict[str, Any]:
    """併入既有類別：將候選裁切照片加入指定或最相近類別、重算代表特徵與門檻。"""
    t0 = time.perf_counter()
    cand = _load_pending_candidate(db, candidate_id)
    dets = _load_candidate_detections(db, candidate_id)

    model_name = get_active_image_model_name(db)
    resolved_cid = target_class_id if target_class_id is not None else cand.nearest_class_id
    if resolved_cid is None:
        _s, _p, det_tbl = get_vector_models(model_name)
        det_ids = [int(d.detection_id) for d in dets]
        emb_rows = db.execute(select(det_tbl.embedding).where(det_tbl.detection_id.in_(det_ids))).scalars().all()
        if emb_rows:
            mean_vec = l2_normalize_rows(np.mean([list(e) for e in emb_rows], axis=0))
            try:
                resolved_cid, _ = find_nearest_known(mean_vec, load_active_prototypes(db, model_name, dataset_id_for_candidate(db, cand)))
            except AppError:
                resolved_cid = None

    if resolved_cid is None:
        raise AppError(
            ERR_NO_MERGE_TARGET.code,
            ERR_NO_MERGE_TARGET.message,
            ERR_NO_MERGE_TARGET.hint,
            ERR_NO_MERGE_TARGET.status_code,
        )

    target_cls = db.get(PartClass, int(resolved_cid))
    if target_cls is None or target_cls.status != "active":
        raise AppError(ERR_CLASS_NOT_FOUND.code, ERR_CLASS_NOT_FOUND.message, ERR_CLASS_NOT_FOUND.hint, 404)

    pending_logs: list[tuple[str, object, str]] = []
    sample_ids = [
        save_detection_crop_as_sample(db, det, int(resolved_cid), model_name, pending_logs)
        for det in dets
    ]
    threshold, sample_count = recompute_class_prototype(db, int(resolved_cid), model_name, pending_logs)

    cand.status = "merged"
    cand.result_class_id = int(resolved_cid)
    cand.decided_at = datetime.now(timezone.utc)
    pending_logs.append(("candidate", int(cand.candidate_id), "update"))
    _sync_pending_approvals_for_candidate(db, candidate_id, approved=False, pending_logs=pending_logs)

    commit_and_log(db, pending_logs)
    payload = {
        "candidate_id": int(cand.candidate_id),
        "status": "merged",
        "class_id": int(resolved_cid),
        "sample_ids": sample_ids,
        "sample_count": sample_count,
        "threshold": round(threshold, 6),
    }
    log_event(
        "service.candidate.merge",
        {"candidate_id": candidate_id, "target_class_id": int(resolved_cid)},
        {"class_id": int(resolved_cid), "sample_count": sample_count, "added_samples": len(sample_ids)},
        (time.perf_counter() - t0) * 1000,
    )
    return payload


def reject_candidate_service(db: Session, candidate_id: int) -> dict[str, Any]:
    """退回新類別候選（不建立類別、不寫入樣本）。"""
    t0 = time.perf_counter()
    cand = _load_pending_candidate(db, candidate_id)

    pending_logs: list[tuple[str, object, str]] = []
    cand.status = "rejected"
    cand.decided_at = datetime.now(timezone.utc)
    pending_logs.append(("candidate", int(cand.candidate_id), "update"))
    _sync_pending_approvals_for_candidate(db, candidate_id, approved=False, pending_logs=pending_logs)

    commit_and_log(db, pending_logs)
    payload = {
        "candidate_id": int(cand.candidate_id),
        "status": "rejected",
    }
    log_event(
        "service.candidate.reject",
        {"candidate_id": candidate_id},
        {"status": "rejected"},
        (time.perf_counter() - t0) * 1000,
    )
    return payload
