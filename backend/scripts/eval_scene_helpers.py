"""SPEC 9.3 場景評測輔助函式：標註讀取、IoU 配對、調整用場景掃描與分區統計。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from PIL import Image

from app.applog import log_event
from app.errors import ERR_NO_PARTS_FOUND, AppError
from app.vision.locate import (
    DEFAULT_CONTAINMENT_THRESHOLD,
    DEFAULT_NMS_IOU,
    DEFAULT_TEXT_PROMPTS,
    LocatedBox,
    locate_all,
    locate_by_examples,
)


def box_iou_xywh(a: tuple[int, int, int, int], b: tuple[int, int, int, int]) -> float:
    ax1, ay1, aw, ah = a
    bx1, by1, bw, bh = b
    ix1, iy1 = max(ax1, bx1), max(ay1, by1)
    ix2, iy2 = min(ax1 + aw, bx1 + bw), min(ay1 + ah, by1 + bh)
    inter = max(0, ix2 - ix1) * max(0, iy2 - iy1)
    union = aw * ah + bw * bh - inter
    return float(inter / union) if union > 0 else 0.0


def greedy_match(
    pred_boxes: list[LocatedBox],
    gt_boxes: list[tuple[int, int, int, int]],
    iou_thr: float = 0.5,
) -> tuple[int, int]:
    """回傳 (配對成功數 tp, 多找數 fp)。"""
    used: set[int] = set()
    tp = 0
    for pb in pred_boxes:
        p_xywh = (pb.bbox_x, pb.bbox_y, pb.bbox_w, pb.bbox_h)
        best_j = -1
        best_iou = iou_thr
        for j, gb in enumerate(gt_boxes):
            if j in used:
                continue
            iou = box_iou_xywh(p_xywh, gb)
            if iou >= best_iou:
                best_iou = iou
                best_j = j
        if best_j >= 0:
            used.add(best_j)
            tp += 1
    fp = len(pred_boxes) - tp
    return tp, fp


def load_frame_gt(data_dir: Path, scene_id: int, frame_id: int) -> list[dict[str, Any]]:
    scene_dir = data_dir / "tless" / "test_primesense" / f"{scene_id:06d}"
    gt_list = json.loads((scene_dir / "scene_gt.json").read_text(encoding="utf-8"))[str(frame_id)]
    info_list = json.loads((scene_dir / "scene_gt_info.json").read_text(encoding="utf-8"))[str(frame_id)]
    entries: list[dict[str, Any]] = []
    for gt, info in zip(gt_list, info_list):
        bbox = info.get("bbox_visib") or info.get("bbox_obj")
        entries.append(
            {
                "obj_id": int(gt["obj_id"]),
                "bbox": (int(bbox[0]), int(bbox[1]), int(bbox[2]), int(bbox[3])),
                "visib_fract": float(info.get("visib_fract", 0.0)),
            }
        )
    return entries


def safe_locate_all(img: Image.Image, prompts: tuple[str, ...], thr: float) -> list[LocatedBox]:
    try:
        boxes, _ = locate_all(
            img,
            prompts=prompts,
            threshold=thr,
            nms_iou=DEFAULT_NMS_IOU,
            fallback_single_dark_bg=False,
        )
        return boxes
    except AppError as exc:
        if exc.code == ERR_NO_PARTS_FOUND.code:
            return []
        raise


def safe_locate_examples(img: Image.Image, q_imgs: list[Image.Image], thr: float) -> list[LocatedBox]:
    try:
        boxes, _ = locate_by_examples(
            img,
            q_imgs,
            threshold=thr,
            nms_iou=DEFAULT_NMS_IOU,
            containment_thr=DEFAULT_CONTAINMENT_THRESHOLD,
        )
        return boxes
    except AppError as exc:
        if exc.code == ERR_NO_PARTS_FOUND.code:
            return []
        raise


def tune_locate_prompts(data_dir: Path, tune_frames: list[dict[str, Any]]) -> dict[str, Any]:
    """只在 5 個調整用場景上比較通用提示詞與分數門檻。"""
    candidates = [
        ("default_0.24", DEFAULT_TEXT_PROMPTS, 0.24),
        ("default_0.20", DEFAULT_TEXT_PROMPTS, 0.20),
        ("default_0.28", DEFAULT_TEXT_PROMPTS, 0.28),
        ("default_0.15", DEFAULT_TEXT_PROMPTS, 0.15),
        ("industrial_0.05", ("a metallic part", "an industrial component", "an object"), 0.05),
    ]
    trials: list[dict[str, Any]] = []
    for tag, prompts, thr in candidates:
        tp_sum, gt_sum, fp_sum = 0, 0, 0
        for item in tune_frames:
            gt_all = load_frame_gt(data_dir, int(item["scene_id"]), int(item["frame_id"]))
            gt_boxes = [e["bbox"] for e in gt_all if e["visib_fract"] > 0.1 and e["bbox"][2] > 0 and e["bbox"][3] > 0]
            with Image.open(data_dir / str(item["file_path"])) as im:
                boxes = safe_locate_all(im.convert("RGB"), prompts, thr)
            tp, fp = greedy_match(boxes, gt_boxes)
            tp_sum += tp
            fp_sum += fp
            gt_sum += len(gt_boxes)
        recall = tp_sum / max(1, gt_sum)
        prec = tp_sum / max(1, tp_sum + fp_sum)
        f1 = (2 * prec * recall / (prec + recall)) if (prec + recall) > 0 else 0.0
        trials.append(
            {
                "tag": tag,
                "prompts": list(prompts),
                "threshold": thr,
                "tp": tp_sum,
                "gt": gt_sum,
                "fp": fp_sum,
                "recall": round(recall, 6),
                "precision": round(prec, 6),
                "mean_fp_per_image": round(fp_sum / max(1, len(tune_frames)), 4),
                "f1": round(f1, 6),
            }
        )
    best = max(trials, key=lambda r: r["f1"])
    log_event("eval.vision.tune_locate", {"frames": len(tune_frames)}, {"best": best["tag"], "f1": best["f1"]}, 0)
    return {"trials": trials, "selected": best}


def aggregate_split(rows: list[dict[str, Any]], split: str | None) -> dict[str, Any]:
    sub = [r for r in rows if split is None or r["split"] == split]
    n = max(1, len(sub))
    tp = sum(r["tp"] for r in sub)
    gt = sum(r["gt"] for r in sub)
    fp = sum(r["fp"] for r in sub)
    wo_ok = sum(int(r["wo_correct"]) for r in sub)
    return {
        "frames": len(sub),
        "gt_parts": gt,
        "tp_parts": tp,
        "fp_parts": fp,
        "localization_recall": round(tp / max(1, gt), 6),
        "localization_precision": round(tp / max(1, tp + fp), 6),
        "mean_fp_per_image": round(fp / n, 4),
        "work_order_correct": wo_ok,
        "work_order_accuracy": round(wo_ok / n, 6),
        "pred_result_counts": {k: sum(1 for r in sub if r["pred_result"] == k) for k in ("match", "mismatch", "undetermined")},
    }
