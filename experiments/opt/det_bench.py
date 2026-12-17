"""Training-free detector benchmark on the 200 T-LESS eval scenes.

Dumps raw (low-threshold) detections per method to experiments/opt/out/det_<method>.json.
Usage: python det_bench.py <method> [<method> ...]
Methods: owlvit, owlv2, gdino, sam_amg, owlvit_tile
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import numpy as np
import torch
from PIL import Image
from torchvision.ops import nms

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data"
OUT = Path(__file__).resolve().parent / "out"
OUT.mkdir(exist_ok=True)
DEV = "cuda"
PROMPTS = ["an object", "a part", "a component"]


def frames():
    m = json.loads((DATA / "tless/eval_manifest.json").read_text())
    return m["scene_tests"]


def _nms(boxes_xyxy, scores, iou=0.5, keep_max=100):
    if len(boxes_xyxy) == 0:
        return []
    b = torch.as_tensor(np.asarray(boxes_xyxy), dtype=torch.float32)
    s = torch.as_tensor(np.asarray(scores), dtype=torch.float32)
    keep = nms(b, s, iou)[:keep_max].tolist()
    return [(*[float(v) for v in b[i].tolist()], float(s[i])) for i in keep]


class OwlText:
    def __init__(self, v2=False):
        from transformers import (Owlv2ForObjectDetection, Owlv2Processor,
                                  OwlViTForObjectDetection, OwlViTProcessor)
        name = "google/owlv2-base-patch16-ensemble" if v2 else "google/owlvit-base-patch32"
        P, M = (Owlv2Processor, Owlv2ForObjectDetection) if v2 else (OwlViTProcessor, OwlViTForObjectDetection)
        self.v2 = v2
        self.proc = P.from_pretrained(name)
        self.model = M.from_pretrained(name).to(DEV).eval()

    @torch.no_grad()
    def __call__(self, img, offset=(0, 0)):
        w, h = img.size
        inp = self.proc(text=[PROMPTS], images=img, return_tensors="pt").to(DEV)
        out = self.model(**inp)
        side = max(w, h) if self.v2 else None  # owlv2 pads to square
        ts = torch.tensor([[side, side]] if self.v2 else [[h, w]], device=DEV)
        r = self.proc.post_process_object_detection(out, threshold=0.01, target_sizes=ts)[0]
        bx = r["boxes"].clamp(min=0).cpu().numpy()
        bx[:, [0, 2]] = bx[:, [0, 2]].clip(0, w) + offset[0]
        bx[:, [1, 3]] = bx[:, [1, 3]].clip(0, h) + offset[1]
        return bx.tolist(), r["scores"].cpu().numpy().tolist()

    def detect(self, img):
        b, s = self(img)
        return _nms(b, s)


class OwlTile(OwlText):
    """Full image + 2x2 overlapping tiles (each tile upsampled by the processor)."""

    def detect(self, img):
        w, h = img.size
        B, S = self(img)
        tw, th = int(w * 0.6), int(h * 0.6)
        for x0 in (0, w - tw):
            for y0 in (0, h - th):
                b, s = self(img.crop((x0, y0, x0 + tw, y0 + th)), offset=(x0, y0))
                B += b
                S += s
        return _nms(B, S)


class GDino:
    def __init__(self):
        from transformers import AutoModelForZeroShotObjectDetection, AutoProcessor
        name = "IDEA-Research/grounding-dino-tiny"
        self.proc = AutoProcessor.from_pretrained(name)
        self.model = AutoModelForZeroShotObjectDetection.from_pretrained(name).to(DEV).eval()

    @torch.no_grad()
    def detect(self, img):
        w, h = img.size
        inp = self.proc(images=img, text="object. part. component.", return_tensors="pt").to(DEV)
        out = self.model(**inp)
        r = self.proc.post_process_grounded_object_detection(
            out, inp.input_ids, box_threshold=0.05, text_threshold=0.0, target_sizes=[(h, w)])[0]
        return _nms(r["boxes"].cpu().numpy().tolist(), r["scores"].cpu().numpy().tolist())


class SamAMG:
    def __init__(self):
        from mobile_sam import SamAutomaticMaskGenerator, sam_model_registry
        sam = sam_model_registry["vit_t"](checkpoint=str(DATA / "models/mobile_sam.pt")).to(DEV).eval()
        self.gen = SamAutomaticMaskGenerator(sam, points_per_side=32, pred_iou_thresh=0.7,
                                             stability_score_thresh=0.85, min_mask_region_area=200)

    def detect(self, img):
        arr = np.asarray(img)
        H, W = arr.shape[:2]
        B, S = [], []
        for m in self.gen.generate(arr):
            x, y, bw, bh = m["bbox"]
            if bw * bh > 0.25 * W * H or bw < 12 or bh < 12:
                continue
            B.append([x, y, x + bw, y + bh])
            S.append(float(m["predicted_iou"]) * float(m["stability_score"]))
        return _nms(B, S)


FACTORY = {"owlvit": lambda: OwlText(False), "owlv2": lambda: OwlText(True), "gdino": GDino,
           "sam_amg": SamAMG, "owlvit_tile": lambda: OwlTile(False), "owlv2_tile": lambda: OwlTile(True)}


def run(method):
    det = FACTORY[method]()
    res, times = {}, []
    for i, f in enumerate(frames()):
        with Image.open(DATA / f["file_path"]) as im:
            img = im.convert("RGB")
        torch.cuda.synchronize(); t = time.perf_counter()
        res[f"{f['scene_id']}/{f['frame_id']}"] = det.detect(img)
        torch.cuda.synchronize(); times.append((time.perf_counter() - t) * 1000)
        if i % 50 == 0:
            print(method, i, flush=True)
    vram = torch.cuda.max_memory_allocated() / 2**20
    (OUT / f"det_{method}.json").write_text(json.dumps(
        {"method": method, "mean_ms": float(np.mean(times[3:])), "p95_ms": float(np.percentile(times[3:], 95)),
         "peak_vram_mib": vram, "dets": res}))
    print(method, "done", np.mean(times[3:]), vram)
    del det
    torch.cuda.empty_cache()


if __name__ == "__main__":
    for m in sys.argv[1:]:
        run(m)
