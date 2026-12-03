"""WP1 不需模型下載或資料庫的整合邊界回歸測試。"""
from __future__ import annotations

import ast
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
import torch
from PIL import Image

from app.vision import locate
from app.errors import AppError, ERR_NO_PARTS_FOUND
from app.services.vision_db import assign_unseen_to_candidate
from scripts.eval_single import _eval_feature_set
from scripts.eval_detectors import compare_detectors


@pytest.mark.parametrize("candidate_id", [7, 22])
def test_existing_candidate_detection_is_idempotent(candidate_id):
    class ReadOnlySession:
        def execute(self, stmt):
            assert "candidate_image.detection_id" in str(stmt)
            return SimpleNamespace(scalars=lambda: SimpleNamespace(first=lambda: candidate_id))

        def add(self, _row):
            pytest.fail("Existing detection must not insert a second association")

    pending, logs = {candidate_id: [np.array([1., 0.])]}, []
    before = list(pending[candidate_id])
    assert assign_unseen_to_candidate(ReadOnlySession(), 11, np.array([1., 0.]), [], pending, logs) == (candidate_id, False)
    assert pending[candidate_id] == before
    assert logs == []


@pytest.mark.parametrize("detector, expected_sizes", [("owlv2", [[200, 200]]), ("owlvit", [[100, 200]])])
def test_detector_geometry_defaults_and_clipping(monkeypatch, detector, expected_sizes):
    class Processor:
        def __call__(self, **kwargs):
            return {"pixel_values": torch.zeros(1)}

        def post_process_object_detection(self, outputs, threshold, target_sizes):
            assert threshold == 0.24
            assert target_sizes.tolist() == expected_sizes
            return [{"boxes": torch.tensor([[-10., -5., 40., 30.], [210., 150., 220., 160.]]),
                     "scores": torch.tensor([0.8, 0.7]), "labels": torch.tensor([0, 0])}]

    pair = (Processor(), lambda **kw: None)
    monkeypatch.setattr(locate, "get_device", lambda: torch.device("cpu"))
    monkeypatch.setattr(locate, "get_owlv2", lambda: pair if detector == "owlv2" else pytest.fail("wrong model"))
    monkeypatch.setattr(locate, "get_owlvit", lambda: pair if detector == "owlvit" else pytest.fail("wrong model"))
    boxes, _ = locate.locate_all(Image.new("RGB", (200, 100)), detector=detector)
    assert len(boxes) == 1
    assert boxes[0].xyxy == (0, 0, 40, 30)


def test_eval_e4_reports_both_margins_and_1nn_few_shot():
    samples = {1: np.array([[1., 0., 0.], [0., 1., 0.]]),
               2: np.array([[0., 0., 1.]])}
    tests = [{"is_unseen": False, "class_id": 1}, {"is_unseen": True, "class_id": None}]
    result = _eval_feature_set("fixed", samples, np.array([[1., 0., 0.], [-1., 0., 0.]]), tests, shots=(1, 2))
    assert result["few_shot_accuracy"]["2_shot"]["accuracy"] == 1
    comparison = result["new_class_discovery"]["margin_comparison"]
    assert set(comparison) == {"0.0", "0.05"}
    for row in comparison.values():
        assert sum(row["known_decisions"].values()) == 1
        assert sum(row["unseen_decisions"].values()) == 1


def test_e5_saved_comparison_records_three_sources():
    result = compare_detectors(Path("unused"), [])
    assert set(result) == {"owlvit", "sam_amg", "owlv2"}
    assert result["owlv2"]["thr"] == 0.24
    for row in result.values():
        assert row["split"] == "report"
        assert len(row["source_sha256"]) == 64
        assert row["mean_ms"] > 0


def test_service_and_eval_do_not_override_owlv2_containment():
    root = Path(__file__).resolve().parents[1]
    for rel in ("app/services/inspection.py", "scripts/eval_scene_helpers.py"):
        tree = ast.parse((root / rel).read_text())
        calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
                 and n.func.id == "locate_all"]
        assert calls
        for call in calls:
            assert "containment_thr" not in {k.arg for k in call.keywords}


@pytest.fixture
def empty_detector(monkeypatch):
    records = []
    processed = {"boxes": torch.empty((0, 4)), "scores": torch.empty(0),
                 "labels": torch.empty(0, dtype=torch.long)}

    class Processor:
        def __call__(self, **kwargs):
            return {"pixel_values": torch.zeros(1)}

        def post_process_object_detection(self, **kwargs):
            return [processed]

    monkeypatch.setattr(locate, "get_device", lambda: torch.device("cpu"))
    monkeypatch.setattr(locate, "get_owlv2", lambda: (Processor(), lambda **kw: None))
    monkeypatch.setattr(locate, "log_event", lambda *args: records.append(args))
    return processed, records


def dark_part(background=0):
    arr = np.full((100, 200, 3), background, dtype=np.uint8)
    arr[30:70, 60:140] = (0, 90, 0)
    return Image.fromarray(arr)


@pytest.mark.parametrize("threshold", [0.24, 0.3])
def test_single_dark_part_fallback(empty_detector, threshold):
    _, records = empty_detector
    boxes, work = locate.locate_all(dark_part(), threshold=threshold)
    assert work.size == (200, 100)
    assert len(boxes) == 1
    assert boxes[0].xyxy == (56, 28, 144, 72)
    assert boxes[0].score == threshold
    assert boxes[0].label == "single_part_foreground"
    assert records[-1][2] == {"raw_count": 0, "kept_count": 1, "fallback_used": True}


@pytest.mark.parametrize("background", [0, 14, 15, 128, 255])
def test_blank_images_preserve_no_parts_found(empty_detector, background):
    with pytest.raises(AppError) as exc:
        locate.locate_all(Image.new("RGB", (100, 100), (background,) * 3))
    assert exc.value.code == ERR_NO_PARTS_FOUND.code
    assert empty_detector[1][-1][2]["fallback_used"] is False


@pytest.mark.parametrize("background", [15, 128, 255])
def test_light_background_never_falls_back(empty_detector, background):
    with pytest.raises(AppError) as exc:
        locate.locate_all(dark_part(background))
    assert exc.value.code == ERR_NO_PARTS_FOUND.code


def test_fallback_disabled_and_e5_returns_empty(empty_detector):
    from scripts.eval_scene_helpers import safe_locate_all

    with pytest.raises(AppError) as exc:
        locate.locate_all(dark_part(), fallback_single_dark_bg=False)
    assert exc.value.code == ERR_NO_PARTS_FOUND.code
    assert safe_locate_all(dark_part(), locate.DEFAULT_TEXT_PROMPTS, 0.24) == []
    assert all(record[2]["fallback_used"] is False for record in empty_detector[1])


def test_normal_detection_skips_fallback(empty_detector, monkeypatch):
    processed, records = empty_detector
    processed.update(boxes=torch.tensor([[60., 30., 140., 70.]]),
                     scores=torch.tensor([0.8]), labels=torch.tensor([0]))
    monkeypatch.setattr(locate, "single_dark_foreground", lambda *args: pytest.fail("unexpected fallback"))
    boxes, _ = locate.locate_all(dark_part())
    assert boxes[0].xyxy == (60, 30, 140, 70)
    assert records[-1][2]["fallback_used"] is False


def test_fallback_after_area_filter_preserves_top_score(empty_detector):
    processed, _ = empty_detector
    processed.update(boxes=torch.tensor([[0., 0., 200., 100.]]),
                     scores=torch.tensor([0.7]), labels=torch.tensor([0]))
    boxes, _ = locate.locate_all(dark_part())
    assert len(boxes) == 1
    assert boxes[0].score == pytest.approx(0.7)
    assert boxes[0].label == "single_part_foreground"


def test_fallback_maps_downscaled_box_to_returned_original(empty_detector, monkeypatch):
    image = dark_part()
    monkeypatch.setattr(locate, "prepare_image", lambda *args, **kw: (image.resize((100, 50), Image.Resampling.NEAREST), 0.5))
    boxes, work = locate.locate_all(image, allow_downscale=True)
    assert work.size == image.size
    assert boxes[0].xyxy == (56, 28, 144, 72)


@pytest.mark.parametrize("bounds", [(49, 49, 51, 51), (10, 49, 90, 51), (3, 3, 97, 97)])
def test_fallback_rejects_tiny_thin_or_overfull_foreground(empty_detector, bounds):
    arr = np.zeros((100, 100, 3), dtype=np.uint8)
    x1, y1, x2, y2 = bounds
    arr[y1:y2, x1:x2] = 90
    with pytest.raises(AppError) as exc:
        locate.locate_all(Image.fromarray(arr))
    assert exc.value.code == ERR_NO_PARTS_FOUND.code


def test_user_sample_crop_matches_inference(monkeypatch, tmp_path):
    from app.services import sample_ops
    from app.db.models import Inspection, UploadedImage
    from app.vision.embed import tight_crop_foreground, pad_to_square
    image = Image.new("RGB", (100, 100))
    pixels = np.asarray(image).copy()
    pixels[40:60, 35:65] = 180
    image = Image.fromarray(pixels)
    image.save(tmp_path / "input.png")
    expected = pad_to_square(tight_crop_foreground(image, thr=25, margin=0.05))
    captured = []
    class Embedding:
        __tablename__ = "sample_embedding"
        def __init__(self, **kwargs):
            pass
    class MemorySession:
        def get(self, model, key):
            if model == Inspection:
                return SimpleNamespace(image_id=1)
            if model == UploadedImage:
                return SimpleNamespace(file_path="input.png")
            return SimpleNamespace(embedding=[1., 0.])
        def add(self, row):
            if hasattr(row, "source"):
                row.sample_id = 1
                captured.append(row)
        def flush(self):
            pass
    monkeypatch.setattr(sample_ops, "get_settings", lambda: SimpleNamespace(data_path=tmp_path))
    monkeypatch.setattr(sample_ops, "get_vector_models", lambda _: (Embedding, None, Embedding))
    det = SimpleNamespace(inspection_id=1, detection_id=1, mask_path=None,
                          bbox_x=0, bbox_y=0, bbox_w=100, bbox_h=100)
    sample_ops.save_detection_crop_as_sample(MemorySession(), det, 30, "fixed", [])
    with Image.open(tmp_path / captured[0].file_path) as saved:
        assert saved.size == expected.size
        np.testing.assert_array_equal(saved, expected)
