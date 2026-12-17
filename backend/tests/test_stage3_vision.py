"""階段 3 完整影像辨識流程、錯誤邊界、分層規範與資料庫整合測試。"""

from __future__ import annotations

import ast
import re
import shutil
from pathlib import Path

import numpy as np
import pytest
from PIL import Image
from sqlalchemy import delete, select

from app.config import get_settings
from app.db.models import (
    Candidate,
    CandidateImage,
    Detection,
    DetectionEmbeddingVits14,
    Inspection,
    UploadedImage,
)
from app.db.session import get_session_factory
from app.errors import AppError
from app.services.inspection import (
    classify_parts_service,
    find_similar_service,
    inspect_scene_service,
    locate_parts_service,
    register_uploaded_image,
)
from app.vision.classify import confirm_by_reference
from app.vision.cluster import match_unseen_candidate
from app.vision.embed import crop_masked_part, extract_embeddings, tight_crop_foreground
from app.vision.locate import (
    LocatedBox,
    apply_nms_and_containment,
    crop_example_box,
    locate_all,
    locate_by_examples,
    prepare_image,
)
from app.vision.registry import measure_all_models_vram
from app.vision.segment import segment_boxes


def test_architecture_layering_line_limits_and_no_training() -> None:
    backend_root = Path(__file__).resolve().parents[1]
    vision_dir = backend_root / "app" / "vision"
    for py_file in vision_dir.glob("*.py"):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert not alias.name.startswith(("app.db", "app.api", "app.services")), py_file.name
            elif isinstance(node, ast.ImportFrom) and node.module:
                assert not node.module.startswith(("app.db", "app.api", "app.services")), py_file.name

    forbidden = re.compile(r"(\.backward\s*\(|torch\.optim\b|optimizer\.step\s*\()")
    for folder in (backend_root / "app", backend_root / "scripts"):
        for py_file in folder.rglob("*.py"):
            text = py_file.read_text(encoding="utf-8")
            lines = text.splitlines()
            assert len(lines) < 300, f"{py_file} exceeds 300 lines ({len(lines)})"
            assert not forbidden.search(text), f"Forbidden training code in {py_file}"


def test_prepare_image_and_example_box_validation() -> None:
    huge = Image.new("RGB", (2400, 1200), (80, 90, 100))
    with pytest.raises(AppError) as exc_large:
        prepare_image(huge, allow_downscale=False)
    assert exc_large.value.code == "image_too_large"

    scaled, scale = prepare_image(huge, allow_downscale=True)
    assert scaled.size == (2000, 1000)
    assert np.isclose(scale, 2000 / 2400)

    small_img = Image.new("RGB", (200, 200), (128, 128, 128))
    with pytest.raises(AppError) as exc_small:
        crop_example_box(small_img, (10, 10, 12, 12))
    assert exc_small.value.code == "example_box_too_small"


def test_containment_suppression_mask_crop_and_clustering() -> None:
    boxes = np.array(
        [
            [10.0, 10.0, 110.0, 110.0],  # 高分大框
            [20.0, 20.0, 90.0, 90.0],    # 完全在內部的低分小框（包含率 1.0）
            [200.0, 200.0, 260.0, 260.0],
        ],
        dtype=np.float32,
    )
    scores = np.array([0.9, 0.7, 0.8], dtype=np.float32)
    kept = apply_nms_and_containment(boxes, scores, ["a", "a", "a"], 400, 400, nms_iou=0.5, containment_thr=0.8)
    assert len(kept) == 2
    assert [(b.bbox_x, b.bbox_y, b.bbox_w, b.bbox_h) for b in kept] == [
        (10, 10, 100, 100),
        (200, 200, 60, 60),
    ]

    # 低分大框包住高分小框：預設保留兩者，範例定位只保留小框與獨立框。
    child_scores = np.array([0.7, 0.9, 0.8], dtype=np.float32)
    assert len(apply_nms_and_containment(boxes, child_scores, ["a"] * 3, 400, 400)) == 3
    kept = apply_nms_and_containment(
        boxes, child_scores, ["a"] * 3, 400, 400, drop_parent_wrappers=True,
    )
    assert [b.xyxy for b in kept] == [(20, 20, 90, 90), (200, 200, 260, 260)]

    # 遮罩外區域塗黑
    img = Image.new("RGB", (20, 20), (255, 120, 30))
    mask = np.zeros((20, 20), dtype=bool)
    mask[5:15, 5:15] = True
    cropped = crop_masked_part(img, (0, 0, 20, 20), mask)
    assert cropped.getpixel((0, 0)) == (0, 0, 0)
    assert cropped.getpixel((10, 10)) == (255, 120, 30)

    # 第二階段參考相似度確認與候選分群 (>=0.8 併入，<0.8 另開)
    vecs = np.array([[1.0, 0.0], [0.5, 0.866], [0.9, 0.435]], dtype=np.float32)
    confirmed = confirm_by_reference(vecs, np.array([1.0, 0.0], dtype=np.float32), 0.75)
    assert [idx for idx, _s in confirmed] == [0, 2]

    cand_centroids = [(7, np.array([1.0, 0.0, 0.0], dtype=np.float32))]
    cid_hit, _ = match_unseen_candidate(np.array([0.9, 0.435, 0.0], dtype=np.float32), cand_centroids, 0.8)
    cid_miss, _ = match_unseen_candidate(np.array([0.0, 1.0, 0.0], dtype=np.float32), cand_centroids, 0.8)
    assert cid_hit == 7
    assert cid_miss is None


def test_real_tless_inference_and_vram_snapshot() -> None:
    snap = measure_all_models_vram("dinov2_vits14")
    assert snap["after_all_three"]["total_mib"] >= 0.0
    if snap["after_all_three"]["total_mib"] > 0:
        assert snap["after_all_three"]["allocated_mib"] < snap["after_all_three"]["total_mib"]

    data_dir = get_settings().data_path
    with Image.open(data_dir / "tless" / "test_primesense" / "000002" / "rgb" / "000003.png") as im:
        scene = im.convert("RGB")

    boxes, proc = locate_all(scene, threshold=0.05)
    assert len(boxes) >= 1 and isinstance(boxes[0], LocatedBox)
    segs = segment_boxes(proc, boxes, save_dir=None)
    assert len(segs) == len(boxes)
    crops = [crop_masked_part(proc, (b.bbox_x, b.bbox_y, b.bbox_w, b.bbox_h), m) for b, (m, _p) in zip(boxes, segs)]
    embs = extract_embeddings(crops, model_name="dinov2_vits14")
    assert embs.shape == (len(boxes), 384)
    assert np.allclose(np.linalg.norm(embs, axis=1), 1.0, atol=1e-4)

    q_crop = crop_example_box(proc, (boxes[0].bbox_x, boxes[0].bbox_y, boxes[0].bbox_w, boxes[0].bbox_h))
    ex_boxes, _ = locate_by_examples(proc, [q_crop], threshold=0.5)
    assert len(ex_boxes) >= 1


def test_service_inspection_db_roundtrip_and_cleanup() -> None:
    settings = get_settings()
    uploads_dir = settings.data_path / "uploads"
    uploads_dir.mkdir(parents=True, exist_ok=True)
    tmp_img_rel = "uploads/test_stage3_scene2.png"
    tmp_img_abs = settings.data_path / tmp_img_rel
    shutil.copy2(settings.data_path / "tless" / "test_primesense" / "000002" / "rgb" / "000003.png", tmp_img_abs)

    db = get_session_factory()()
    created_insp_ids: list[int] = []
    created_mask_paths: list[Path] = []
    created_image_id: int | None = None
    try:
        res = inspect_scene_service(db, tmp_img_rel, expected_list_code="W-0002")
        created_insp_ids.append(int(res["inspection_id"]))
        assert res["result"] in ("match", "mismatch", "undetermined")
        assert len(res["detections"]) >= 1
        first_det = res["detections"][0]
        assert first_det["mask_path"] is not None
        for d in res["detections"]:
            if d["mask_path"]:
                p = settings.data_path / d["mask_path"]
                assert p.is_file()
                created_mask_paths.append(p)
        assert len(first_det["similar_samples"]) == 5

        sim_by_det = find_similar_service(db, detection_id=int(first_det["detection_id"]), top_k=5)
        assert len(sim_by_det) == 5

        # 再測一次 class / example 定位服務
        img_row = register_uploaded_image(db, tmp_img_rel)
        created_image_id = int(img_row.image_id)
        ex_loc = locate_parts_service(
            db,
            image_id=created_image_id,
            find_mode="example",
            example_bbox=tuple(first_det["bbox"]),
            confirm_threshold=0.70,
        )
        created_insp_ids.append(int(ex_loc["inspection_id"]))
        for d in ex_loc["detections"]:
            if d["mask_path"]:
                created_mask_paths.append(settings.data_path / d["mask_path"])
        cls_res = classify_parts_service(db, int(ex_loc["inspection_id"]))
        assert cls_res["result"] == "undetermined"
    finally:
        for iid in created_insp_ids:
            det_ids = db.execute(select(Detection.detection_id).where(Detection.inspection_id == iid)).scalars().all()
            if det_ids:
                cand_ids = (
                    db.execute(select(CandidateImage.candidate_id).where(CandidateImage.detection_id.in_(det_ids)))
                    .scalars()
                    .all()
                )
                db.execute(delete(CandidateImage).where(CandidateImage.detection_id.in_(det_ids)))
                db.execute(delete(DetectionEmbeddingVits14).where(DetectionEmbeddingVits14.detection_id.in_(det_ids)))
                db.execute(delete(Inspection).where(Inspection.inspection_id == iid))
                db.flush()
                for cid in set(cand_ids):
                    rem = db.execute(select(CandidateImage).where(CandidateImage.candidate_id == cid)).first()
                    if rem is None:
                        db.execute(delete(Candidate).where(Candidate.candidate_id == cid))
            else:
                db.execute(delete(Inspection).where(Inspection.inspection_id == iid))
        if created_image_id is not None:
            db.execute(delete(UploadedImage).where(UploadedImage.image_id == created_image_id))
        db.commit()
        db.close()
        for mp in created_mask_paths:
            mp.unlink(missing_ok=True)
        tmp_img_abs.unlink(missing_ok=True)


def test_group_boxes_and_area_filter() -> None:
    boxes = np.array([[0., 0., 100., 100.], [10., 10., 30., 30.], [60., 60., 80., 80.]])
    scores = np.array([0.99, 0.8, 0.7])
    kept = apply_nms_and_containment(boxes, scores, ["part"] * 3, 200, 200,
                                     containment_thr=None, drop_group_boxes=True)
    assert [b.xyxy for b in kept] == [(10, 10, 30, 30), (60, 60, 80, 80)]
    # One child alone must not remove its parent; default containment still suppresses children.
    assert len(apply_nms_and_containment(boxes[:2], scores[:2], [""] * 2, 200, 200,
                                        containment_thr=None, drop_group_boxes=True)) == 2
    assert len(apply_nms_and_containment(boxes, scores, [""] * 3, 200, 200)) == 1
    assert len(apply_nms_and_containment(boxes, scores, [""] * 3, 100, 100,
                                        containment_thr=None, max_area_ratio=1.0)) == 2


def test_tight_crop_foreground_brightness_margin_and_empty() -> None:
    arr = np.zeros((100, 100, 3), dtype=np.uint8)
    arr[30:51, 20:61, 0] = 26
    arr[0, 0] = 25  # strict > 25, max channel rather than average
    cropped = tight_crop_foreground(Image.fromarray(arr))
    assert cropped.size == (45, 25)  # 40 * .05 = 2 pixels each side
    assert cropped.getpixel((2, 2)) == (26, 0, 0)
    assert tight_crop_foreground(Image.new("RGB", (50, 20))).size == (50, 20)
    edge = Image.new("RGB", (10, 10), (26, 0, 0))
    assert tight_crop_foreground(edge).size == (10, 10)
