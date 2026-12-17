"""視覺特徵資料庫讀寫、pgvector 近鄰檢索與候選分群輔助模組。"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import (
    VECTOR_TABLES_BY_MODEL,
    Candidate,
    CandidateImage,
    ModelEntry,
    PartClass,
    SampleImage,
)
from app.errors import ERR_NO_CLASSES_YET, AppError
from app.services.dataset_scope import resolve_dataset_id, scope_to_dataset
from app.vision.cluster import (
    DEFAULT_CLUSTER_THRESHOLD,
    find_nearest_known,
    match_unseen_candidate,
)
from app.vision.embed import l2_normalize_rows


def get_active_image_model_name(db: Session) -> str:
    """讀取目前啟用中的影像特徵模型名稱（預設 dinov2_vits14）。"""
    active = (
        db.execute(
            select(ModelEntry.name).where(
                ModelEntry.kind == "image_feature",
                ModelEntry.is_active.is_(True),
            )
        )
        .scalars()
        .first()
    )
    return str(active or "dinov2_vits14")


def get_vector_models(model_name: str):
    if model_name not in VECTOR_TABLES_BY_MODEL:
        raise ValueError(f"不支援的影像特徵模型向量表: {model_name}")
    return VECTOR_TABLES_BY_MODEL[model_name]


def load_active_prototypes(
    db: Session,
    model_name: str,
    dataset_id: int | None = None,
) -> list[tuple[int, np.ndarray, float]]:
    """載入指定資料集（預設使用中資料集）所有使用中類別的代表特徵與門檻。"""
    _sample_tbl, proto_tbl, _det_tbl = get_vector_models(model_name)
    stmt = (
        select(proto_tbl.class_id, proto_tbl.embedding, proto_tbl.threshold)
        .join(PartClass, PartClass.class_id == proto_tbl.class_id)
        .where(PartClass.status == "active")
        .order_by(proto_tbl.class_id)
    )
    rows = db.execute(scope_to_dataset(stmt, resolve_dataset_id(db, dataset_id))).all()
    if not rows:
        raise AppError(
            ERR_NO_CLASSES_YET.code,
            ERR_NO_CLASSES_YET.message,
            ERR_NO_CLASSES_YET.hint,
            ERR_NO_CLASSES_YET.status_code,
        )
    return [
        (int(cid), np.asarray(vec, dtype=np.float32), float(thr))
        for cid, vec, thr in rows
    ]


def load_active_class_samples(
    db: Session, model_name: str, dataset_id: int | None = None
) -> tuple[dict[int, np.ndarray], dict[int, float]]:
    """一次查詢載入資料集（預設使用中）active 類別樣本；無樣本時由呼叫端使用代表向量。"""
    sample_tbl, proto_tbl, _ = get_vector_models(model_name)
    stmt = (
        select(SampleImage.class_id, sample_tbl.embedding, proto_tbl.threshold)
        .join(sample_tbl, sample_tbl.sample_id == SampleImage.sample_id)
        .join(PartClass, PartClass.class_id == SampleImage.class_id)
        .join(proto_tbl, proto_tbl.class_id == SampleImage.class_id)
        .where(PartClass.status == "active")
        .order_by(SampleImage.class_id, SampleImage.sample_id)
    )
    rows = db.execute(scope_to_dataset(stmt, resolve_dataset_id(db, dataset_id))).all()
    grouped: dict[int, list] = {}
    thresholds: dict[int, float] = {}
    for cid, vec, threshold in rows:
        grouped.setdefault(int(cid), []).append(vec)
        thresholds[int(cid)] = float(threshold)
    return {cid: np.asarray(vecs, dtype=np.float32) for cid, vecs in grouped.items()}, thresholds


def query_similar_samples(
    db: Session,
    embedding: np.ndarray,
    model_name: str,
    top_k: int = 5,
    exclude_sample_id: int | None = None,
    dataset_id: int | None = None,
) -> list[dict[str, Any]]:
    """以 pgvector 餘弦距離查詢最相近的樣本照片（只限資料集內使用中類別，預設使用中資料集）。"""
    sample_tbl, _proto_tbl, _det_tbl = get_vector_models(model_name)
    vec = l2_normalize_rows(embedding).tolist()
    dist_expr = sample_tbl.embedding.cosine_distance(vec)

    stmt = (
        select(
            SampleImage.sample_id,
            SampleImage.class_id,
            SampleImage.file_path,
            dist_expr.label("cosine_dist"),
        )
        .join(sample_tbl, sample_tbl.sample_id == SampleImage.sample_id)
        .join(PartClass, PartClass.class_id == SampleImage.class_id)
        .where(PartClass.status == "active")
    )
    if exclude_sample_id is not None:
        stmt = stmt.where(SampleImage.sample_id != exclude_sample_id)
    stmt = scope_to_dataset(stmt, resolve_dataset_id(db, dataset_id))

    rows = db.execute(stmt.order_by(dist_expr.asc()).limit(top_k)).all()
    return [
        {
            "sample_id": int(sid),
            "class_id": int(cid),
            "file_path": str(fpath),
            "similarity": round(max(0.0, min(1.0, 1.0 - float(dist))), 6),
        }
        for sid, cid, fpath, dist in rows
    ]


def load_pending_candidate_vectors(
    db: Session,
    model_name: str,
    dataset_id: int | None = None,
) -> dict[int, list[np.ndarray]]:
    """讀取待核准候選的偵測特徵向量；只取最相近類別屬於該資料集（預設使用中）的候選。"""
    _sample_tbl, _proto_tbl, det_tbl = get_vector_models(model_name)
    stmt = (
        select(Candidate.candidate_id, det_tbl.embedding)
        .outerjoin(CandidateImage, CandidateImage.candidate_id == Candidate.candidate_id)
        .outerjoin(det_tbl, det_tbl.detection_id == CandidateImage.detection_id)
        .where(Candidate.status == "pending")
        .order_by(Candidate.candidate_id)
    )
    ds_id = resolve_dataset_id(db, dataset_id)
    if ds_id is not None:
        same_ds = select(PartClass.class_id).where(PartClass.dataset_id == ds_id)
        stmt = stmt.where(Candidate.nearest_class_id.is_(None) | Candidate.nearest_class_id.in_(same_ds))
    rows = db.execute(stmt).all()

    grouped: dict[int, list[np.ndarray]] = {}
    for cand_id, emb in rows:
        bucket = grouped.setdefault(int(cand_id), [])
        if emb is not None:
            bucket.append(l2_normalize_rows(np.asarray(emb, dtype=np.float32)))
    return grouped


def assign_unseen_to_candidate(
    db: Session,
    detection_id: int,
    embedding: np.ndarray,
    prototypes: Sequence[tuple[int, np.ndarray, float]],
    pending_vectors: dict[int, list[np.ndarray]],
    pending_logs: list[tuple[str, object, str]],
    cluster_threshold: float = DEFAULT_CLUSTER_THRESHOLD,
) -> tuple[int, bool]:
    """將未見零件偵測歸入現有待核准候選或建立新候選（由呼叫端負責 commit）。"""
    existing = db.execute(
        select(CandidateImage.candidate_id).where(CandidateImage.detection_id == detection_id)
    ).scalars().first()
    if existing is not None:
        return int(existing), False
    emb = l2_normalize_rows(embedding)
    centroids: list[tuple[int, np.ndarray]] = [
        (cid, l2_normalize_rows(np.mean(vecs, axis=0)))
        for cid, vecs in pending_vectors.items()
        if vecs
    ]
    matched_cid, _match_sim = match_unseen_candidate(
        emb, centroids, threshold=cluster_threshold
    )

    if matched_cid is not None:
        vecs = pending_vectors[matched_cid]
        vecs.append(emb)
        updated_mean = l2_normalize_rows(np.mean(vecs, axis=0))
        near_cid, near_sim = find_nearest_known(updated_mean, prototypes)

        cand = db.get(Candidate, matched_cid)
        if cand is not None:
            cand.nearest_class_id = near_cid
            cand.nearest_similarity = near_sim
            pending_logs.append(("candidate", matched_cid, "update"))

        db.add(CandidateImage(candidate_id=matched_cid, detection_id=detection_id))
        db.flush()
        pending_logs.append(("candidate_image", f"{matched_cid}:{detection_id}", "insert"))
        return matched_cid, False

    near_cid, near_sim = find_nearest_known(emb, prototypes)
    cand = Candidate(
        status="pending",
        nearest_class_id=near_cid,
        nearest_similarity=near_sim,
    )
    db.add(cand)
    db.flush()
    pending_vectors[int(cand.candidate_id)] = [emb]
    pending_logs.append(("candidate", int(cand.candidate_id), "insert"))

    db.add(CandidateImage(candidate_id=int(cand.candidate_id), detection_id=detection_id))
    db.flush()
    pending_logs.append(("candidate_image", f"{cand.candidate_id}:{detection_id}", "insert"))
    return int(cand.candidate_id), True
