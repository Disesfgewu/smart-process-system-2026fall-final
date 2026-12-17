"""新類別候選清單、篩選統計與詳情查詢服務（SPEC 第 5.5、7.4、8.6 節）。"""

from __future__ import annotations

import math
import time
from collections import defaultdict
from typing import Any

import numpy as np
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.applog import log_event
from app.db.models import (
    Candidate,
    CandidateImage,
    Detection,
    ExpectedList,
    Inspection,
    SampleImage,
    UploadedImage,
)
from app.errors import ERR_INVALID_CANDIDATE_STATUS, ERR_RECORD_NOT_FOUND, AppError
from app.services.candidate import get_next_class_id_preview
from app.services.dataset_scope import dataset_id_for_candidate
from app.services.vision_db import get_active_image_model_name, get_vector_models, load_active_prototypes
from app.vision.embed import l2_normalize_rows

VALID_CANDIDATE_FILTERS = {"all", "pending", "approved", "closed", "merged", "rejected"}


def _similarity_level(sim: float) -> str:
    if sim >= 0.85:
        return "very_similar"
    if sim >= 0.65:
        return "somewhat_similar"
    return "not_similar"


def _load_rep_images(db: Session, class_ids: list[int]) -> dict[int, str]:
    if not class_ids:
        return {}
    rows = db.execute(
        select(SampleImage.class_id, SampleImage.file_path)
        .where(SampleImage.class_id.in_(class_ids))
        .order_by(SampleImage.class_id.asc(), SampleImage.sample_id.asc())
    ).all()
    reps: dict[int, str] = {}
    for cid, path in rows:
        icid = int(cid)
        if icid not in reps:
            reps[icid] = f"/api/files/{path}"
    return reps


def _compute_nearest_classes(
    db: Session,
    det_ids: list[int],
    cand: Candidate,
    limit: int = 3,
) -> list[dict[str, Any]]:
    ranked: list[tuple[int, float]] = []
    if det_ids:
        model_name = get_active_image_model_name(db)
        _s, _p, det_tbl = get_vector_models(model_name)
        emb_rows = db.execute(select(det_tbl.embedding).where(det_tbl.detection_id.in_(det_ids))).scalars().all()
        if emb_rows:
            mean_vec = l2_normalize_rows(np.mean([list(e) for e in emb_rows], axis=0))
            try:
                prototypes = load_active_prototypes(db, model_name, dataset_id_for_candidate(db, cand))
                scored = [
                    (
                        int(cid),
                        max(0.0, min(1.0, float(np.dot(mean_vec, l2_normalize_rows(vec))))),
                    )
                    for cid, vec, _thr in prototypes
                ]
                scored.sort(key=lambda item: (-item[1], item[0]))
                ranked = scored[:limit]
            except AppError:
                ranked = []

    if not ranked and cand.nearest_class_id is not None:
        sim = float(cand.nearest_similarity or 0.0)
        ranked = [(int(cand.nearest_class_id), max(0.0, min(1.0, sim)))]

    reps = _load_rep_images(db, [cid for cid, _ in ranked])
    return [
        {
            "class_id": cid,
            "similarity": round(sim, 4),
            "representative_image_url": reps.get(cid),
            "level": _similarity_level(sim),
        }
        for cid, sim in ranked
    ]


def _load_candidate_rows_meta(db: Session, candidate_ids: list[int]) -> tuple[dict[int, int], dict[int, dict[str, Any]]]:
    if not candidate_ids:
        return {}, {}
    rows = db.execute(
        select(
            CandidateImage.candidate_id,
            Detection.detection_id,
            Detection.bbox_x,
            Detection.bbox_y,
            Detection.bbox_w,
            Detection.bbox_h,
            UploadedImage.file_path,
            UploadedImage.width,
            UploadedImage.height,
            ExpectedList.code,
        )
        .join(Detection, Detection.detection_id == CandidateImage.detection_id)
        .join(Inspection, Inspection.inspection_id == Detection.inspection_id)
        .join(UploadedImage, UploadedImage.image_id == Inspection.image_id)
        .outerjoin(ExpectedList, ExpectedList.list_id == Inspection.list_id)
        .where(CandidateImage.candidate_id.in_(candidate_ids))
        .order_by(CandidateImage.candidate_id.asc(), Detection.detection_id.asc())
    ).all()

    counts: dict[int, int] = defaultdict(int)
    first_meta: dict[int, dict[str, Any]] = {}
    for cid, _did, bx, by, bw, bh, path, img_w, img_h, order_code in rows:
        icid = int(cid)
        counts[icid] += 1
        if icid not in first_meta:
            first_meta[icid] = {
                "preview_image_url": f"/api/files/{path}",
                "preview_bbox": [int(bx), int(by), int(bw), int(bh)],
                "image_width": int(img_w),
                "image_height": int(img_h),
                "source_expected_code": order_code,
            }
        elif first_meta[icid]["source_expected_code"] is None and order_code is not None:
            first_meta[icid]["source_expected_code"] = order_code
    return dict(counts), first_meta


def list_candidates_service(
    db: Session,
    status: str = "all",
    page: int = 1,
    page_size: int = 20,
) -> dict[str, Any]:
    """依狀態分頁查詢新類別候選與各分頁計數。"""
    t0 = time.perf_counter()
    if status not in VALID_CANDIDATE_FILTERS:
        raise AppError(
            ERR_INVALID_CANDIDATE_STATUS.code,
            ERR_INVALID_CANDIDATE_STATUS.message,
            ERR_INVALID_CANDIDATE_STATUS.hint,
            ERR_INVALID_CANDIDATE_STATUS.status_code,
        )

    raw_counts = db.execute(select(Candidate.status, func.count()).group_by(Candidate.status)).all()
    by_status = {str(st): int(cnt) for st, cnt in raw_counts}
    counts = {
        "pending": by_status.get("pending", 0),
        "approved": by_status.get("approved", 0),
        "merged": by_status.get("merged", 0),
        "rejected": by_status.get("rejected", 0),
        "closed": by_status.get("merged", 0) + by_status.get("rejected", 0),
        "all": sum(by_status.values()),
    }

    conds = []
    if status == "closed":
        conds.append(Candidate.status.in_(["merged", "rejected"]))
    elif status != "all":
        conds.append(Candidate.status == status)

    total = int(db.execute(select(func.count()).select_from(Candidate).where(*conds)).scalar_one())
    total_pages = max(1, math.ceil(total / page_size)) if total > 0 else 1
    cands = (
        db.execute(
            select(Candidate)
            .where(*conds)
            .order_by(Candidate.created_at.desc(), Candidate.candidate_id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        .scalars()
        .all()
    )
    img_counts, meta_map = _load_candidate_rows_meta(db, [int(c.candidate_id) for c in cands])

    items = []
    for c in cands:
        cid = int(c.candidate_id)
        meta = meta_map.get(cid, {})
        items.append(
            {
                "candidate_id": cid,
                "status": str(c.status),
                "image_count": img_counts.get(cid, 0),
                "created_at": c.created_at.isoformat(),
                "decided_at": c.decided_at.isoformat() if c.decided_at else None,
                "nearest_class_id": int(c.nearest_class_id) if c.nearest_class_id is not None else None,
                "nearest_similarity": round(float(c.nearest_similarity), 4) if c.nearest_similarity is not None else None,
                "result_class_id": int(c.result_class_id) if c.result_class_id is not None else None,
                "source_expected_code": meta.get("source_expected_code"),
                "preview_image_url": meta.get("preview_image_url"),
                "preview_bbox": meta.get("preview_bbox"),
                "image_width": meta.get("image_width"),
                "image_height": meta.get("image_height"),
            }
        )

    payload = {
        "items": items,
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": total_pages,
        "counts": counts,
    }
    log_event(
        "service.candidate.list",
        {"status": status, "page": page, "page_size": page_size},
        {"total": total, "returned": len(items), "pending": counts["pending"]},
        (time.perf_counter() - t0) * 1000,
    )
    return payload


def get_candidate_detail_service(db: Session, candidate_id: int) -> dict[str, Any]:
    """取得單筆新類別候選的所有照片位置與最相近已知類別。"""
    t0 = time.perf_counter()
    cand = db.get(Candidate, candidate_id)
    if cand is None:
        raise AppError(ERR_RECORD_NOT_FOUND.code, ERR_RECORD_NOT_FOUND.message, ERR_RECORD_NOT_FOUND.hint, 404)

    rows = db.execute(
        select(
            Detection.detection_id,
            Detection.inspection_id,
            Detection.bbox_x,
            Detection.bbox_y,
            Detection.bbox_w,
            Detection.bbox_h,
            UploadedImage.file_path,
            UploadedImage.width,
            UploadedImage.height,
            Inspection.created_at,
            ExpectedList.code,
        )
        .join(CandidateImage, CandidateImage.detection_id == Detection.detection_id)
        .join(Inspection, Inspection.inspection_id == Detection.inspection_id)
        .join(UploadedImage, UploadedImage.image_id == Inspection.image_id)
        .outerjoin(ExpectedList, ExpectedList.list_id == Inspection.list_id)
        .where(CandidateImage.candidate_id == candidate_id)
        .order_by(Detection.detection_id.asc())
    ).all()

    images: list[dict[str, Any]] = []
    det_ids: list[int] = []
    source_code: str | None = None
    for did, iid, bx, by, bw, bh, path, img_w, img_h, created_at, order_code in rows:
        det_ids.append(int(did))
        if source_code is None and order_code is not None:
            source_code = str(order_code)
        images.append(
            {
                "detection_id": int(did),
                "inspection_id": int(iid),
                "image_url": f"/api/files/{path}",
                "bbox": [int(bx), int(by), int(bw), int(bh)],
                "image_width": int(img_w),
                "image_height": int(img_h),
                "created_at": created_at.isoformat(),
            }
        )

    nearest_classes = _compute_nearest_classes(db, det_ids, cand, limit=3)
    payload = {
        "candidate_id": int(cand.candidate_id),
        "status": str(cand.status),
        "image_count": len(images),
        "created_at": cand.created_at.isoformat(),
        "decided_at": cand.decided_at.isoformat() if cand.decided_at else None,
        "nearest_class_id": int(cand.nearest_class_id) if cand.nearest_class_id is not None else None,
        "nearest_similarity": round(float(cand.nearest_similarity), 4) if cand.nearest_similarity is not None else None,
        "result_class_id": int(cand.result_class_id) if cand.result_class_id is not None else None,
        "next_class_id": get_next_class_id_preview(db),
        "source_expected_code": source_code,
        "images": images,
        "nearest_classes": nearest_classes,
    }
    log_event(
        "service.candidate.detail",
        {"candidate_id": candidate_id},
        {"status": cand.status, "image_count": len(images), "nearest_count": len(nearest_classes)},
        (time.perf_counter() - t0) * 1000,
    )
    return payload
