"""Evaluate OS2D one-shot visual localization backend on public datasets (WO-017).

Measures:
1. Image-level anomaly detection AUROC (highest predicted box score) and CPU
   inference latency across public TL-Caxton and MVTec LOCO slices using a single
   cropped teaching exemplar per slice with strict exemplar/test disjointness.
2. Positive component-localization sanity check: crops one splicing connector from
   a good MVTec LOCO image and locates it across 10 other good images.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import sys
import tempfile
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from PIL import Image

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from evoskill.config import write_atomic  # noqa: E402
from evoskill.domain import BBox  # noqa: E402
from evoskill.vision import (  # noqa: E402
    OS2D_COMMIT,
    OS2D_LICENSE,
    OS2D_REPO_URL,
    OS2D_WEIGHTS_FILENAME,
    OS2D_WEIGHTS_GDRIVE_VIEW_URL,
    OS2D_WEIGHTS_SHA256,
    crop,
    ensure_os2d_source,
    ensure_os2d_weights,
    get_backend,
)
from experiments.vision_backends import (  # noqa: E402
    DEFAULT_DATASETS_DIR,
    DatasetSlice,
    SampleItem,
    compute_auroc,
    load_all_slices,
    verify_auroc_self_check,
)

logger = logging.getLogger("os2d_eval")

DEFAULT_OUTPUT_PATH = Path("experiments/results/os2d_eval.json")
DEFAULT_MANIFEST_PATH = Path("storage/slice_manifest.json")
DEFAULT_STORAGE_IMAGES_DIR = Path("storage/images")
EVAL_SLICES: tuple[str, ...] = (
    "tl_caxton_over_all",
    "tl_caxton_over_150",
    "mvtec_loco_splicing_logical",
    "mvtec_loco_splicing_structural",
)
COMPONENT_HIT_IOU_THRESHOLD = 0.3
COMPONENT_NUM_TARGETS = 10
MIN_TEST_IMAGES_PER_SLICE = 40


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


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
    return float(inter / union) if union > 0 else 0.0


def _bbox_center_inside(pred: BBox, target: BBox) -> bool:
    cx = 0.5 * (pred.x1 + pred.x2)
    cy = 0.5 * (pred.y1 + pred.y2)
    return target.x1 <= cx <= target.x2 and target.y1 <= cy <= target.y2


def _load_manifest_teaching(
    manifest_path: Path,
    images_dir: Path,
    asset_code: str,
) -> tuple[Path, BBox] | None:
    if not manifest_path.is_file():
        return None
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    entry = manifest.get(asset_code)
    if not isinstance(entry, dict) or entry.get("role") != "teaching":
        return None
    raw_box = entry.get("teaching_bbox")
    if not isinstance(raw_box, dict):
        return None
    candidates = sorted(images_dir.glob(f"{asset_code}.*"))
    if not candidates:
        return None
    return candidates[0], BBox(**raw_box)


def _select_teaching_exemplar(
    slice_name: str,
    ds: DatasetSlice,
    manifest_path: Path,
    images_dir: Path,
) -> tuple[str, Path, BBox]:
    """Select the canonical teaching exemplar image + teaching_bbox for a slice."""
    manifest_map = {
        "tl_caxton_over_all": "am-teach-01",
        "tl_caxton_over_150": "am-teach-01",
        "mvtec_loco_splicing_logical": "assembly-teach-01",
    }
    asset_code = manifest_map.get(slice_name)
    if asset_code is not None:
        loaded = _load_manifest_teaching(manifest_path, images_dir, asset_code)
        if loaded is not None:
            img_path, bbox = loaded
            return f"slice_manifest:{asset_code}", img_path, bbox

    if not ds.defect_exemplar_pool:
        raise RuntimeError(f"Slice {slice_name} has no defect exemplars available")
    ex = ds.defect_exemplar_pool[0]
    if ex.bbox is None:
        raise RuntimeError(f"Defect exemplar {ex.sample_id} in {slice_name} lacks a bbox")
    return f"exemplar_pool:{ex.sample_id}", ex.image_path, ex.bbox


def _filter_disjoint_test_items(
    items: Sequence[SampleItem],
    exemplar_sha256: str,
) -> list[SampleItem]:
    """Exclude any test sample whose image bytes match the teaching exemplar."""
    kept: list[SampleItem] = []
    for item in items:
        if _sha256_file(item.image_path) == exemplar_sha256:
            logger.info(
                "Excluding exemplar image %s from test set to prevent leakage", item.sample_id
            )
            continue
        kept.append(item)
    return kept


def _detect_loco_connector_boxes(image_path: Path) -> list[BBox]:
    """Deterministically estimate left/right Wago connector bboxes on a good LOCO image.

    Uses HSV segmentation of the vivid orange connector levers (H in [4, 14],
    S >= 170, V >= 150) followed by a vertical morphological opening (5x13) to
    remove horizontal connecting wires (yellow or red-orange) while keeping the
    taller orange lever blocks, then expands outward by 55 px to include the
    transparent plastic housing and 8 px vertically.
    """
    with Image.open(image_path) as img:
        rgb = np.asarray(img.convert("RGB"), dtype=np.uint8)
    hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)
    mask = (
        (hsv[:, :, 0] >= 4)
        & (hsv[:, :, 0] <= 14)
        & (hsv[:, :, 1] >= 170)
        & (hsv[:, :, 2] >= 150)
    ).astype(np.uint8)
    mask = cv2.morphologyEx(
        mask, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (5, 13))
    )
    mask = cv2.morphologyEx(
        mask, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (11, 15))
    )

    h_img, w_img = mask.shape
    boxes: list[BBox] = []
    for side, (x_lo, x_hi) in (("left", (0, w_img // 2)), ("right", (w_img // 2, w_img))):
        sub = mask[:, x_lo:x_hi]
        n_labels, labels, stats, _ = cv2.connectedComponentsWithStats(sub)
        if n_labels <= 1:
            continue
        areas = stats[1:, cv2.CC_STAT_AREA]
        best_area = int(areas.max())
        selected = np.zeros_like(sub)
        for lbl_idx, area in enumerate(areas, start=1):
            if area >= 0.15 * best_area:
                selected[labels == lbl_idx] = 1
        ys, xs = np.nonzero(selected)
        if xs.size == 0:
            continue
        x1 = int(xs.min()) + x_lo
        x2 = int(xs.max()) + x_lo + 1
        y1 = int(ys.min())
        y2 = int(ys.max()) + 1
        if side == "left":
            x1 = max(0, x1 - 55)
            x2 = min(w_img, x2 + 6)
        else:
            x1 = max(0, x1 - 6)
            x2 = min(w_img, x2 + 55)
        y1 = max(0, y1 - 8)
        y2 = min(h_img, y2 + 8)
        boxes.append(BBox(x1=x1, y1=y1, x2=x2, y2=y2))
    if len(boxes) != 2:
        raise RuntimeError(
            f"Expected 2 connectors in good LOCO image {image_path}, detected {len(boxes)}"
        )
    return boxes


def evaluate_slice_os2d(
    backend: Any,
    slice_name: str,
    ds: DatasetSlice,
    *,
    manifest_path: Path,
    images_dir: Path,
    tmp_dir: Path,
) -> dict[str, Any]:
    """Run real OS2D on one slice and return AUROC, counts, and CPU latency."""
    ex_label, ex_image_path, ex_bbox = _select_teaching_exemplar(
        slice_name, ds, manifest_path, images_dir
    )
    ex_sha256 = _sha256_file(ex_image_path)

    test_good = _filter_disjoint_test_items(ds.test_good, ex_sha256)
    test_anom = _filter_disjoint_test_items(ds.test_anomalous, ex_sha256)
    total_test = len(test_good) + len(test_anom)
    if total_test < MIN_TEST_IMAGES_PER_SLICE:
        raise RuntimeError(
            f"Slice {slice_name} has only {total_test} test images "
            f"(< required {MIN_TEST_IMAGES_PER_SLICE})"
        )

    # Assert strict hash disjointness between teaching exemplar and all test images.
    test_items = list(test_good) + list(test_anom)
    for item in test_items:
        if _sha256_file(item.image_path) == ex_sha256:
            raise RuntimeError(f"Data leakage detected in {slice_name}: {item.sample_id}")

    ex_crop_path = tmp_dir / f"{slice_name}_exemplar.png"
    crop(ex_image_path, ex_bbox, ex_crop_path)

    labels = np.array([0] * len(test_good) + [1] * len(test_anom), dtype=np.int64)
    scores = np.empty(len(test_items), dtype=np.float64)

    t0 = time.perf_counter()
    for idx, item in enumerate(test_items):
        _, score = backend.locate(item.image_path, ex_crop_path, threshold=0.0)
        scores[idx] = score
    elapsed = time.perf_counter() - t0

    auroc = compute_auroc(labels, scores)
    sec_per_image = elapsed / len(test_items)
    good_scores = scores[: len(test_good)]
    anom_scores = scores[len(test_good) :]

    logger.info(
        "Slice %-32s | AUROC=%.4f | n_good=%d | n_anom=%d | %.4fs/img | "
        "good_mean=%.4f | anom_mean=%.4f",
        slice_name,
        auroc,
        len(test_good),
        len(test_anom),
        sec_per_image,
        float(good_scores.mean()),
        float(anom_scores.mean()),
    )
    return {
        "slice": slice_name,
        "description": ds.description,
        "exemplar_source": ex_label,
        "exemplar_image": str(ex_image_path),
        "exemplar_bbox": ex_bbox.model_dump(mode="json"),
        "auroc": round(float(auroc), 6),
        "n_good": len(test_good),
        "n_anomalous": len(test_anom),
        "sec_per_image": round(float(sec_per_image), 6),
        "good_score_mean": round(float(good_scores.mean()), 6),
        "good_score_std": round(float(good_scores.std(ddof=0)), 6),
        "anomalous_score_mean": round(float(anom_scores.mean()), 6),
        "anomalous_score_std": round(float(anom_scores.std(ddof=0)), 6),
    }


def run_component_localization_check(
    backend: Any,
    good_items: Sequence[SampleItem],
    *,
    tmp_dir: Path,
    n_targets: int = COMPONENT_NUM_TARGETS,
) -> dict[str, Any]:
    """Crop one connector from a good LOCO image and localize it on 10 other good images."""
    if len(good_items) < n_targets + 1:
        raise RuntimeError(
            f"Need at least {n_targets + 1} good LOCO images for component check, "
            f"got {len(good_items)}"
        )

    exemplar_item = good_items[0]
    target_items = list(good_items[1 : 1 + n_targets])
    ex_sha = _sha256_file(exemplar_item.image_path)
    for t_item in target_items:
        if _sha256_file(t_item.image_path) == ex_sha:
            raise RuntimeError(f"Component check target overlaps exemplar: {t_item.sample_id}")

    ex_connectors = _detect_loco_connector_boxes(exemplar_item.image_path)
    exemplar_bbox = ex_connectors[0]  # Left splicing connector
    ex_crop_path = tmp_dir / "loco_connector_exemplar.png"
    crop(exemplar_item.image_path, exemplar_bbox, ex_crop_path)

    per_image: list[dict[str, Any]] = []
    hits_iou_03 = 0
    hits_iou_05 = 0
    hits_center = 0

    t0 = time.perf_counter()
    for t_item in target_items:
        gt_boxes = _detect_loco_connector_boxes(t_item.image_path)
        pred_bbox, score = backend.locate(t_item.image_path, ex_crop_path, threshold=0.0)
        if pred_bbox is not None:
            ious = [_bbox_iou(pred_bbox, gt) for gt in gt_boxes]
            max_iou = max(ious)
            matched_side = "left" if ious[0] >= ious[1] else "right"
            center_hit = any(_bbox_center_inside(pred_bbox, gt) for gt in gt_boxes)
        else:
            max_iou = 0.0
            matched_side = "none"
            center_hit = False

        hit_03 = max_iou >= COMPONENT_HIT_IOU_THRESHOLD
        hit_05 = max_iou >= 0.5
        if hit_03:
            hits_iou_03 += 1
        if hit_05:
            hits_iou_05 += 1
        if center_hit:
            hits_center += 1

        per_image.append(
            {
                "sample_id": t_item.sample_id,
                "image": str(t_item.image_path),
                "score": round(float(score), 6),
                "pred_bbox": pred_bbox.model_dump(mode="json") if pred_bbox is not None else None,
                "gt_connector_bboxes": [b.model_dump(mode="json") for b in gt_boxes],
                "matched_side": matched_side,
                "max_iou": round(float(max_iou), 4),
                "center_in_connector": center_hit,
                "hit": hit_03,
            }
        )
    elapsed = time.perf_counter() - t0
    sec_per_image = elapsed / len(target_items)
    mean_max_iou = float(np.mean([entry["max_iou"] for entry in per_image]))

    logger.info(
        "Component localization check: %d/%d hits (IoU>=%.1f), %d/%d (IoU>=0.5), "
        "%d/%d center-in-connector, mean_max_iou=%.4f, %.4fs/img",
        hits_iou_03,
        len(target_items),
        COMPONENT_HIT_IOU_THRESHOLD,
        hits_iou_05,
        len(target_items),
        hits_center,
        len(target_items),
        mean_max_iou,
        sec_per_image,
    )
    return {
        "description": (
            "Positive sanity check: crop left splicing connector from 1 good MVTec LOCO "
            "image and locate it on 10 disjoint good images with OS2D."
        ),
        "exemplar_sample_id": exemplar_item.sample_id,
        "exemplar_image": str(exemplar_item.image_path),
        "exemplar_bbox": exemplar_bbox.model_dump(mode="json"),
        "gt_method": (
            "HSV orange lever segmentation (H in [4,14], S>=170, V>=150) + vertical "
            "morphological opening (5x13) to remove horizontal wires + connected-component "
            "bbox per image half expanded 55px outward for clear housing and 8px vertically."
        ),
        "hit_criterion": (
            "max(IoU(pred, left_connector), IoU(pred, right_connector)) "
            f">= {COMPONENT_HIT_IOU_THRESHOLD}"
        ),
        "n_targets": len(target_items),
        "n_hits": hits_iou_03,
        "n_hits_iou_05": hits_iou_05,
        "n_center_hits": hits_center,
        "mean_max_iou": round(mean_max_iou, 4),
        "sec_per_image": round(float(sec_per_image), 6),
        "per_image": per_image,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Evaluate OS2D one-shot detection backend on TL-Caxton and MVTec LOCO."
    )
    parser.add_argument(
        "--slices",
        nargs="+",
        choices=EVAL_SLICES,
        default=list(EVAL_SLICES),
        help="Dataset slices to evaluate.",
    )
    parser.add_argument(
        "--datasets-dir",
        type=Path,
        default=DEFAULT_DATASETS_DIR,
        help="Root directory of cached datasets (default: storage/datasets).",
    )
    parser.add_argument(
        "--manifest",
        type=Path,
        default=DEFAULT_MANIFEST_PATH,
        help="Path to storage/slice_manifest.json.",
    )
    parser.add_argument(
        "--images-dir",
        type=Path,
        default=DEFAULT_STORAGE_IMAGES_DIR,
        help="Path to storage/images directory.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT_PATH,
        help="Output JSON path (default: experiments/results/os2d_eval.json).",
    )
    parser.add_argument(
        "--no-download",
        action="store_true",
        help="Require OS2D source, weights, and datasets to already exist locally.",
    )
    parser.add_argument(
        "--self-check-only",
        action="store_true",
        help="Run the mandatory AUROC self-check and exit.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%H:%M:%S",
    )
    parser = build_parser()
    args = parser.parse_args(argv)

    verify_auroc_self_check()
    logger.info("AUROC self-check passed (perfect=1.0, reversed=0.0, constant=0.5, ties=0.875).")
    if args.self_check_only:
        return 0

    t_start = time.perf_counter()
    if not args.no_download:
        ensure_os2d_source()
        ensure_os2d_weights()

    slices = load_all_slices(
        args.datasets_dir,
        args.slices,
        allow_download=not args.no_download,
        timeout=60.0,
    )

    t_load0 = time.perf_counter()
    get_backend.cache_clear()
    backend = get_backend("os2d")

    # Warm up lazy model load on one exemplar/query pair so per-slice timings exclude weight load.
    with tempfile.TemporaryDirectory(prefix="wo017_os2d_") as tmpdir:
        tmp_root = Path(tmpdir)
        loco_slice = slices.get("mvtec_loco_splicing_logical") or slices.get(
            "mvtec_loco_splicing_structural"
        )
        if loco_slice is None:
            loco_extra = load_all_slices(
                args.datasets_dir,
                ["mvtec_loco_splicing_logical"],
                allow_download=False,
                timeout=60.0,
            )
            loco_slice = loco_extra["mvtec_loco_splicing_logical"]

        # Trigger lazy model load cleanly before timing slices.
        warm_img = loco_slice.test_good[0].image_path
        warm_box = _detect_loco_connector_boxes(warm_img)[0]
        warm_crop = tmp_root / "warmup_crop.png"
        crop(warm_img, warm_box, warm_crop)
        backend.locate(warm_img, warm_crop, threshold=0.0)
        model_load_and_first_call_sec = time.perf_counter() - t_load0
        logger.info("OS2D backend ready (load + first call: %.3fs)", model_load_and_first_call_sec)

        slice_results: list[dict[str, Any]] = []
        for slice_name in args.slices:
            slice_results.append(
                evaluate_slice_os2d(
                    backend,
                    slice_name,
                    slices[slice_name],
                    manifest_path=args.manifest,
                    images_dir=args.images_dir,
                    tmp_dir=tmp_root,
                )
            )

        component_check = run_component_localization_check(
            backend,
            loco_slice.test_good,
            tmp_dir=tmp_root,
        )

    total_wall = time.perf_counter() - t_start
    payload = {
        "metadata": {
            "backend": "os2d",
            "os2d_repo": OS2D_REPO_URL,
            "os2d_commit": OS2D_COMMIT,
            "os2d_license": OS2D_LICENSE,
            "weights_filename": OS2D_WEIGHTS_FILENAME,
            "weights_source": OS2D_WEIGHTS_GDRIVE_VIEW_URL,
            "weights_sha256": OS2D_WEIGHTS_SHA256,
            "score_normalization": (
                "clip(raw_cosine_correlation, 0.0, 1.0) — fixed, data-independent"
            ),
            "device": "cpu",
            "model_load_and_first_call_sec": round(float(model_load_and_first_call_sec), 4),
            "auroc_self_check": "passed",
            "total_wall_sec": round(float(total_wall), 3),
        },
        "slices": slice_results,
        "component_localization_check": component_check,
    }

    write_atomic(
        args.output,
        (json.dumps(payload, indent=2, ensure_ascii=False) + "\n").encode("utf-8"),
    )
    logger.info("Wrote OS2D evaluation results to %s (total %.2fs)", args.output, total_wall)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
