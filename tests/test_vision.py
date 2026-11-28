"""Offline unit tests for evoskill.vision using real TL-Caxton fixture images."""

from __future__ import annotations

import math
import os
import sys
from collections import Counter
from pathlib import Path

import numpy as np
import pyarrow.parquet as pq
import pytest
from PIL import Image

from evoskill.config import Settings
from evoskill.domain import BBox
from evoskill.errors import BackendError, NotFoundError, ValidationError
from evoskill.vision import (
    BACKENDS,
    PatchCoreBackend,
    TemplateMatchBackend,
    crop,
    draw_overlay,
    get_backend,
    resolve_backend,
)

FIXTURE_PARQUET = Path(__file__).resolve().parent / "fixtures" / "tl_caxton_sample.parquet"


def _extract_fixture_images(out_dir: Path, count: int = 6) -> list[Path]:
    table = pq.read_table(FIXTURE_PARQUET)
    images = table["image"].to_pylist()
    paths: list[Path] = []
    for idx, entry in enumerate(images[:count]):
        dest = out_dir / f"sample_{idx:02d}.jpg"
        dest.write_bytes(entry["bytes"])
        paths.append(dest)
    return paths


def _bbox_iou(a: BBox, b: BBox) -> float:
    inter_x1 = max(a.x1, b.x1)
    inter_y1 = max(a.y1, b.y1)
    inter_x2 = min(a.x2, b.x2)
    inter_y2 = min(a.y2, b.y2)
    inter_w = max(0, inter_x2 - inter_x1)
    inter_h = max(0, inter_y2 - inter_y1)
    inter = inter_w * inter_h
    area_a = (a.x2 - a.x1) * (a.y2 - a.y1)
    area_b = (b.x2 - b.x1) * (b.y2 - b.y1)
    union = area_a + area_b - inter
    return inter / union if union > 0 else 0.0


def test_backend_registry_singleton_and_unknown_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert "template" in BACKENDS
    assert "patchcore" in BACKENDS

    get_backend.cache_clear()
    try:
        b1 = get_backend("template")
        b2 = get_backend("template")
        assert isinstance(b1, TemplateMatchBackend)
        assert b1 is b2

        with pytest.raises(ValidationError):
            get_backend("unknown")

        # Verify resolve_backend uses process override or falls back to default.
        fake_calls = 0

        class _StubBackend:
            def locate(
                self,
                query: Path,
                exemplar: Path,
                threshold: float,
                references: tuple[Path, ...] = (),
            ) -> tuple[BBox | None, float]:
                del query, exemplar, threshold, references
                return None, 0.0

        def _make_stub() -> _StubBackend:
            nonlocal fake_calls
            fake_calls += 1
            return _StubBackend()

        monkeypatch.setitem(BACKENDS, "stub-unit", _make_stub)
        cfg = Settings(
            vision_backend="template",
            vision_backend_by_process={"assembly": "stub-unit"},
        )
        asm_b1 = resolve_backend(cfg, "assembly")
        asm_b2 = resolve_backend(cfg, "assembly")
        assert isinstance(asm_b1, _StubBackend)
        assert asm_b1 is asm_b2
        assert fake_calls == 1
        assert resolve_backend(cfg, "am") is b1
        assert resolve_backend(cfg, None) is b1
    finally:
        get_backend.cache_clear()


def test_locate_exact_crop_and_non_matching_image(tmp_path: Path) -> None:
    images = _extract_fixture_images(tmp_path, count=4)
    query_img = images[0]
    other_img = images[-1]

    crop_box = BBox(x1=90, y1=140, x2=210, y2=260)
    exemplar_path = tmp_path / "exemplar.png"
    crop(query_img, crop_box, exemplar_path)

    backend = get_backend("template")
    hit_bbox, hit_score = backend.locate(query_img, exemplar_path, threshold=0.8)

    assert hit_bbox is not None
    assert hit_score >= 0.95
    assert _bbox_iou(hit_bbox, crop_box) >= 0.8

    _other_bbox, other_score = backend.locate(other_img, exemplar_path, threshold=0.0)
    assert other_score < hit_score


def test_template_match_ignores_references_identically(tmp_path: Path) -> None:
    images = _extract_fixture_images(tmp_path, count=4)
    query_img = images[0]
    exemplar_path = tmp_path / "exemplar.png"
    crop(query_img, BBox(x1=90, y1=140, x2=210, y2=260), exemplar_path)

    backend = TemplateMatchBackend()
    res_without_refs = backend.locate(query_img, exemplar_path, threshold=0.6)
    res_with_refs = backend.locate(
        query_img,
        exemplar_path,
        threshold=0.6,
        references=images[1:],
    )
    assert res_with_refs == res_without_refs

    miss_without = backend.locate(images[1], exemplar_path, threshold=0.99)
    miss_with = backend.locate(images[1], exemplar_path, threshold=0.99, references=images[2:])
    assert miss_with == miss_without


def test_locate_threshold_above_score_returns_none_with_score(tmp_path: Path) -> None:
    images = _extract_fixture_images(tmp_path, count=2)
    exemplar_path = tmp_path / "exemplar.png"
    crop(images[0], BBox(x1=100, y1=150, x2=220, y2=270), exemplar_path)

    backend = get_backend("template")
    _, raw_score = backend.locate(images[1], exemplar_path, threshold=0.0)
    high_threshold = min(1.0, raw_score + 0.05) if raw_score < 0.99 else 1.01

    bbox, score = backend.locate(images[1], exemplar_path, threshold=high_threshold)
    assert bbox is None
    assert math.isclose(score, raw_score, abs_tol=1e-6)


def test_locate_exemplar_larger_than_query_does_not_crash(tmp_path: Path) -> None:
    images = _extract_fixture_images(tmp_path, count=1)
    large_exemplar = images[0]  # 350x350
    tiny_query = tmp_path / "tiny_query.png"
    crop(large_exemplar, BBox(x1=100, y1=100, x2=160, y2=160), tiny_query)  # 60x60

    backend = get_backend("template")
    bbox, score = backend.locate(tiny_query, large_exemplar, threshold=0.5)
    assert bbox is None
    assert score == 0.0


def test_patchcore_in_distribution_and_outlier_bbox_iou(tmp_path: Path) -> None:
    images = _extract_fixture_images(tmp_path, count=6)
    refs = images[:4]
    normal_query = images[4]
    defect_query = images[5]
    dummy_exemplar = tmp_path / "unused_exemplar.png"

    # 350x350 images on a 5x5 grid => each cell is 70x70 pixels.
    grid = (5, 5)
    n_patches = grid[0] * grid[1]
    rng = np.random.default_rng(123)
    base_map = rng.normal(loc=0.0, scale=1.0, size=(n_patches, 8)).astype(np.float32)

    features: dict[Path, np.ndarray] = {}
    for idx, ref_path in enumerate(refs):
        noise = np.random.default_rng(1000 + idx).normal(0.0, 0.25, size=(n_patches, 8))
        features[ref_path.resolve()] = (base_map + noise).astype(np.float32)

    # (1) Normal query drawn from the same distribution as references.
    normal_noise = np.random.default_rng(2000).normal(0.0, 0.25, size=(n_patches, 8))
    features[normal_query.resolve()] = (base_map + normal_noise).astype(np.float32)

    # (2) Defect query with a clear outlier block at grid rows [1, 3), cols [2, 4).
    # Corresponding pixel bbox on 350x350: x1=140, y1=70, x2=280, y2=210.
    defect_feats = (base_map + normal_noise).astype(np.float32).copy()
    for r in (1, 2):
        for c in (2, 3):
            defect_feats[r * grid[1] + c] += 25.0
    features[defect_query.resolve()] = defect_feats
    expected_bbox = BBox(x1=140, y1=70, x2=280, y2=210)

    def fake_extractor(path: Path) -> tuple[np.ndarray, tuple[int, int]]:
        return features[path.resolve()], grid

    backend = PatchCoreBackend(extractor=fake_extractor)

    # Normal query -> below threshold, returns (None, score) with score in [0, 1].
    norm_bbox, norm_score = backend.locate(
        normal_query, dummy_exemplar, threshold=0.6, references=refs
    )
    assert norm_bbox is None
    assert 0.0 <= norm_score < 0.6

    # Outlier query -> above threshold, returns bbox matching the outlier region (IoU >= 0.5).
    def_bbox, def_score = backend.locate(
        defect_query, dummy_exemplar, threshold=0.6, references=refs
    )
    assert def_bbox is not None
    assert 0.6 <= def_score <= 1.0
    assert _bbox_iou(def_bbox, expected_bbox) >= 0.5


def test_patchcore_score_formula_hand_computed_mu_sigma_and_clipping(tmp_path: Path) -> None:
    images = _extract_fixture_images(tmp_path, count=8)
    refs = images[:4]
    q_3sigma = images[4]
    q_low = images[5]
    q_high = images[6]
    q_interior = images[7]
    dummy_exemplar = tmp_path / "unused.png"

    # 2x2 grid (4 patches => top 1% = 1 patch, i.e., max nearest-neighbor distance).
    # Reference feature vectors (constant per image):
    #   r0 = (0, 0) -> LOO 1-NN in {1, 4, 7} is 1.0
    #   r1 = (1, 0) -> LOO 1-NN in {0, 4, 7} is 1.0
    #   r2 = (4, 0) -> LOO 1-NN in {0, 1, 7} is 3.0
    #   r3 = (7, 0) -> LOO 1-NN in {0, 1, 4} is 3.0
    # Hand-computed population statistics of [1.0, 1.0, 3.0, 3.0]:
    #   mu = 2.0, sigma = 1.0
    # Score formula: clip(((raw - mu) / sigma) / 6, 0, 1)
    grid = (2, 2)

    def _const_grid(val: float) -> np.ndarray:
        arr = np.zeros((4, 2), dtype=np.float32)
        arr[:, 0] = val
        return arr

    q_3sigma_arr = _const_grid(0.0)
    q_3sigma_arr[0, 0] = 12.0  # nearest ref is 7.0 => raw = 5.0 => (5-2)/1/6 = 0.5

    q_low_arr = _const_grid(0.5)  # nearest ref is 0 or 1 => raw = 0.5 => (0.5-2)/1/6 = -0.25 -> 0.0

    q_high_arr = _const_grid(0.0)
    q_high_arr[3, 0] = 20.0  # nearest ref is 7.0 => raw = 13.0 => (13-2)/1/6 > 1 -> 1.0

    q_interior_arr = _const_grid(0.0)
    q_interior_arr[1, 0] = 11.5  # nearest ref is 7.0 => raw = 4.5 => (4.5-2)/1/6 = 2.5/6

    feat_map = {
        refs[0].resolve(): _const_grid(0.0),
        refs[1].resolve(): _const_grid(1.0),
        refs[2].resolve(): _const_grid(4.0),
        refs[3].resolve(): _const_grid(7.0),
        q_3sigma.resolve(): q_3sigma_arr,
        q_low.resolve(): q_low_arr,
        q_high.resolve(): q_high_arr,
        q_interior.resolve(): q_interior_arr,
    }

    backend = PatchCoreBackend(extractor=lambda p: (feat_map[p.resolve()], grid))

    bbox_3s, score_3s = backend.locate(q_3sigma, dummy_exemplar, threshold=0.5, references=refs)
    assert math.isclose(score_3s, 0.5, abs_tol=1e-6)
    assert bbox_3s is not None

    bbox_low, score_low = backend.locate(q_low, dummy_exemplar, threshold=0.5, references=refs)
    assert score_low == 0.0
    assert bbox_low is None

    bbox_high, score_high = backend.locate(q_high, dummy_exemplar, threshold=0.5, references=refs)
    assert score_high == 1.0
    assert bbox_high is not None

    bbox_int, score_int = backend.locate(
        q_interior, dummy_exemplar, threshold=0.5, references=refs
    )
    assert math.isclose(score_int, 2.5 / 6.0, abs_tol=1e-6)
    assert bbox_int is None

    for s in (score_3s, score_low, score_high, score_int):
        assert 0.0 <= s <= 1.0


def test_patchcore_top_one_percent_mean_multi_patch(tmp_path: Path) -> None:
    images = _extract_fixture_images(tmp_path, count=5)
    refs = images[:4]
    query = images[4]
    # 10x20 = 200 patches => top 1% = 2 patches.
    grid = (10, 20)

    def _const(val: float) -> np.ndarray:
        arr = np.zeros((200, 2), dtype=np.float32)
        arr[:, 0] = val
        return arr

    # Same LOO stats: [1, 1, 3, 3] => mu = 2.0, sigma = 1.0.
    q_arr = _const(0.0)
    q_arr[0, 0] = 13.0  # dist = 6.0
    q_arr[1, 0] = 11.0  # dist = 4.0
    # Mean of top 2 patches = (6.0 + 4.0) / 2 = 5.0 => score = (5 - 2) / 1 / 6 = 0.5.
    feat_map = {
        refs[0].resolve(): _const(0.0),
        refs[1].resolve(): _const(1.0),
        refs[2].resolve(): _const(4.0),
        refs[3].resolve(): _const(7.0),
        query.resolve(): q_arr,
    }
    backend = PatchCoreBackend(extractor=lambda p: (feat_map[p.resolve()], grid))
    _, score = backend.locate(query, tmp_path / "unused.png", threshold=0.6, references=refs)
    assert math.isclose(score, 0.5, abs_tol=1e-6)


def test_patchcore_requires_at_least_two_references(tmp_path: Path) -> None:
    images = _extract_fixture_images(tmp_path, count=2)
    backend = PatchCoreBackend(
        extractor=lambda _p: (np.zeros((4, 2), dtype=np.float32), (2, 2))
    )

    with pytest.raises(ValidationError):
        backend.locate(images[0], images[0], threshold=0.6, references=())

    with pytest.raises(ValidationError):
        backend.locate(images[0], images[0], threshold=0.6, references=[images[1]])


def test_patchcore_caches_references_by_path_and_mtime(tmp_path: Path) -> None:
    images = _extract_fixture_images(tmp_path, count=5)
    refs = images[:3]
    q1, q2 = images[3], images[4]
    call_counts: Counter[Path] = Counter()

    def counting_extractor(path: Path) -> tuple[np.ndarray, tuple[int, int]]:
        resolved = path.resolve()
        call_counts[resolved] += 1
        idx = sum(resolved.name.encode("utf-8")) % 5
        arr = np.full((4, 2), float(idx), dtype=np.float32)
        return arr, (2, 2)

    backend = PatchCoreBackend(extractor=counting_extractor)

    # First call extracts all 3 references + q1.
    backend.locate(q1, tmp_path / "unused.png", threshold=0.6, references=refs)
    for ref in refs:
        assert call_counts[ref.resolve()] == 1
    assert call_counts[q1.resolve()] == 1

    # Second call with identical references hits memory bank cache (no ref re-extraction).
    backend.locate(q2, tmp_path / "unused.png", threshold=0.6, references=refs)
    for ref in refs:
        assert call_counts[ref.resolve()] == 1
    assert call_counts[q2.resolve()] == 1

    # Updating a reference file's mtime invalidates the cache and triggers re-extraction.
    st = refs[0].stat()
    os.utime(refs[0], ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000_000))
    backend.locate(q2, tmp_path / "unused.png", threshold=0.6, references=refs)
    for ref in refs:
        assert call_counts[ref.resolve()] == 2


def test_get_backend_patchcore_raises_backend_error_when_torch_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    get_backend.cache_clear()
    monkeypatch.setitem(sys.modules, "torch", None)
    monkeypatch.setitem(sys.modules, "torchvision", None)
    try:
        with pytest.raises(BackendError) as exc_info:
            get_backend("patchcore")
        assert "uv sync --extra patchcore" in str(exc_info.value)
    finally:
        get_backend.cache_clear()


def test_crop_and_draw_overlay_produce_decodable_expected_sizes(tmp_path: Path) -> None:
    images = _extract_fixture_images(tmp_path, count=1)
    query_img = images[0]
    bbox = BBox(x1=80, y1=120, x2=220, y2=270)

    cropped_path = tmp_path / "out" / "crop.png"
    crop(query_img, bbox, cropped_path)
    with Image.open(cropped_path) as cropped:
        assert cropped.size == (bbox.x2 - bbox.x1, bbox.y2 - bbox.y1)
        assert cropped.mode == "RGB"

    overlay_path = tmp_path / "out" / "overlay.png"
    draw_overlay(query_img, bbox, 0.94, overlay_path)
    with Image.open(query_img) as orig, Image.open(overlay_path) as overlaid:
        assert overlaid.size == orig.size
        assert overlaid.mode == "RGB"
        assert not np.array_equal(np.asarray(orig.convert("RGB")), np.asarray(overlaid))


def test_vision_error_handling(tmp_path: Path) -> None:
    images = _extract_fixture_images(tmp_path, count=1)
    query_img = images[0]
    backend = get_backend("template")

    with pytest.raises(NotFoundError):
        backend.locate(tmp_path / "missing.png", query_img, threshold=0.5)

    with pytest.raises(ValidationError):
        backend.locate(query_img, query_img, threshold=float("nan"))

    with pytest.raises(ValidationError):
        crop(query_img, BBox(x1=0, y1=0, x2=400, y2=200), tmp_path / "bad_crop.png")

    with pytest.raises(ValidationError):
        draw_overlay(query_img, BBox(x1=0, y1=0, x2=200, y2=400), 0.9, tmp_path / "bad_ov.png")

    corrupt_path = tmp_path / "corrupt.png"
    corrupt_path.write_bytes(b"not-a-real-image")
    with pytest.raises(ValidationError):
        backend.locate(corrupt_path, query_img, threshold=0.5)
