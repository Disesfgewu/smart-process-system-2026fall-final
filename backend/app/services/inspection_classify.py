"""檢驗分類、工單比對與相似樣本查詢輔助服務。"""

from __future__ import annotations

import time
from collections import Counter
from collections.abc import Sequence
from typing import Any

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.applog import log_db_write, log_event
from app.db.models import Detection, ExpectedItem, Inspection, SampleImage
from app.errors import ERR_IMAGE_RECOMPUTE_IN_PROGRESS, ERR_RECORD_NOT_FOUND, AppError
from app.services.dataset_scope import dataset_id_for_class, dataset_id_for_inspection, dataset_id_for_list
from app.services.vision_db import (
    assign_unseen_to_candidate,
    get_active_image_model_name,
    get_vector_models,
    load_active_prototypes,
    load_active_class_samples,
    load_pending_candidate_vectors,
    query_similar_samples,
)
from app.vision.classify import DEFAULT_GRACE_MARGIN, compare_with_expected, decide_class, decide_class_1nn
from app.vision.cluster import DEFAULT_CLUSTER_THRESHOLD


def commit_and_log(db: Session, pending_logs: Sequence[tuple[str, object, str]]) -> None:
    """提交資料庫交易後，依序寫入稽核日誌。"""
    db.commit()
    for table, pk, action in pending_logs:
        log_db_write(table, pk, action)


def classify_parts_service(
    db: Session,
    inspection_id: int,
    expected_list_id: int | None = None,
    grace: float = DEFAULT_GRACE_MARGIN,
    cluster_threshold: float = DEFAULT_CLUSTER_THRESHOLD,
) -> dict[str, Any]:
    """對指定檢驗的偵測執行分類、未見零件歸群與工單比對，並更新資料庫。"""
    from app.services.model_activation import is_image_recompute_in_progress

    if is_image_recompute_in_progress():
        raise AppError(
            ERR_IMAGE_RECOMPUTE_IN_PROGRESS.code,
            ERR_IMAGE_RECOMPUTE_IN_PROGRESS.message,
            ERR_IMAGE_RECOMPUTE_IN_PROGRESS.hint,
            ERR_IMAGE_RECOMPUTE_IN_PROGRESS.status_code,
        )
    t0 = time.perf_counter()
    insp = db.get(Inspection, inspection_id)
    if insp is None:
        raise AppError(ERR_RECORD_NOT_FOUND.code, ERR_RECORD_NOT_FOUND.message, ERR_RECORD_NOT_FOUND.hint, 404)

    model_name = get_active_image_model_name(db)
    _s, _p, det_emb_tbl = get_vector_models(model_name)
    eff_list_id = expected_list_id if expected_list_id is not None else insp.list_id
    # 有工單用工單所屬資料集，否則用使用中資料集（見 dataset_scope 說明）
    dataset_id = dataset_id_for_list(db, eff_list_id)
    prototypes = load_active_prototypes(db, model_name, dataset_id)
    class_samples, thresholds = load_active_class_samples(db, model_name, dataset_id)
    # 缺少樣本向量的類別仍參與比較，避免部分移轉時整類消失。
    if class_samples:
        for cid, proto, threshold in prototypes:
            if cid not in class_samples:
                class_samples[cid] = np.asarray([proto])
                thresholds[cid] = threshold
    pending_vectors = load_pending_candidate_vectors(db, model_name, dataset_id)

    det_rows = (
        db.execute(select(Detection).where(Detection.inspection_id == inspection_id).order_by(Detection.detection_id))
        .scalars()
        .all()
    )
    if not det_rows:
        raise AppError(ERR_RECORD_NOT_FOUND.code, ERR_RECORD_NOT_FOUND.message, ERR_RECORD_NOT_FOUND.hint, 404)

    pending_logs: list[tuple[str, object, str]] = []
    created_cands: list[int] = []
    det_dicts: list[dict[str, Any]] = []
    for det in det_rows:
        emb_row = db.get(det_emb_tbl, det.detection_id)
        if emb_row is None:
            raise AppError(ERR_RECORD_NOT_FOUND.code, ERR_RECORD_NOT_FOUND.message, ERR_RECORD_NOT_FOUND.hint, 404)
        vec = np.asarray(emb_row.embedding, dtype=np.float32)
        decision, class_id, similarity = (
            decide_class_1nn(vec, class_samples, thresholds, grace=grace) if class_samples
            else decide_class(vec, prototypes, grace=grace)
        )
        det.decision = decision
        det.class_id = class_id
        det.similarity = round(similarity, 6)
        pending_logs.append(("detection", int(det.detection_id), "update"))

        similar = query_similar_samples(db, vec, model_name, top_k=5, dataset_id=dataset_id)
        candidate_id: int | None = None
        if decision == "unseen":
            candidate_id, is_new = assign_unseen_to_candidate(
                db,
                int(det.detection_id),
                vec,
                prototypes,
                pending_vectors,
                pending_logs,
                cluster_threshold=cluster_threshold,
            )
            if is_new and candidate_id is not None:
                created_cands.append(int(candidate_id))

        det_dicts.append(
            {
                "detection_id": int(det.detection_id),
                "decision": decision,
                "class_id": class_id,
                "similarity": det.similarity,
                "bbox": [det.bbox_x, det.bbox_y, det.bbox_w, det.bbox_h],
                "mask_path": det.mask_path,
                "candidate_id": candidate_id,
                "similar_samples": similar,
            }
        )

    expected_counts: dict[int, int] | None = None
    if eff_list_id is not None:
        insp.list_id = eff_list_id
        items = db.execute(select(ExpectedItem).where(ExpectedItem.list_id == eff_list_id)).scalars().all()
        expected_counts = {int(it.class_id): int(it.quantity) for it in items}

    insp.result = compare_with_expected(det_dicts, expected_counts)
    pending_logs.append(("inspection", int(insp.inspection_id), "update"))
    commit_and_log(db, pending_logs)
    from app.services.tool_audit import tool_context_var

    ctx = tool_context_var.get()
    if ctx is not None and created_cands:
        ctx.created_candidate_ids.extend(created_cands)

    counts = Counter(int(d["class_id"]) for d in det_dicts if d["decision"] == "known" and d["class_id"] is not None)
    elapsed_ms = (time.perf_counter() - t0) * 1000
    payload = {
        "inspection_id": int(insp.inspection_id),
        "list_id": eff_list_id,
        "dataset_id": dataset_id,
        "result": insp.result,
        "class_counts": {str(k): v for k, v in sorted(counts.items())},
        "expected_counts": {str(k): v for k, v in sorted(expected_counts.items())} if expected_counts is not None else None,
        "detections": det_dicts,
    }
    log_event(
        "service.inspection.classify",
        {"inspection_id": inspection_id, "list_id": eff_list_id, "dataset_id": dataset_id},
        {"result": insp.result, "count": len(det_dicts)},
        elapsed_ms,
    )
    return payload


def find_similar_service(
    db: Session,
    *,
    detection_id: int | None = None,
    sample_id: int | None = None,
    top_k: int = 5,
) -> list[dict[str, Any]]:
    """依偵測編號或樣本編號查詢最相近的 K 張樣本照片（SPEC 5.4、6.1）。"""
    model_name = get_active_image_model_name(db)
    sample_tbl, _p, det_emb_tbl = get_vector_models(model_name)

    if detection_id is not None:
        row = db.get(det_emb_tbl, detection_id)
        det = db.get(Detection, detection_id)
        if row is None or det is None:
            raise AppError(ERR_RECORD_NOT_FOUND.code, ERR_RECORD_NOT_FOUND.message, ERR_RECORD_NOT_FOUND.hint, 404)
        ds_id = dataset_id_for_inspection(db, int(det.inspection_id))
        return query_similar_samples(
            db, np.asarray(row.embedding, dtype=np.float32), model_name, top_k=top_k, dataset_id=ds_id
        )

    if sample_id is not None:
        row = db.get(sample_tbl, sample_id)
        sample = db.get(SampleImage, sample_id)
        if row is None or sample is None:
            raise AppError(ERR_RECORD_NOT_FOUND.code, ERR_RECORD_NOT_FOUND.message, ERR_RECORD_NOT_FOUND.hint, 404)
        return query_similar_samples(
            db,
            np.asarray(row.embedding, dtype=np.float32),
            model_name,
            top_k=top_k,
            exclude_sample_id=sample_id,
            dataset_id=dataset_id_for_class(db, int(sample.class_id)),
        )

    raise AppError(ERR_RECORD_NOT_FOUND.code, ERR_RECORD_NOT_FOUND.message, ERR_RECORD_NOT_FOUND.hint, 404)
