"""Training-free classification / open-set benchmark.

Variables: backbone, sample preprocessing (raw pad vs tight foreground crop), feature (CLS vs CLS+patch-mean),
classifier (prototype vs 1-NN), TTA (hflip). Test sets: 600 single-part images and real scene crops
(GT bbox_visib + mask_visib from the 200 eval scenes).
Usage: python cls_bench.py
"""
from __future__ import annotations

import json
import itertools
from pathlib import Path

import numpy as np
import torch
from PIL import Image
from torchvision import transforms

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data"
OUT = Path(__file__).resolve().parent / "out"
CACHE = OUT / "emb_cache"
CACHE.mkdir(parents=True, exist_ok=True)
DEV = "cuda"
MAN = json.loads((DATA / "tless/eval_manifest.json").read_text())
UNSEEN = set(MAN["all_unseen_ids"])
KNOWN = [o for o in range(1, 31) if o not in UNSEEN]
TF = transforms.Compose([transforms.Resize((224, 224), interpolation=transforms.InterpolationMode.BICUBIC),
                         transforms.ToTensor(), transforms.Normalize((0.485, 0.456, 0.406), (0.229, 0.224, 0.225))])


def pad_sq(img):
    w, h = img.size
    s = max(w, h)
    c = Image.new("RGB", (s, s), (0, 0, 0))
    c.paste(img, ((s - w) // 2, (s - h) // 2))
    return c


def tight(img, thr=25, margin=0.05):
    a = np.asarray(img).max(axis=2)
    ys, xs = np.where(a > thr)
    if len(xs) == 0:
        return img
    x1, x2, y1, y2 = xs.min(), xs.max(), ys.min(), ys.max()
    m = int(max(x2 - x1, y2 - y1) * margin)
    W, H = img.size
    return img.crop((max(0, x1 - m), max(0, y1 - m), min(W, x2 + m + 1), min(H, y2 + m + 1)))


def upper_ids(obj):
    cam = json.loads((DATA / f"tless/train_primesense/{obj:06d}/scene_camera.json").read_text())
    k = sorted((int(i) for i, v in cam.items() if v.get("mode", 0) == 0))
    return k or sorted(int(i) for i in cam)


def sample_set():
    items = []
    for o in KNOWN:
        ids = upper_ids(o)
        for i in np.linspace(0, len(ids) - 1, 24, dtype=int):
            items.append((o, f"tless/train_primesense/{o:06d}/rgb/{ids[i]:06d}.png"))
    return items


def scene_crops():
    """Real scene crops with GT visible masks (visib>=0.3, box>=24px). Returns (obj, PIL)."""
    out = []
    for f in MAN["scene_tests"]:
        d = DATA / f"tless/test_primesense/{f['scene_id']:06d}"
        g = json.loads((d / "scene_gt.json").read_text())[str(f["frame_id"])]
        inf = json.loads((d / "scene_gt_info.json").read_text())[str(f["frame_id"])]
        rgb = np.asarray(Image.open(d / f"rgb/{f['frame_id']:06d}.png").convert("RGB"))
        for k, (a, b) in enumerate(zip(g, inf)):
            x, y, w, h = b["bbox_visib"]
            if b["visib_fract"] < 0.3 or w < 24 or h < 24:
                continue
            m = np.asarray(Image.open(d / f"mask_visib/{f['frame_id']:06d}_{k:06d}.png")) > 0
            c = rgb[y:y + h, x:x + w].copy()
            c[~m[y:y + h, x:x + w]] = 0
            out.append((a["obj_id"], Image.fromarray(c), f["split"]))
    return out


_models = {}


def model(name):
    if name not in _models:
        _models.clear(); torch.cuda.empty_cache()
        _models[name] = torch.hub.load("facebookresearch/dinov2", name).to(DEV).eval()
    return _models[name]


@torch.no_grad()
def embed(name, imgs, feat, tta):
    m = model(name)
    outs = []
    for i in range(0, len(imgs), 32):
        x = torch.stack([TF(pad_sq(im)) for im in imgs[i:i + 32]]).to(DEV)
        views = [x, torch.flip(x, dims=[3])] if tta else [x]
        acc = 0
        for v in views:
            f = m.forward_features(v)
            cls = f["x_norm_clstoken"]
            e = torch.cat([cls, f["x_norm_patchtokens"].mean(1)], 1) if feat == "cls+patch" else cls
            acc = acc + torch.nn.functional.normalize(e, dim=1)
        outs.append(torch.nn.functional.normalize(acc, dim=1).cpu().numpy())
    return np.vstack(outs)


def cached(key, fn):
    p = CACHE / f"{key}.npy"
    if p.exists():
        return np.load(p)
    a = fn(); np.save(p, a); return a


def auroc(pos, neg):
    """P(score_pos > score_neg)."""
    pos, neg = np.asarray(pos), np.asarray(neg)
    allv = np.concatenate([pos, neg])
    r = allv.argsort().argsort() + 1
    return float((r[:len(pos)].sum() - len(pos) * (len(pos) + 1) / 2) / (len(pos) * len(neg)))


def tpr_at_fpr(pos, neg, fpr=0.05):
    t = np.quantile(neg, 1 - fpr)
    return float((np.asarray(pos) > t).mean())


def evaluate(S_vec, S_obj, T_vec, T_obj, clf):
    objs = np.array(KNOWN)
    if clf == "proto":
        P = np.vstack([S_vec[S_obj == o].mean(0) for o in objs])
        P /= np.linalg.norm(P, axis=1, keepdims=True)
        sims = T_vec @ P.T
    else:  # 1-NN per class = max over that class's samples
        allsim = T_vec @ S_vec.T
        sims = np.stack([allsim[:, S_obj == o].max(1) for o in objs], 1)
    order = np.sort(sims, 1)
    s1, s2 = order[:, -1], order[:, -2]
    pred = objs[sims.argmax(1)]
    known = np.isin(T_obj, objs)
    acc = float((pred[known] == T_obj[known]).mean())
    # open-set: higher novelty score = more likely unseen
    nov_s1, nov_margin = -s1, -(s1 - s2)
    return {"acc": round(acc, 4),
            "auroc_s1": round(auroc(nov_s1[~known], nov_s1[known]), 4),
            "auroc_margin": round(auroc(nov_margin[~known], nov_margin[known]), 4),
            "unseen_tpr@5fpr_s1": round(tpr_at_fpr(nov_s1[~known], nov_s1[known]), 4),
            "unseen_tpr@5fpr_margin": round(tpr_at_fpr(nov_margin[~known], nov_margin[known]), 4)}


def main():
    samples = sample_set()
    S_obj = np.array([o for o, _ in samples])
    S_raw = [Image.open(DATA / p).convert("RGB") for _, p in samples]
    single = MAN["single_tests"]
    X_obj = np.array([t["obj_id"] for t in single])
    X_raw = [Image.open(DATA / t["file_path"]).convert("RGB") for t in single]
    sc = scene_crops()
    C_obj = np.array([o for o, _, _ in sc])
    C_img = [im for _, im, _ in sc]
    print("samples", len(S_raw), "single", len(X_raw), "scene crops", len(C_img), "unseen crops", int(np.isin(C_obj, list(UNSEEN)).sum()), flush=True)
    rows = []
    for name, prep, feat, tta in itertools.product(
            ["dinov2_vits14", "dinov2_vitb14", "dinov2_vitl14", "dinov2_vitb14_reg"],
            ["raw", "tight"], ["cls", "cls+patch"], [False, True]):
        k = f"{name}_{prep}_{feat.replace('+', '')}_{int(tta)}"
        f = (lambda ims: [tight(i) for i in ims]) if prep == "tight" else (lambda ims: ims)
        S = cached("S_" + k, lambda: embed(name, f(S_raw), feat, tta))
        X = cached("X_" + k, lambda: embed(name, f(X_raw), feat, tta))
        C = cached("C_" + f"{name}_{feat.replace('+', '')}_{int(tta)}", lambda: embed(name, C_img, feat, tta))
        for clf in ("proto", "1nn"):
            r = {"model": name, "prep": prep, "feat": feat, "tta": tta, "clf": clf,
                 "single": evaluate(S, S_obj, X, X_obj, clf), "scene": evaluate(S, S_obj, C, C_obj, clf)}
            rows.append(r)
            print(json.dumps(r, ensure_ascii=False), flush=True)
    (OUT / "cls_scores.json").write_text(json.dumps(rows, indent=1))


if __name__ == "__main__":
    main()
