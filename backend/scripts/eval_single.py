"""SPEC 9.3 單一零件影像評測：少樣本分類、監督式基準線、相似檢索與新類別發現。"""

from __future__ import annotations

import time
from collections import defaultdict
from pathlib import Path
from typing import Any

import numpy as np
import torch
import torchvision.transforms as tv_transforms
from PIL import Image
from sqlalchemy import select
from sqlalchemy.orm import Session
from torchvision.models import ResNet50_Weights, resnet50

from app.applog import log_event
from app.db.models import PartClass, SampleImage
from app.vision.classify import DEFAULT_GRACE_MARGIN, compute_class_prototype, decide_class_1nn
from app.vision.embed import extract_embeddings, l2_normalize_rows, pad_to_square, tight_crop_foreground
from app.vision.registry import get_device

_RESNET_TRANSFORM = tv_transforms.Compose(
    [
        tv_transforms.Resize((224, 224), interpolation=tv_transforms.InterpolationMode.BICUBIC),
        tv_transforms.ToTensor(),
        tv_transforms.Normalize(mean=(0.485, 0.456, 0.406), std=(0.229, 0.224, 0.225)),
    ]
)


def _load_pil_images(data_dir: Path, rel_paths: list[str]) -> list[Image.Image]:
    imgs: list[Image.Image] = []
    for rel in rel_paths:
        with Image.open(data_dir / rel) as im:
            imgs.append(tight_crop_foreground(im.convert("RGB"), thr=25, margin=0.05))
    return imgs


def _extract_resnet50_embeddings(images: list[Image.Image], batch_size: int = 32) -> np.ndarray:
    """以 ImageNet 監督式預訓練 ResNet-50 擷取 L2 正規化特徵（僅推論，不訓練）。"""
    device = get_device()
    t0 = time.perf_counter()
    model = resnet50(weights=ResNet50_Weights.DEFAULT)
    model.fc = torch.nn.Identity()
    model.eval()
    for p in model.parameters():
        p.requires_grad_(False)
    model.to(device)

    tensors = [_RESNET_TRANSFORM(pad_to_square(im)) for im in images]
    chunks: list[np.ndarray] = []
    with torch.inference_mode():
        for i in range(0, len(tensors), batch_size):
            batch = torch.stack(tensors[i : i + batch_size]).to(device)
            feats = model(batch).detach().cpu().numpy().astype(np.float32)
            chunks.append(feats)
        if torch.cuda.is_available():
            torch.cuda.synchronize()
    vecs = l2_normalize_rows(np.vstack(chunks))
    log_event(
        "eval.vision.resnet50_embed",
        {"count": len(images)},
        {"shape": vecs.shape},
        (time.perf_counter() - t0) * 1000,
    )
    del model
    if torch.cuda.is_available():
        torch.cuda.empty_cache()
    return vecs


def _eval_feature_set(
    name: str,
    sample_vecs_by_class: dict[int, np.ndarray],
    test_vecs: np.ndarray,
    single_tests: list[dict[str, Any]],
    shots: tuple[int, ...] = (1, 3, 5, 10, 24),
    grace: float = DEFAULT_GRACE_MARGIN,
) -> dict[str, Any]:
    """對同一組特徵計算 1/3/5/10/24-shot 分類、Top-1/5 相似檢索與未見零件發現率。"""
    class_ids = sorted(sample_vecs_by_class.keys())
    known_indices = [i for i, item in enumerate(single_tests) if not item["is_unseen"]]
    unseen_indices = [i for i, item in enumerate(single_tests) if item["is_unseen"]]

    # 1. 少樣本 1-NN 分類（在 480 張已知類別測試影像上）
    few_shot: dict[str, Any] = {}
    for k in shots:
        sims_by_class = []
        for cid in class_ids:
            cls_vecs = sample_vecs_by_class[cid]
            idx = np.linspace(0, len(cls_vecs) - 1, min(k, len(cls_vecs)), dtype=int)
            sims_by_class.append((test_vecs[known_indices] @ cls_vecs[idx].T).max(axis=1))
        sims = np.stack(sims_by_class, axis=1)
        preds = [class_ids[int(j)] for j in np.argmax(sims, axis=1)]
        truth = [int(single_tests[i]["class_id"]) for i in known_indices]
        correct = sum(int(p == t) for p, t in zip(preds, truth))
        few_shot[f"{k}_shot"] = {
            "correct": correct,
            "total": len(truth),
            "accuracy": round(correct / len(truth), 6),
        }

    # 2. 相似樣本檢索（Top-1 / Top-5 與測試圖同類的比例）
    all_sample_vecs: list[np.ndarray] = []
    all_sample_cids: list[int] = []
    for cid in class_ids:
        for row in sample_vecs_by_class[cid]:
            all_sample_vecs.append(row)
            all_sample_cids.append(cid)
    sample_mat = np.vstack(all_sample_vecs)
    sim_to_samples = test_vecs[known_indices] @ sample_mat.T
    top1_hits = 0
    top5_hits = 0
    for row_idx, test_idx in enumerate(known_indices):
        true_cid = int(single_tests[test_idx]["class_id"])
        ranked = np.argsort(-sim_to_samples[row_idx])[:5]
        if all_sample_cids[int(ranked[0])] == true_cid:
            top1_hits += 1
        if any(all_sample_cids[int(r)] == true_cid for r in ranked):
            top5_hits += 1

    # 3. 新類別發現：1-NN LOO 門檻及差距條件對照
    proto_tuples: list[tuple[int, np.ndarray, float]] = []
    for cid in class_ids:
        proto, thr = compute_class_prototype(sample_vecs_by_class[cid])
        proto_tuples.append((cid, proto, thr))

    thresholds = {cid: thr for cid, _, thr in proto_tuples}
    margin_results = {}
    for margin in (0.0, 0.05):
        unseen_decisions = {"known": 0, "uncertain": 0, "unseen": 0}
        known_decisions = {"known_correct": 0, "known_wrong": 0, "uncertain": 0, "unseen": 0}
        for i in unseen_indices:
            dec, _, _ = decide_class_1nn(test_vecs[i], sample_vecs_by_class, thresholds, grace, margin)
            unseen_decisions[dec] += 1
        for i in known_indices:
            dec, pcid, _ = decide_class_1nn(test_vecs[i], sample_vecs_by_class, thresholds, grace, margin)
            key = ("known_correct" if pcid == int(single_tests[i]["class_id"]) else "known_wrong") if dec == "known" else dec
            known_decisions[key] += 1
        margin_results[str(margin)] = {
            "margin_threshold": margin, "unseen_decisions": unseen_decisions, "known_decisions": known_decisions,
            "unseen_discovery_rate": round(unseen_decisions["unseen"] / max(1, len(unseen_indices)), 6),
            "known_false_unseen_rate": round(known_decisions["unseen"] / max(1, len(known_indices)), 6),
        }
    unseen_decisions = margin_results["0.0"]["unseen_decisions"]
    known_decisions = margin_results["0.0"]["known_decisions"]

    n_unseen = max(1, len(unseen_indices))
    n_known = max(1, len(known_indices))
    return {
        "model": name,
        "few_shot_accuracy": few_shot,
        "similar_retrieval": {
            "top1_same_class": top1_hits,
            "top5_same_class": top5_hits,
            "total": len(known_indices),
            "top1_rate": round(top1_hits / n_known, 6),
            "top5_rate": round(top5_hits / n_known, 6),
        },
        "new_class_discovery": {
            "margin_comparison": margin_results,
            "classifier": "1nn",
            "margin_threshold": 0.0,
            "grace": grace,
            "avg_loo_threshold": round(float(np.mean([t for _c, _p, t in proto_tuples])), 6),
            "unseen_total": len(unseen_indices),
            "unseen_decisions": unseen_decisions,
            "unseen_discovery_rate": round(unseen_decisions["unseen"] / n_unseen, 6),
            "unseen_flagged_unseen_or_uncertain_rate": round(
                (unseen_decisions["unseen"] + unseen_decisions["uncertain"]) / n_unseen, 6
            ),
            "known_total": len(known_indices),
            "known_decisions": known_decisions,
            "known_false_unseen_rate": round(known_decisions["unseen"] / n_known, 6),
        },
    }


def _benchmark_embed_latency(images: list[Image.Image], model_name: str) -> dict[str, float]:
    """暖機 5 張後量測 60 張單一影像 GPU 同步特徵擷取耗時（平均與 P95）。"""
    for img in images[:5]:
        extract_embeddings([img], model_name=model_name, batch_size=1)
    latencies: list[float] = []
    for img in images[:60]:
        if torch.cuda.is_available():
            torch.cuda.synchronize()
        t0 = time.perf_counter()
        extract_embeddings([img], model_name=model_name, batch_size=1)
        if torch.cuda.is_available():
            torch.cuda.synchronize()
        latencies.append((time.perf_counter() - t0) * 1000)
    return {
        "count": len(latencies),
        "mean_ms": round(float(np.mean(latencies)), 3),
        "p95_ms": round(float(np.percentile(latencies, 95)), 3),
    }


def run_single_eval(
    db: Session,
    data_dir: Path,
    single_tests: list[dict[str, Any]],
) -> dict[str, Any]:
    """執行 SPEC 9.3 所有單一零件項目（DINOv2 vits14 / vitb14 / 監督式 ResNet-50）。"""
    sample_rows = db.execute(
        select(SampleImage.class_id, SampleImage.file_path)
        .join(PartClass, PartClass.class_id == SampleImage.class_id)
        .where(PartClass.status == "active")
        .order_by(SampleImage.class_id, SampleImage.sample_id)
    ).all()

    class_paths: dict[int, list[str]] = defaultdict(list)
    for cid, fpath in sample_rows:
        class_paths[int(cid)].append(str(fpath))

    flat_sample_cids: list[int] = []
    flat_sample_paths: list[str] = []
    for cid in sorted(class_paths.keys()):
        for fpath in class_paths[cid]:
            flat_sample_cids.append(cid)
            flat_sample_paths.append(fpath)

    sample_imgs = _load_pil_images(data_dir, flat_sample_paths)
    test_imgs = _load_pil_images(data_dir, [str(t["file_path"]) for t in single_tests])

    results: dict[str, Any] = {
        "data_counts": {"db_samples": len(sample_imgs), "single_tests": len(test_imgs)},
        "models": {},
        "single_embed_latency": {},
    }

    for model_name in ("dinov2_vits14", "dinov2_vitb14"):
        s_vecs = extract_embeddings(sample_imgs, model_name=model_name, batch_size=32)
        t_vecs = extract_embeddings(test_imgs, model_name=model_name, batch_size=32)
        by_cls: dict[int, list[np.ndarray]] = defaultdict(list)
        for cid, vec in zip(flat_sample_cids, s_vecs):
            by_cls[cid].append(vec)
        grouped = {cid: np.vstack(vecs) for cid, vecs in by_cls.items()}
        results["models"][model_name] = _eval_feature_set(model_name, grouped, t_vecs, single_tests)
        results["single_embed_latency"][model_name] = _benchmark_embed_latency(test_imgs, model_name)

    res_s = _extract_resnet50_embeddings(sample_imgs, batch_size=32)
    res_t = _extract_resnet50_embeddings(test_imgs, batch_size=32)
    res_by_cls: dict[int, list[np.ndarray]] = defaultdict(list)
    for cid, vec in zip(flat_sample_cids, res_s):
        res_by_cls[cid].append(vec)
    res_grouped = {cid: np.vstack(vecs) for cid, vecs in res_by_cls.items()}
    results["models"]["resnet50_imagenet_supervised"] = _eval_feature_set(
        "resnet50_imagenet_supervised", res_grouped, res_t, single_tests
    )

    log_event(
        "eval.vision.single_summary",
        {"samples": len(sample_imgs), "tests": len(test_imgs)},
        {
            k: {
                "24_shot_acc": v["few_shot_accuracy"]["24_shot"]["accuracy"],
                "top1_retrieval": v["similar_retrieval"]["top1_rate"],
                "unseen_rate": v["new_class_discovery"]["unseen_discovery_rate"],
            }
            for k, v in results["models"].items()
        },
        0,
    )
    return results
