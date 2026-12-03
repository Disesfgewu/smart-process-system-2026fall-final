"""T-LESS 資料讀取、視角篩選、未見類別挑選與評測清單生成輔助模組。"""

from __future__ import annotations

import json
import random
from collections import Counter
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from app.vision.embed import extract_embeddings, l2_normalize_rows

FIXED_UNSEEN_IDS: tuple[int, ...] = (2, 8, 18, 22)
TRAIN_SAMPLES_PER_CLASS = 24
TEST_SINGLE_PER_CLASS = 20
TEST_FRAMES_PER_SCENE = 10
TUNE_SCENE_COUNT = 5
RANDOM_SEED = 42


def get_upper_hemisphere_frame_ids(obj_dir: Path) -> list[str]:
    """讀取 scene_camera.json，依幀號排序回傳上半球（mode=0）視角編號。"""
    cam_path = obj_dir / "scene_camera.json"
    cam_data: dict[str, Any] = json.loads(cam_path.read_text(encoding="utf-8"))
    keys = [k for k, v in cam_data.items() if v.get("mode", 0) == 0]
    if not keys:
        keys = list(cam_data.keys())
    keys.sort(key=lambda s: int(s))
    return keys


def evenly_spaced_pick(items: list[str], count: int) -> list[str]:
    """從已排序清單中等間隔平均選取 count 筆不重複項目。"""
    if len(items) < count:
        raise ValueError(f"可用項目僅 {len(items)} 筆，不足 {count} 筆")
    indices = np.linspace(0, len(items) - 1, count, dtype=int).tolist()
    picked = [items[i] for i in indices]
    if len(set(picked)) != count:
        raise ValueError("等間隔取樣出現重複項目")
    return picked


def frame_rel_path(sub_root: str, folder_name: str, frame_id: str) -> str:
    return f"tless/{sub_root}/{folder_name}/rgb/{int(frame_id):06d}.png"


def load_rgb_images(data_dir: Path, rel_paths: list[str]) -> list[Image.Image]:
    imgs: list[Image.Image] = []
    for rel in rel_paths:
        with Image.open(data_dir / rel) as im:
            imgs.append(im.convert("RGB"))
    return imgs


def select_two_unique_unseen(
    data_dir: Path,
    fixed_unseen: tuple[int, ...] = FIXED_UNSEEN_IDS,
    model_name: str = "dinov2_vits14",
) -> tuple[list[int], dict[int, float]]:
    """依 SPEC 11.2 計算 30 類代表特徵，選出與其他類最高相似度最低的 2 類。"""
    train_root = data_dir / "tless" / "train_primesense"
    protos: list[np.ndarray] = []
    obj_ids = list(range(1, 31))

    for obj_id in obj_ids:
        obj_dir = train_root / f"{obj_id:06d}"
        upper_ids = get_upper_hemisphere_frame_ids(obj_dir)
        sample_ids = evenly_spaced_pick(upper_ids, TRAIN_SAMPLES_PER_CLASS)
        rel_paths = [frame_rel_path("train_primesense", obj_dir.name, fid) for fid in sample_ids]
        imgs = load_rgb_images(data_dir, rel_paths)
        embs = extract_embeddings(imgs, model_name=model_name, batch_size=24)
        proto = l2_normalize_rows(embs.mean(axis=0))
        protos.append(proto)

    mat = np.vstack(protos)  # (30, 384)
    sim_matrix = mat @ mat.T
    np.fill_diagonal(sim_matrix, -1.0)

    max_sim_by_obj: dict[int, float] = {}
    for idx, obj_id in enumerate(obj_ids):
        max_sim_by_obj[obj_id] = round(float(np.max(sim_matrix[idx])), 6)

    candidates = [
        (max_sim_by_obj[oid], oid) for oid in obj_ids if oid not in set(fixed_unseen)
    ]
    candidates.sort(key=lambda pair: (pair[0], pair[1]))
    chosen_two = [candidates[0][1], candidates[1][1]]
    return chosen_two, max_sim_by_obj


def read_scene_gt_counts(scene_dir: Path, frame_id: str | None = None) -> dict[int, int]:
    gt_data = json.loads((scene_dir / "scene_gt.json").read_text(encoding="utf-8"))
    key = str(int(frame_id)) if frame_id is not None else sorted(gt_data.keys(), key=int)[0]
    anns = gt_data[key]
    counts = Counter(int(a["obj_id"]) for a in anns)
    return dict(sorted(counts.items()))


def build_eval_manifest(
    data_dir: Path,
    sample_ids_by_obj: dict[int, set[str]],
    unseen_ids: list[int],
    obj_to_class_id: dict[int, int],
    max_sim_by_obj: dict[int, float],
    seed: int = RANDOM_SEED,
) -> dict[str, Any]:
    """產生固定種子 42 之單一零件 600 張與多零件場景 200 張評測清單。"""
    tless_root = data_dir / "tless"
    train_root = tless_root / "train_primesense"
    test_root = tless_root / "test_primesense"
    unseen_set = set(unseen_ids)

    single_tests: list[dict[str, Any]] = []
    for obj_id in range(1, 31):
        obj_dir = train_root / f"{obj_id:06d}"
        upper_ids = get_upper_hemisphere_frame_ids(obj_dir)
        used = sample_ids_by_obj.get(obj_id, set())
        remaining = [fid for fid in upper_ids if fid not in used]
        picked = evenly_spaced_pick(remaining, TEST_SINGLE_PER_CLASS)
        for fid in picked:
            single_tests.append(
                {
                    "obj_id": obj_id,
                    "class_id": obj_to_class_id.get(obj_id),
                    "is_unseen": obj_id in unseen_set,
                    "frame_id": int(fid),
                    "file_path": frame_rel_path("train_primesense", obj_dir.name, fid),
                }
            )

    rng = random.Random(seed)
    tune_scenes = sorted(rng.sample(range(1, 21), TUNE_SCENE_COUNT))
    tune_set = set(tune_scenes)

    scene_tests: list[dict[str, Any]] = []
    for scene_id in range(1, 21):
        scene_dir = test_root / f"{scene_id:06d}"
        rgb_ids = [str(int(p.stem)) for p in sorted((scene_dir / "rgb").glob("*.png"))]
        picked = evenly_spaced_pick(rgb_ids, TEST_FRAMES_PER_SCENE)
        split = "tune" if scene_id in tune_set else "report"
        for fid in picked:
            gt_all = read_scene_gt_counts(scene_dir, fid)
            gt_known = {
                str(obj_to_class_id[oid]): cnt
                for oid, cnt in gt_all.items()
                if oid in obj_to_class_id
            }
            scene_tests.append(
                {
                    "scene_id": scene_id,
                    "frame_id": int(fid),
                    "split": split,
                    "file_path": frame_rel_path("test_primesense", scene_dir.name, fid),
                    "gt_obj_counts": {str(k): v for k, v in gt_all.items()},
                    "expected_class_counts": gt_known,
                }
            )

    return {
        "seed": seed,
        "fixed_unseen_ids": list(FIXED_UNSEEN_IDS),
        "all_unseen_ids": sorted(unseen_ids),
        "max_similarity_by_object": {str(k): v for k, v in sorted(max_sim_by_obj.items())},
        "tune_scenes": tune_scenes,
        "report_scenes": [s for s in range(1, 21) if s not in tune_set],
        "single_tests": single_tests,
        "scene_tests": scene_tests,
    }
