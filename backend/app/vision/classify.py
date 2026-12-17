"""類別代表特徵、門檻計算、三種判定與工單比對（SPEC 5.4、5.7）。"""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from typing import Any

import numpy as np

from app.errors import ERR_NO_CLASSES_YET, AppError
from app.vision.embed import l2_normalize_rows

SINGLE_SAMPLE_DEFAULT_THRESHOLD = 0.75
DEFAULT_GRACE_MARGIN = 0.05
MAX_LOO_THRESHOLD = 0.90


def compute_class_prototype(embeddings: np.ndarray) -> tuple[np.ndarray, float]:
    """依 SPEC 5.4 計算類別平均正規化向量與留一法第 5 百分位數門檻（不訓練）。"""
    vecs = l2_normalize_rows(embeddings)
    if vecs.ndim != 2 or vecs.shape[0] < 1:
        raise ValueError("計算代表特徵至少需要 1 張樣本")

    proto = l2_normalize_rows(vecs.mean(axis=0))
    n = vecs.shape[0]
    if n == 1:
        return proto, SINGLE_SAMPLE_DEFAULT_THRESHOLD

    pairwise = vecs @ vecs.T
    np.fill_diagonal(pairwise, -np.inf)
    loo_sims = pairwise.max(axis=1)

    threshold = float(np.percentile(loo_sims, 5))
    return proto, min(MAX_LOO_THRESHOLD, max(0.0, threshold))


def _decide_scores(scores, thresholds, grace, margin_threshold):
    if not scores:
        raise AppError(ERR_NO_CLASSES_YET.code, ERR_NO_CLASSES_YET.message,
                       ERR_NO_CLASSES_YET.hint, ERR_NO_CLASSES_YET.status_code)
    ranked = sorted(scores, key=lambda item: item[1], reverse=True)
    cid, best_sim = ranked[0]
    second_sim = ranked[1][1] if len(ranked) > 1 else -1.0
    threshold = float(thresholds[cid])
    if best_sim >= threshold:
        decision = "uncertain" if margin_threshold > 0 and best_sim - second_sim < margin_threshold else "known"
        return decision, int(cid), float(best_sim)
    if best_sim >= threshold - grace:
        return "uncertain", int(cid), float(best_sim)
    return "unseen", None, float(best_sim)


def decide_class_1nn(
    query_vec: np.ndarray,
    class_samples: dict[int, np.ndarray],
    class_thresholds: dict[int, float],
    grace: float = DEFAULT_GRACE_MARGIN,
    margin_threshold: float = 0.0,
) -> tuple[str, int | None, float]:
    """以各類最相近樣本判定；差距條件只將已知降為不確定。"""
    query = l2_normalize_rows(query_vec)
    scores = [(cid, float(np.clip((l2_normalize_rows(vecs) @ query).max(), -1, 1)))
              for cid, vecs in class_samples.items() if len(vecs)]
    return _decide_scores(scores, class_thresholds, grace, margin_threshold)


def decide_class(
    embedding: np.ndarray,
    prototypes: Sequence[tuple[int, np.ndarray, float]],
    grace: float = DEFAULT_GRACE_MARGIN,
    margin_threshold: float = 0.0,
) -> tuple[str, int | None, float]:
    """保留代表向量分類供既有呼叫端相容。"""
    emb = l2_normalize_rows(embedding)
    scores = [(cid, float(np.clip(np.dot(emb, l2_normalize_rows(proto)), 0, 1)))
              for cid, proto, _ in prototypes]
    return _decide_scores(scores, {cid: thr for cid, _, thr in prototypes}, grace, margin_threshold)


def confirm_by_reference(
    embeddings: np.ndarray,
    ref_embedding: np.ndarray,
    threshold: float,
) -> list[tuple[int, float]]:
    """第二階段特徵確認（SPEC 5.4）：回傳與參考特徵餘弦相似度達門檻的 (索引, 相似度)。"""
    if len(embeddings) == 0:
        return []
    ref = l2_normalize_rows(ref_embedding)
    vecs = l2_normalize_rows(embeddings)
    sims = vecs @ ref
    kept: list[tuple[int, float]] = []
    for idx, val in enumerate(sims):
        clamped = max(0.0, min(1.0, float(val)))
        if clamped >= threshold:
            kept.append((idx, clamped))
    return kept


def compare_with_expected(
    detections: Sequence[dict[str, Any]],
    expected_counts: dict[int, int] | None,
) -> str:
    """依 SPEC 5.7 比對偵測結果與工單數量，回傳 match / mismatch / undetermined。"""
    if expected_counts is None:
        return "undetermined"

    if any(det.get("decision") == "uncertain" for det in detections):
        return "undetermined"

    if any(det.get("decision") == "unseen" for det in detections):
        return "mismatch"

    found_counts: Counter[int] = Counter()
    for det in detections:
        if det.get("decision") == "known" and det.get("class_id") is not None:
            found_counts[int(det["class_id"])] += 1

    all_classes = set(expected_counts.keys()) | set(found_counts.keys())
    for cid in all_classes:
        if expected_counts.get(cid, 0) != found_counts.get(cid, 0):
            return "mismatch"

    return "match"
