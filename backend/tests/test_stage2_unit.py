"""階段 2 影像基礎模組（分層規則與純函式單元測試）。"""

from __future__ import annotations

import ast
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from app.errors import AppError
from app.vision.classify import (
    SINGLE_SAMPLE_DEFAULT_THRESHOLD,
    compare_with_expected,
    compute_class_prototype,
    decide_class,
    decide_class_1nn,
)
from app.vision.embed import l2_normalize_rows, pad_to_square


def test_vision_layer_does_not_import_db_or_api() -> None:
    vision_dir = Path(__file__).resolve().parents[1] / "app" / "vision"
    for py_file in vision_dir.glob("*.py"):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert not alias.name.startswith(("app.db", "app.api", "app.services")), py_file.name
            elif isinstance(node, ast.ImportFrom) and node.module:
                assert not node.module.startswith(("app.db", "app.api", "app.services")), py_file.name


def test_pad_to_square_preserves_content_with_black_background() -> None:
    rect = Image.new("RGB", (40, 20), (200, 100, 50))
    sq = pad_to_square(rect)
    assert sq.size == (40, 40)
    assert sq.getpixel((20, 0)) == (0, 0, 0)
    assert sq.getpixel((20, 20)) == (200, 100, 50)
    assert sq.getpixel((20, 39)) == (0, 0, 0)


def test_compute_class_prototype_loo_fifth_percentile() -> None:
    # 單一樣本使用預設門檻
    single = np.array([[3.0, 4.0, 0.0]], dtype=np.float32)
    proto1, thr1 = compute_class_prototype(single)
    assert np.isclose(np.linalg.norm(proto1), 1.0, atol=1e-5)
    assert thr1 == SINGLE_SAMPLE_DEFAULT_THRESHOLD

    # 4 筆固定向量，手動驗算留一法第 5 百分位數
    vecs = l2_normalize_rows(
        np.array(
            [
                [1.0, 0.0, 0.0],
                [0.98, 0.2, 0.0],
                [0.96, -0.28, 0.0],
                [0.85, 0.52, 0.0],
            ],
            dtype=np.float32,
        )
    )
    proto, thr = compute_class_prototype(vecs)
    assert np.isclose(np.linalg.norm(proto), 1.0, atol=1e-5)

    expected_sims = []
    for i in range(4):
        rest = np.delete(vecs, i, axis=0)
        expected_sims.append(float((rest @ vecs[i]).max()))
    expected_thr = min(0.90, float(np.percentile(expected_sims, 5)))
    assert np.isclose(thr, expected_thr, atol=1e-5)


def test_decide_class_three_decisions_and_empty_error() -> None:
    with pytest.raises(AppError) as exc_info:
        decide_class(np.array([1.0, 0.0], dtype=np.float32), [])
    assert exc_info.value.code == "no_classes_yet"

    prototypes = [
        (1, np.array([1.0, 0.0, 0.0], dtype=np.float32), 0.90),
        (2, np.array([0.0, 1.0, 0.0], dtype=np.float32), 0.85),
    ]
    # s >= 0.90 -> known
    d_known, cid_k, sim_k = decide_class(np.array([0.95, 0.312, 0.0], dtype=np.float32), prototypes, grace=0.05)
    assert d_known == "known" and cid_k == 1 and sim_k >= 0.90

    # 0.85 <= s < 0.90 -> uncertain
    d_unc, cid_u, sim_u = decide_class(np.array([0.87, 0.0, 0.493], dtype=np.float32), prototypes, grace=0.05)
    assert d_unc == "uncertain" and cid_u == 1 and 0.85 <= sim_u < 0.90

    # s < 0.85 -> unseen (class_id 為 None)
    d_uns, cid_n, sim_n = decide_class(np.array([0.0, 0.0, 1.0], dtype=np.float32), prototypes, grace=0.05)
    assert d_uns == "unseen" and cid_n is None and sim_n < 0.85


def test_compare_with_expected_rules() -> None:
    expected = {1: 2, 3: 1}
    assert compare_with_expected([], None) == "undetermined"

    dets_match = [
        {"decision": "known", "class_id": 1},
        {"decision": "known", "class_id": 1},
        {"decision": "known", "class_id": 3},
    ]
    assert compare_with_expected(dets_match, expected) == "match"

    dets_mismatch_count = [
        {"decision": "known", "class_id": 1},
        {"decision": "known", "class_id": 3},
    ]
    assert compare_with_expected(dets_mismatch_count, expected) == "mismatch"

    dets_unseen = dets_match + [{"decision": "unseen", "class_id": None}]
    assert compare_with_expected(dets_unseen, expected) == "mismatch"

    dets_uncertain = dets_match + [{"decision": "uncertain", "class_id": 1}]
    assert compare_with_expected(dets_uncertain, expected) == "undetermined"


def test_1nn_uses_nearest_sample_and_margin_only_demotes_known() -> None:
    samples = {1: np.array([[1., 0., 0.], [0., 1., 0.]]),
               2: np.array([[0.999, 0., 0.04]])}
    thresholds = {1: 0.9, 2: 0.9}
    query = np.array([1., 0., 0.])
    assert decide_class_1nn(query, samples, thresholds)[:2] == ("known", 1)
    assert decide_class_1nn(query, samples, thresholds, margin_threshold=0.05)[:2] == ("uncertain", 1)
    assert decide_class_1nn(query, {1: samples[1]}, thresholds, margin_threshold=0.05)[0] == "known"
    assert decide_class_1nn(np.array([0., 0., 1.]), samples, thresholds, margin_threshold=0.05)[:2] == ("unseen", None)
    near = np.array([0.87, 0., np.sqrt(1 - 0.87**2)])
    assert decide_class_1nn(near, {1: samples[1]}, thresholds)[:2] == ("uncertain", 1)
    with pytest.raises(AppError):
        decide_class_1nn(query, {}, {})
    prototypes = [(1, query, 0.9), (2, samples[2][0], 0.9)]
    assert decide_class(query, prototypes)[0] == "known"
    assert decide_class(query, prototypes, margin_threshold=0.05)[0] == "uncertain"


def test_1nn_loo_ignores_self_and_preserves_mean() -> None:
    vecs = np.array([[1., 0.], [1., 0.], [0., 1.]])
    proto, threshold = compute_class_prototype(vecs)
    assert np.allclose(proto, np.array([2., 1.]) / np.sqrt(5))
    assert threshold == pytest.approx(0.1)
    assert compute_class_prototype(np.array([[1., 0.], [1., 0.]]))[1] == 0.9
