"""Score dumped detections: threshold chosen on tune split (best F1), reported on report split.

Also tries containment suppression (project rule) and the reverse 'group-box' rule.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data"
OUT = Path(__file__).resolve().parent / "out"
_gt_cache: dict = {}


def gt(scene, frame):
    if scene not in _gt_cache:
        d = DATA / f"tless/test_primesense/{scene:06d}"
        _gt_cache[scene] = (json.loads((d / "scene_gt.json").read_text()), json.loads((d / "scene_gt_info.json").read_text()))
    g, info = _gt_cache[scene]
    out = []
    for a, b in zip(g[str(frame)], info[str(frame)]):
        bb = b.get("bbox_visib") or b["bbox_obj"]
        if b.get("visib_fract", 0) > 0.1 and bb[2] > 0 and bb[3] > 0:
            out.append({"obj": a["obj_id"], "box": (bb[0], bb[1], bb[0] + bb[2], bb[1] + bb[3]), "vis": b["visib_fract"]})
    return out


def iou(a, b):
    ix = max(0, min(a[2], b[2]) - max(a[0], b[0])); iy = max(0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    u = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / u if u > 0 else 0


def area(a):
    return max(0, a[2] - a[0]) * max(0, a[3] - a[1])


def inside(small, big):
    ix = max(0, min(small[2], big[2]) - max(small[0], big[0])); iy = max(0, min(small[3], big[3]) - max(small[1], big[1]))
    return ix * iy / max(1e-6, area(small))


def postproc(dets, thr, contain=False, group=False, img_area=720 * 540):
    d = sorted([x for x in dets if x[4] >= thr and area(x) < 0.5 * img_area], key=lambda x: -x[4])
    keep = []
    for x in d:
        if contain and any(inside(x, k) >= 0.8 for k in keep):
            continue
        keep.append(x)
    if group:  # drop a box that wholly contains >=2 other kept boxes (group box)
        keep = [x for x in keep if sum(1 for k in keep if k is not x and inside(k, x) >= 0.8) < 2]
    return keep


def match(preds, gts):
    used, tp, tp_vis = set(), 0, 0
    for p in preds:
        best, bj = 0.5, -1
        for j, g in enumerate(gts):
            if j not in used:
                v = iou(p, g["box"])
                if v >= best:
                    best, bj = v, j
        if bj >= 0:
            used.add(bj); tp += 1; tp_vis += gts[bj]["vis"] >= 0.5
    return tp, len(preds) - tp, tp_vis, used


def evaluate(d, split, thr, contain, group, keys):
    TP = FP = G = TPV = GV = 0
    for f in keys[split]:
        g = gt(*f)
        p = postproc(d["dets"][f"{f[0]}/{f[1]}"], thr, contain, group)
        tp, fp, tpv, _ = match(p, g)
        TP += tp; FP += fp; G += len(g); TPV += tpv; GV += sum(x["vis"] >= 0.5 for x in g)
    r, pr = TP / max(1, G), TP / max(1, TP + FP)
    return {"recall": r, "precision": pr, "f1": 2 * r * pr / max(1e-9, r + pr), "recall_vis50": TPV / max(1, GV),
            "fp_per_img": FP / len(keys[split])}


def main(methods):
    man = json.loads((DATA / "tless/eval_manifest.json").read_text())
    keys = {"tune": [], "report": []}
    for f in man["scene_tests"]:
        keys[f["split"]].append((f["scene_id"], f["frame_id"]))
    rows = []
    for m in methods:
        d = json.loads((OUT / f"det_{m}.json").read_text())
        for contain, group in ((False, False), (False, True), (True, False), (True, True)):
            best = max((evaluate(d, "tune", t / 100, contain, group, keys) | {"thr": t / 100}
                        for t in range(1, 96)), key=lambda r: r["f1"])
            rep = evaluate(d, "report", best["thr"], contain, group, keys)
            rows.append({"method": m, "contain": contain, "group": group, "thr": best["thr"],
                         "tune_f1": round(best["f1"], 4), **{k: round(v, 4) for k, v in rep.items()},
                         "mean_ms": round(d["mean_ms"], 1), "vram": round(d["peak_vram_mib"])})
    for r in rows:
        print(r)
    (OUT / "det_scores.json").write_text(json.dumps(rows, indent=1))


if __name__ == "__main__":
    main(sys.argv[1:])
