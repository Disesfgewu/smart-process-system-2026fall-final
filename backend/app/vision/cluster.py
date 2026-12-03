"""未見零件分群與最相近已知類別查詢模組（SPEC 5.5，純推論）。"""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np

from app.vision.embed import l2_normalize_rows

DEFAULT_CLUSTER_THRESHOLD = 0.8


def match_unseen_candidate(
    embedding: np.ndarray,
    candidate_centroids: Sequence[tuple[int, np.ndarray]],
    threshold: float = DEFAULT_CLUSTER_THRESHOLD,
) -> tuple[int | None, float]:
    """將沒看過的零件特徵與現有待核准候選平均特徵比較；達門檻回傳該候選編號。"""
    if not candidate_centroids:
        return None, 0.0

    emb = l2_normalize_rows(embedding)
    best_id: int | None = None
    best_sim = -1.0
    for cand_id, centroid in candidate_centroids:
        sim = float(np.dot(emb, l2_normalize_rows(centroid)))
        if sim > best_sim:
            best_sim = sim
            best_id = int(cand_id)

    clamped = max(0.0, min(1.0, best_sim))
    if best_id is not None and clamped >= threshold:
        return best_id, clamped
    return None, clamped


def find_nearest_known(
    embedding: np.ndarray,
    prototypes: Sequence[tuple[int, np.ndarray, float]],
) -> tuple[int | None, float]:
    """找出與指定特徵最相近的已知類別編號及相似度，供核准畫面顯示。"""
    if not prototypes:
        return None, 0.0

    emb = l2_normalize_rows(embedding)
    best_cid: int | None = None
    best_sim = -1.0
    for cid, proto, _thr in prototypes:
        sim = float(np.dot(emb, l2_normalize_rows(proto)))
        if sim > best_sim:
            best_sim = sim
            best_cid = int(cid)
    return best_cid, max(0.0, min(1.0, best_sim))
