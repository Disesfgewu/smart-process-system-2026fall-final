"""SPEC 9.3 多零件場景評測：定位、範例查詢兩階段比較、整體工單比對與 GPU 耗時。"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import numpy as np
import torch
from PIL import Image
from sqlalchemy.orm import Session

from app.applog import log_event
from app.services.vision_db import get_active_image_model_name, load_active_prototypes, load_active_class_samples
from app.vision.classify import DEFAULT_GRACE_MARGIN, compare_with_expected, confirm_by_reference, decide_class_1nn
from app.vision.embed import crop_masked_part, extract_embedding, extract_embeddings, tight_crop_foreground
from app.vision.locate import DEFAULT_EXAMPLE_SCORE_THRESHOLD, DEFAULT_TEXT_PROMPTS, DEFAULT_SCORE_THRESHOLD, crop_example_box
from app.vision.segment import segment_boxes
from app.vision.registry import get_gpu_memory_mib
from scripts.eval_detectors import compare_detectors
from scripts.eval_scene_helpers import (
    aggregate_split,
    greedy_match,
    load_frame_gt,
    safe_locate_all,
    safe_locate_examples,
)


def _sync_cuda() -> None:
    if torch.cuda.is_available():
        torch.cuda.synchronize()


def _eval_example_frames(
    data_dir: Path,
    scene_tests: list[dict[str, Any]],
    model_name: str,
    stage1_thr: float = DEFAULT_EXAMPLE_SCORE_THRESHOLD,
    confirm_thr: float = 0.75,
) -> dict[str, Any]:
    """比較「只做第一階段」與「兩階段都做」的範例找零件效果。"""
    records: list[dict[str, Any]] = []
    for item in scene_tests:
        gt_all = load_frame_gt(data_dir, int(item["scene_id"]), int(item["frame_id"]))
        valid = [e for e in gt_all if e["bbox"][2] >= 16 and e["bbox"][3] >= 16 and e["visib_fract"] > 0.1]
        if not valid:
            valid = [e for e in gt_all if e["bbox"][2] >= 16 and e["bbox"][3] >= 16]
        if not valid:
            continue
        target = max(valid, key=lambda e: e["visib_fract"])
        target_oid = target["obj_id"]
        gt_count = sum(1 for e in gt_all if e["obj_id"] == target_oid and e["visib_fract"] > 0.1) or 1

        with Image.open(data_dir / str(item["file_path"])) as im:
            scene_img = im.convert("RGB")
        q_crop = crop_example_box(scene_img, target["bbox"])
        q_vec = extract_embedding(q_crop, model_name=model_name)

        boxes_s1 = safe_locate_examples(scene_img, [q_crop], thr=stage1_thr)
        s1_cnt = len(boxes_s1)
        if boxes_s1:
            segs = segment_boxes(scene_img, boxes_s1, save_dir=None)
            crops = [crop_masked_part(scene_img, (b.bbox_x, b.bbox_y, b.bbox_w, b.bbox_h), m) for b, (m, _p) in zip(boxes_s1, segs)]
            vecs = extract_embeddings(crops, model_name=model_name)
            s2_cnt = len(confirm_by_reference(vecs, q_vec, confirm_thr))
        else:
            s2_cnt = 0

        records.append({"split": item["split"], "gt": gt_count, "s1": s1_cnt, "s2": s2_cnt})

    def _summarize(key: str, split: str | None) -> dict[str, Any]:
        sub = [r for r in records if split is None or r["split"] == split]
        n = max(1, len(sub))
        exact = sum(int(r[key] == r["gt"]) for r in sub)
        over = sum(max(0, r[key] - r["gt"]) for r in sub)
        under = sum(max(0, r["gt"] - r[key]) for r in sub)
        return {
            "frames": len(sub),
            "exact_count_acc": round(exact / n, 6),
            "mean_over_count": round(over / n, 4),
            "mean_under_count": round(under / n, 4),
        }

    return {
        "stage1_threshold": stage1_thr,
        "stage2_confirm_threshold": confirm_thr,
        "stage1_only": {s or "all": _summarize("s1", s) for s in ("tune", "report", None)},
        "two_stage": {s or "all": _summarize("s2", s) for s in ("tune", "report", None)},
    }


def run_scene_eval(
    db: Session,
    data_dir: Path,
    manifest: dict[str, Any],
) -> dict[str, Any]:
    """執行 200 張場景之調整、定位、範例找零件、整體工單比對與分階段耗時評測。"""
    model_name = get_active_image_model_name(db)
    prototypes = load_active_prototypes(db, model_name)
    class_samples, thresholds = load_active_class_samples(db, model_name)
    for cid, proto, threshold in prototypes:
        if cid not in class_samples:
            class_samples[cid], thresholds[cid] = np.asarray([proto]), threshold
    unseen_set = {int(x) for x in manifest["all_unseen_ids"]}
    scene_tests: list[dict[str, Any]] = manifest["scene_tests"]

    # 0.24 已由調整用場景選定，報告集不可再次選門檻。
    sel_prompts, sel_thr = DEFAULT_TEXT_PROMPTS, DEFAULT_SCORE_THRESHOLD
    tune_res = {"selected": {"prompts": list(sel_prompts), "threshold": sel_thr},
                "source": "experiments/opt/out/det_scores.json tune split"}

    # GPU 暖機 3 張場景照片
    for item in scene_tests[:3]:
        with Image.open(data_dir / str(item["file_path"])) as im:
            img = im.convert("RGB")
        warm_boxes = safe_locate_all(img, sel_prompts, sel_thr)
        if warm_boxes:
            segs = segment_boxes(img, warm_boxes, save_dir=None)
            crops = [crop_masked_part(img, (b.bbox_x, b.bbox_y, b.bbox_w, b.bbox_h), m) for b, (m, _p) in zip(warm_boxes, segs)]
            extract_embeddings([tight_crop_foreground(c) for c in crops], model_name=model_name)

    if torch.cuda.is_available():
        torch.cuda.reset_peak_memory_stats()
    rows: list[dict[str, Any]] = []
    timings: dict[str, list[float]] = {k: [] for k in ("locate_ms", "segment_ms", "embed_ms", "classify_ms", "total_ms")}

    for item in scene_tests:
        gt_all = load_frame_gt(data_dir, int(item["scene_id"]), int(item["frame_id"]))
        gt_boxes = [e["bbox"] for e in gt_all if e["visib_fract"] > 0.1 and e["bbox"][2] > 0 and e["bbox"][3] > 0]
        expected_counts = {int(k): int(v) for k, v in item["expected_class_counts"].items()}
        has_unseen = any(int(oid) in unseen_set for oid in item["gt_obj_counts"])
        gt_result = "mismatch" if has_unseen else "match"

        with Image.open(data_dir / str(item["file_path"])) as im:
            img = im.convert("RGB")

        _sync_cuda()
        t_start = time.perf_counter()
        boxes = safe_locate_all(img, sel_prompts, sel_thr)
        _sync_cuda()
        t_loc = time.perf_counter()

        segs = segment_boxes(img, boxes, save_dir=None) if boxes else []
        _sync_cuda()
        t_seg = time.perf_counter()

        crops = [crop_masked_part(img, (b.bbox_x, b.bbox_y, b.bbox_w, b.bbox_h), m) for b, (m, _p) in zip(boxes, segs)]
        vecs = extract_embeddings([tight_crop_foreground(c) for c in crops], model_name=model_name) if crops else np.zeros((0, 384), dtype=np.float32)
        _sync_cuda()
        t_emb = time.perf_counter()

        det_preds: list[dict[str, Any]] = []
        for idx in range(len(boxes)):
            dec, cid, _sim = decide_class_1nn(vecs[idx], class_samples, thresholds, grace=DEFAULT_GRACE_MARGIN)
            det_preds.append({"decision": dec, "class_id": cid})
        pred_result = compare_with_expected(det_preds, expected_counts) if det_preds else "mismatch"
        t_cls = time.perf_counter()

        timings["locate_ms"].append((t_loc - t_start) * 1000)
        timings["segment_ms"].append((t_seg - t_loc) * 1000)
        timings["embed_ms"].append((t_emb - t_seg) * 1000)
        timings["classify_ms"].append((t_cls - t_emb) * 1000)
        timings["total_ms"].append((t_cls - t_start) * 1000)

        found_counts = {cid: sum(d["decision"] == "known" and d["class_id"] == cid for d in det_preds)
                        for cid in set(expected_counts) | {d["class_id"] for d in det_preds if d["class_id"] is not None}}
        tp, fp = greedy_match(boxes, gt_boxes)
        rows.append(
            {
                "scene_id": item["scene_id"], "frame_id": item["frame_id"],
                "count_deltas": {str(cid): found_counts[cid] - expected_counts.get(cid, 0) for cid in found_counts},
                "confirmed_at": None, "confirmed_counts": None,
                "split": item["split"],
                "tp": tp,
                "gt": len(gt_boxes),
                "fp": fp,
                "gt_result": gt_result,
                "pred_result": pred_result,
                "wo_correct": pred_result == gt_result,
            }
        )

    latency_summary = {
        k: {"mean_ms": round(float(np.mean(v)), 3), "p95_ms": round(float(np.percentile(v, 95)), 3)}
        for k, v in timings.items()
    }
    pipeline_vram = {"current": get_gpu_memory_mib(),
                     "peak_allocated_mib": torch.cuda.max_memory_allocated() / 2**20 if torch.cuda.is_available() else 0.0}
    example_res = _eval_example_frames(data_dir, scene_tests, model_name)
    out = {
        "model_name": model_name,
        "tune_prompt_sweep": tune_res,
        "selected_config": {"detector": "owlv2", "prompts": list(sel_prompts), "threshold": sel_thr,
                            "containment_thr": None, "drop_group_boxes": True, "max_area_ratio": 0.5},
        "pipeline_splits": {s or "all": aggregate_split(rows, s) for s in ("tune", "report", None)},
        "example_guided": example_res,
        "stage_latency_ms": latency_summary,
        "e7_count_differences": rows,
        "e8_resources": {"detector": "owlv2", "vram": pipeline_vram, "stage_latency_ms": latency_summary},
        "e5_methods": compare_detectors(data_dir, scene_tests),
    }
    log_event(
        "eval.vision.scene_summary",
        {"frames": len(scene_tests), "selected": out["selected_config"]},
        {
            "report_recall": out["pipeline_splits"]["report"]["localization_recall"],
            "report_wo_acc": out["pipeline_splits"]["report"]["work_order_accuracy"],
            "total_p95_ms": latency_summary["total_ms"]["p95_ms"],
        },
        0,
    )
    return out
