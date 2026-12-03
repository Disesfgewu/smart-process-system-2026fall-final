"""零件定位模組：三種找法、NMS 與包含抑制（SPEC 5.1、6.3，純推論）。"""

from __future__ import annotations

import time
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np
import torch
from PIL import Image
from torchvision.ops import nms

from app.applog import log_event
from app.errors import ERR_EXAMPLE_BOX_TOO_SMALL, ERR_IMAGE_TOO_LARGE, ERR_NO_PARTS_FOUND, AppError
from app.vision.foreground import single_dark_foreground
from app.vision.registry import get_device, get_owlvit, get_owlv2

MAX_IMAGE_LONG_EDGE = 2000
MIN_EXAMPLE_BOX_SIDE = 16
DEFAULT_TEXT_PROMPTS: tuple[str, ...] = ("an object", "a part", "a component")
DEFAULT_SCORE_THRESHOLD = 0.24
DEFAULT_NMS_IOU = 0.5
DEFAULT_CONTAINMENT_THRESHOLD = 0.8
DEFAULT_EXAMPLE_SCORE_THRESHOLD = 0.6
MAX_EXAMPLE_BOX_AREA_RATIO = 0.85

@dataclass(frozen=True)
class LocatedBox:
    bbox_x: int
    bbox_y: int
    bbox_w: int
    bbox_h: int
    score: float
    label: str = ""

    @property
    def xyxy(self) -> tuple[int, int, int, int]:
        return (self.bbox_x, self.bbox_y, self.bbox_x + self.bbox_w, self.bbox_y + self.bbox_h)

def prepare_image(
    image: Image.Image,
    allow_downscale: bool = False,
    max_edge: int = MAX_IMAGE_LONG_EDGE,
) -> tuple[Image.Image, float]:
    """檢查照片尺寸；長邊超過上限時依參數決定回錯或等比例縮小。"""
    rgb = image.convert("RGB")
    w, h = rgb.size
    long_edge = max(w, h)
    if long_edge <= max_edge:
        return rgb, 1.0

    if not allow_downscale:
        raise AppError(
            ERR_IMAGE_TOO_LARGE.code,
            ERR_IMAGE_TOO_LARGE.message,
            ERR_IMAGE_TOO_LARGE.hint,
            ERR_IMAGE_TOO_LARGE.status_code,
        )

    scale = max_edge / float(long_edge)
    new_w = max(1, int(round(w * scale)))
    new_h = max(1, int(round(h * scale)))
    resized = rgb.resize((new_w, new_h), Image.Resampling.LANCZOS)
    return resized, scale

def crop_example_box(image: Image.Image, bbox: tuple[int, int, int, int]) -> Image.Image:
    """裁切使用者框選的範例區域；過小時拋出 ERR_EXAMPLE_BOX_TOO_SMALL。"""
    rgb = image.convert("RGB")
    img_w, img_h = rgb.size
    x, y, w, h = bbox
    x1 = max(0, min(img_w, int(x)))
    y1 = max(0, min(img_h, int(y)))
    x2 = max(x1, min(img_w, int(x + w)))
    y2 = max(y1, min(img_h, int(y + h)))
    crop_w = x2 - x1
    crop_h = y2 - y1
    if crop_w < MIN_EXAMPLE_BOX_SIDE or crop_h < MIN_EXAMPLE_BOX_SIDE:
        raise AppError(
            ERR_EXAMPLE_BOX_TOO_SMALL.code,
            ERR_EXAMPLE_BOX_TOO_SMALL.message,
            ERR_EXAMPLE_BOX_TOO_SMALL.hint,
            ERR_EXAMPLE_BOX_TOO_SMALL.status_code,
        )
    return rgb.crop((x1, y1, x2, y2))

def apply_nms_and_containment(
    boxes_xyxy: np.ndarray,
    scores: np.ndarray,
    labels: list[str],
    img_w: int,
    img_h: int,
    nms_iou: float = DEFAULT_NMS_IOU,
    containment_thr: float | None = DEFAULT_CONTAINMENT_THRESHOLD,
    drop_parent_wrappers: bool = False,
    drop_group_boxes: bool = False,
    max_area_ratio: float | None = None,
) -> list[LocatedBox]:
    """執行 NMS 與包含抑制，可選擇一併移除包住高分框的低分母框。"""
    if len(scores) == 0:
        return []

    boxes_xyxy = np.asarray(boxes_xyxy).copy()
    areas = np.maximum(0, boxes_xyxy[:, 2] - boxes_xyxy[:, 0]) * np.maximum(0, boxes_xyxy[:, 3] - boxes_xyxy[:, 1])
    valid = (areas > 0) & ((areas < max_area_ratio * img_w * img_h) if max_area_ratio is not None else True)
    indices = np.flatnonzero(valid)
    if not len(indices):
        return []
    boxes_t = torch.as_tensor(boxes_xyxy[indices], dtype=torch.float32)
    scores_t = torch.as_tensor(scores[indices], dtype=torch.float32)
    keep_idx = indices[nms(boxes_t, scores_t, nms_iou).cpu().numpy()].tolist()
    keep_idx.sort(key=lambda idx: float(scores[idx]), reverse=True)

    kept_indices: list[int] = []
    for idx in keep_idx:
        bx1, by1, bx2, by2 = boxes_xyxy[idx]
        b_area = max(0.0, float(bx2 - bx1)) * max(0.0, float(by2 - by1))
        if b_area <= 0.0:
            continue
        contained = False
        for k in kept_indices:
            kx1, ky1, kx2, ky2 = boxes_xyxy[k]
            ix1 = max(float(bx1), float(kx1))
            iy1 = max(float(by1), float(ky1))
            ix2 = min(float(bx2), float(kx2))
            iy2 = min(float(by2), float(ky2))
            inter = max(0.0, ix2 - ix1) * max(0.0, iy2 - iy1)
            if containment_thr is not None and inter / b_area >= containment_thr:
                contained = True
                break
            if drop_parent_wrappers:
                k_area = max(0.0, float(kx2 - kx1)) * max(0.0, float(ky2 - ky1))
                if k_area > 0.0 and b_area > k_area and inter / k_area >= (containment_thr if containment_thr is not None else 0.8):
                    contained = True
                    break
        if not contained:
            kept_indices.append(idx)

    if drop_group_boxes:
        def inside(k: int, x: int) -> float:
            a, b = boxes_xyxy[k], boxes_xyxy[x]
            inter = np.maximum(0, np.minimum(a[2:], b[2:]) - np.maximum(a[:2], b[:2])).prod()
            return float(inter / max(1e-6, areas[k]))
        kept_indices = [x for x in kept_indices if sum(k != x and inside(k, x) >= 0.8 for k in kept_indices) < 2]

    results: list[LocatedBox] = []
    for idx in kept_indices:
        x1, y1, x2, y2 = boxes_xyxy[idx]
        cx1 = max(0, min(img_w, int(round(float(x1)))))
        cy1 = max(0, min(img_h, int(round(float(y1)))))
        cx2 = max(0, min(img_w, int(round(float(x2)))))
        cy2 = max(0, min(img_h, int(round(float(y2)))))
        w, h = cx2 - cx1, cy2 - cy1
        if w < 1 or h < 1:
            continue
        lbl = labels[idx] if idx < len(labels) else ""
        results.append(LocatedBox(cx1, cy1, w, h, round(float(scores[idx]), 6), lbl))
    return results

def locate_all(
    image: Image.Image,
    prompts: Sequence[str] = DEFAULT_TEXT_PROMPTS,
    threshold: float = DEFAULT_SCORE_THRESHOLD,
    nms_iou: float = DEFAULT_NMS_IOU,
    containment_thr: float | None = None,
    allow_downscale: bool = False,
    detector: str = "owlv2",
    drop_group_boxes: bool = True,
    max_area_ratio: float | None = 0.5,
    fallback_single_dark_bg: bool = True,
) -> tuple[list[LocatedBox], Image.Image]:
    """模式一（找全部）：以通用英文詞查詢 OWLv2（可選 OWL-ViT） 找出場景中的所有零件框。"""
    proc_img, scale = prepare_image(image, allow_downscale=allow_downscale)
    w, h = proc_img.size
    prompt_list = list(prompts)
    t0 = time.perf_counter()
    if detector not in ("owlv2", "owlvit"):
        raise ValueError(f"不支援的定位模型: {detector}")
    processor, model = get_owlv2() if detector == "owlv2" else get_owlvit()
    device = get_device()

    inputs = processor(text=[prompt_list], images=proc_img, return_tensors="pt")
    inputs = {k: v.to(device) for k, v in inputs.items()}
    with torch.inference_mode():
        outputs = model(**inputs)
        side = max(w, h)
        target_sizes = torch.tensor([[side, side]] if detector == "owlv2" else [[h, w]], device=device)
        processed = processor.post_process_object_detection(
            outputs=outputs, threshold=threshold, target_sizes=target_sizes
        )[0]
    if torch.cuda.is_available():
        torch.cuda.synchronize()

    boxes_np = processed["boxes"].detach().cpu().numpy().copy()
    boxes_np[:, [0, 2]] = boxes_np[:, [0, 2]].clip(0, w)
    boxes_np[:, [1, 3]] = boxes_np[:, [1, 3]].clip(0, h)
    scores_np = processed["scores"].detach().cpu().numpy()
    label_ids = processed["labels"].detach().cpu().tolist()
    labels = [prompt_list[i] if 0 <= i < len(prompt_list) else "" for i in label_ids]
    located = apply_nms_and_containment(
        boxes_np, scores_np, labels, w, h, nms_iou=nms_iou, containment_thr=containment_thr,
        drop_group_boxes=drop_group_boxes, max_area_ratio=max_area_ratio,
    )
    fallback_used = False
    if not located and fallback_single_dark_bg:
        foreground = single_dark_foreground(proc_img, image.size)
        if foreground is not None:
            score = max(float(scores_np.max()) if len(scores_np) else 0.0, float(threshold))
            located = [LocatedBox(*foreground, score, "single_part_foreground")]
            proc_img, fallback_used = image.convert("RGB"), True
    elapsed_ms = (time.perf_counter() - t0) * 1000
    log_event(
        "vision.locate.all",
        {"size": (w, h), "scale": scale, "prompts": prompt_list, "threshold": threshold},
        {"raw_count": len(scores_np), "kept_count": len(located), "fallback_used": fallback_used},
        elapsed_ms,
    )
    if not located:
        raise AppError(
            ERR_NO_PARTS_FOUND.code,
            ERR_NO_PARTS_FOUND.message,
            ERR_NO_PARTS_FOUND.hint,
            ERR_NO_PARTS_FOUND.status_code,
        )
    return located, proc_img

def locate_by_examples(
    image: Image.Image,
    query_images: Sequence[Image.Image],
    threshold: float = DEFAULT_EXAMPLE_SCORE_THRESHOLD,
    nms_iou: float = DEFAULT_NMS_IOU,
    containment_thr: float = DEFAULT_CONTAINMENT_THRESHOLD,
    allow_downscale: bool = False,
) -> tuple[list[LocatedBox], Image.Image]:
    """模式二與三（找指定類別／找和範例一樣的）：OWL-ViT 範例圖查詢第一階段候選框。"""
    if not query_images:
        raise AppError(
            ERR_NO_PARTS_FOUND.code,
            ERR_NO_PARTS_FOUND.message,
            ERR_NO_PARTS_FOUND.hint,
            ERR_NO_PARTS_FOUND.status_code,
        )
    proc_img, scale = prepare_image(image, allow_downscale=allow_downscale)
    w, h = proc_img.size
    t0 = time.perf_counter()
    processor, model = get_owlvit()
    device = get_device()

    all_boxes: list[np.ndarray] = []
    all_scores: list[np.ndarray] = []
    target_sizes = torch.tensor([[h, w]], device=device)
    img_area = float(max(1, w * h))
    with torch.inference_mode():
        for q_img in query_images:
            inputs = processor(images=proc_img, query_images=q_img.convert("RGB"), return_tensors="pt")
            inputs = {k: v.to(device) for k, v in inputs.items()}
            outputs = model.image_guided_detection(**inputs)
            processed = processor.post_process_image_guided_detection(
                outputs=outputs, threshold=threshold, nms_threshold=nms_iou, target_sizes=target_sizes
            )[0]
            b_np = processed["boxes"].detach().cpu().numpy()
            s_np = processed["scores"].detach().cpu().numpy()
            if len(s_np) > 0:
                areas = np.maximum(0.0, b_np[:, 2] - b_np[:, 0]) * np.maximum(0.0, b_np[:, 3] - b_np[:, 1])
                valid = (areas / img_area) < MAX_EXAMPLE_BOX_AREA_RATIO
                if np.any(valid):
                    all_boxes.append(b_np[valid])
                    all_scores.append(s_np[valid])
    if torch.cuda.is_available():
        torch.cuda.synchronize()

    if all_boxes:
        cat_boxes = np.vstack(all_boxes)
        cat_scores = np.concatenate(all_scores)
        labels = ["example"] * len(cat_scores)
        located = apply_nms_and_containment(
            cat_boxes, cat_scores, labels, w, h, nms_iou=nms_iou,
            containment_thr=containment_thr, drop_parent_wrappers=True,
        )
    else:
        located = []

    elapsed_ms = (time.perf_counter() - t0) * 1000
    log_event(
        "vision.locate.examples",
        {"size": (w, h), "scale": scale, "query_count": len(query_images), "threshold": threshold},
        {"kept_count": len(located)},
        elapsed_ms,
    )
    if not located:
        raise AppError(
            ERR_NO_PARTS_FOUND.code,
            ERR_NO_PARTS_FOUND.message,
            ERR_NO_PARTS_FOUND.hint,
            ERR_NO_PARTS_FOUND.status_code,
        )
    return located, proc_img
