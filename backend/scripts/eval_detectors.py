"""E5 三種純推論定位比較；優先引用 tune 選參、report 評分的實驗產物。"""
from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path

import numpy as np
import torch
from PIL import Image

from app.vision.locate import apply_nms_and_containment, locate_all
from app.vision.registry import get_gpu_memory_mib, get_mobilesam, unload_all
from scripts.eval_scene_helpers import greedy_match, load_frame_gt
from app.errors import AppError, ERR_NO_PARTS_FOUND

METHODS = ("owlvit", "sam_amg", "owlv2")
SCORES = Path(__file__).resolve().parents[2] / "experiments/opt/out/det_scores.json"


def _sync():
    if torch.cuda.is_available():
        torch.cuda.synchronize()


def _live_comparison(data_dir, frames):
    """缺少產物時只於 tune 選門檻，再於 report 執行同一設定。"""
    results = {}
    for method in METHODS:
        unload_all()
        generator = None
        if method == "sam_amg":
            from mobile_sam import SamAutomaticMaskGenerator
            generator = SamAutomaticMaskGenerator(
                get_mobilesam().model, points_per_side=32, pred_iou_thresh=0.7,
                stability_score_thresh=0.85, min_mask_region_area=200)

        def detect(img):
            if generator is None:
                try:
                    return locate_all(img, detector=method, threshold=0.01,
                                      containment_thr=None, drop_group_boxes=False, max_area_ratio=None,
                                      fallback_single_dark_bg=False)[0]
                except AppError as exc:
                    if exc.code == ERR_NO_PARTS_FOUND.code:
                        return []
                    raise
            masks = generator.generate(np.asarray(img))
            boxes, scores = [], []
            for m in masks:
                x, y, w, h = m["bbox"]
                if w * h > 0.25 * img.width * img.height or min(w, h) < 12:
                    continue
                boxes.append((x, y, x + w, y + h))
                scores.append(float(m["predicted_iou"]) * float(m["stability_score"]))
            return apply_nms_and_containment(np.asarray(boxes), np.asarray(scores), [method] * len(scores),
                                             *img.size, containment_thr=None)

        # Exclude cold start/model loading from measured per-frame inference.
        for item in frames[:3]:
            with Image.open(data_dir / item["file_path"]) as raw:
                detect(raw.convert("RGB"))
        if torch.cuda.is_available():
            torch.cuda.reset_peak_memory_stats()
        raw_rows, times = [], []
        for item in frames:
            with Image.open(data_dir / item["file_path"]) as raw:
                img = raw.convert("RGB")
            _sync()
            start = time.perf_counter()
            boxes = detect(img)
            _sync()
            times.append((time.perf_counter() - start) * 1000)
            gt = load_frame_gt(data_dir, int(item["scene_id"]), int(item["frame_id"]))
            gt_boxes = [g["bbox"] for g in gt if g["visib_fract"] > 0.1 and min(g["bbox"][2:]) > 0]
            raw_rows.append((item["split"], boxes, gt_boxes, img.size))

        def score(split, threshold):
            tp = fp = total = count = 0
            for label, boxes, gt, size in raw_rows:
                if label != split:
                    continue
                selected = [b for b in boxes if b.score >= threshold]
                kept = apply_nms_and_containment(
                    np.asarray([b.xyxy for b in selected]), np.asarray([b.score for b in selected]),
                    [method] * len(selected), *size, containment_thr=None, drop_group_boxes=True, max_area_ratio=0.5)
                t, f = greedy_match(kept, gt)
                tp += t; fp += f; total += len(gt); count += 1
            recall, precision = tp / max(1, total), tp / max(1, tp + fp)
            return {"frames": count, "recall": recall, "precision": precision,
                    "f1": 2 * recall * precision / max(1e-9, recall + precision), "fp_per_img": fp / max(1, count)}

        best = max((score("tune", t / 100) | {"thr": t / 100} for t in range(1, 96)), key=lambda r: r["f1"])
        results[method] = {"method": method, "thr": best["thr"], "contain": False, "group": True,
                           "tune_f1": best["f1"], **score("report", best["thr"]),
                           "mean_ms": float(np.mean(times)), "p95_ms": float(np.percentile(times, 95)),
                           "vram": get_gpu_memory_mib(),
                           "peak_vram_mib": torch.cuda.max_memory_allocated() / 2**20 if torch.cuda.is_available() else 0.0,
                           "source": "live_inference", "split": "report"}
    return results


def compare_detectors(data_dir, frames):
    if not SCORES.is_file():
        return _live_comparison(data_dir, frames)
    rows = json.loads(SCORES.read_text())
    results = {}
    for method in METHODS:
        candidates = [r for r in rows if r["method"] == method]
        if not candidates:
            return _live_comparison(data_dir, frames)
        best = max(candidates, key=lambda r: r["tune_f1"])
        results[method] = {**best, "split": "report", "source": str(SCORES.relative_to(SCORES.parents[3])),
                           "source_sha256": hashlib.sha256(SCORES.read_bytes()).hexdigest(),
                           "timing_provenance": "recorded experiment; not current pipeline timing",
                           "selection": "highest tune_f1; report metrics never used for selection"}
    return results
