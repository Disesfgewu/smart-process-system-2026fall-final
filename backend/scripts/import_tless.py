"""匯入 T-LESS 資料集子集（24 已知類別、576 樣本與特徵、20 工單、評測清單），支援冪等重跑。"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

from sqlalchemy import select

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.applog import log_db_write, log_error, log_event, request_id_var, setup_logging
from app.config import get_settings
from app.db.models import (
    ClassPrototypeVits14,
    Dataset,
    ExpectedItem,
    ExpectedList,
    PartClass,
    SampleEmbeddingVits14,
    SampleImage,
)
from app.db.session import BUILTIN_DATASET_NAME, get_session_factory, seed_initial_data
from app.vision.classify import compute_class_prototype
from app.vision.embed import extract_embeddings, tight_crop_foreground
from app.vision.registry import get_gpu_memory_mib
from scripts.tless_helpers import (
    FIXED_UNSEEN_IDS,
    RANDOM_SEED,
    TRAIN_SAMPLES_PER_CLASS,
    build_eval_manifest,
    evenly_spaced_pick,
    frame_rel_path,
    get_upper_hemisphere_frame_ids,
    load_rgb_images,
    read_scene_gt_counts,
    select_two_unique_unseen,
)


def run_import(data_dir_override: Path | None = None) -> dict[str, object]:
    setup_logging()
    token = request_id_var.set("job-import-tless")
    t0 = time.perf_counter()

    settings = get_settings()
    data_dir = data_dir_override if data_dir_override is not None else settings.data_path
    manifest_path = data_dir / "tless" / "eval_manifest.json"
    train_root = data_dir / "tless" / "train_primesense"
    test_root = data_dir / "tless" / "test_primesense"

    db = get_session_factory()()
    try:
        log_event("job.import_tless.start", {"data_dir": str(data_dir)}, {"seed": RANDOM_SEED}, 0)

        if not train_root.is_dir() or not test_root.is_dir():
            raise FileNotFoundError(f"找不到 T-LESS 資料目錄: {train_root} 或 {test_root}")

        seed_initial_data(db)
        tless_ds_id = int(
            db.execute(select(Dataset.dataset_id).where(Dataset.name == BUILTIN_DATASET_NAME)).scalar_one()
        )

        existing_classes = (
            db.execute(
                select(PartClass)
                .where(PartClass.status == "active", PartClass.dataset_id == tless_ds_id)
                .order_by(PartClass.class_id)
            )
            .scalars()
            .all()
        )
        existing_lists = db.execute(
            select(ExpectedList).where(ExpectedList.dataset_id == tless_ds_id)
        ).scalars().all()

        if len(existing_classes) == 24 and len(existing_lists) == 20:
            if not manifest_path.exists():
                raise FileNotFoundError(f"資料庫已完成匯入，但評測清單遺失: {manifest_path}")
            sample_count = db.query(SampleImage).count()
            proto_count = db.query(ClassPrototypeVits14).count()
            elapsed_ms = (time.perf_counter() - t0) * 1000
            summary = {
                "skipped_already_imported": True,
                "classes": len(existing_classes),
                "samples": sample_count,
                "prototypes": proto_count,
                "expected_lists": len(existing_lists),
            }
            log_event("job.import_tless.done", {"idempotent": True}, summary, elapsed_ms)
            return summary

        if existing_classes or existing_lists:
            raise RuntimeError(
                f"資料庫存在不完整匯入狀態（classes={len(existing_classes)}, lists={len(existing_lists)}），停止寫入"
            )

        chosen_two, max_sim_by_obj = select_two_unique_unseen(data_dir, FIXED_UNSEEN_IDS)
        unseen_ids = sorted(list(FIXED_UNSEEN_IDS) + chosen_two)
        unseen_set = set(unseen_ids)
        known_obj_ids = [oid for oid in range(1, 31) if oid not in unseen_set]

        log_event(
            "job.import_tless.unseen_selected",
            {"fixed": list(FIXED_UNSEEN_IDS)},
            {"chosen_two": chosen_two, "all_unseen": unseen_ids},
            0,
        )

        pending_logs: list[tuple[str, object, str]] = []
        obj_to_class_id: dict[int, int] = {}
        sample_ids_by_obj: dict[int, set[str]] = {}
        samples_inserted = 0

        for obj_id in known_obj_ids:
            pc = PartClass(status="active", dataset_object_id=obj_id, dataset_id=tless_ds_id)
            db.add(pc)
            db.flush()
            obj_to_class_id[obj_id] = pc.class_id
            pending_logs.append(("part_class", pc.class_id, "insert"))

            obj_dir = train_root / f"{obj_id:06d}"
            upper_ids = get_upper_hemisphere_frame_ids(obj_dir)
            picked_ids = evenly_spaced_pick(upper_ids, TRAIN_SAMPLES_PER_CLASS)
            sample_ids_by_obj[obj_id] = set(picked_ids)

            rel_paths = [frame_rel_path("train_primesense", obj_dir.name, fid) for fid in picked_ids]
            imgs = [tight_crop_foreground(im, thr=25, margin=0.05) for im in load_rgb_images(data_dir, rel_paths)]
            embs = extract_embeddings(imgs, model_name="dinov2_vits14", batch_size=24)

            for rel, emb in zip(rel_paths, embs):
                sm = SampleImage(class_id=pc.class_id, file_path=rel, source="dataset")
                db.add(sm)
                db.flush()
                db.add(SampleEmbeddingVits14(sample_id=sm.sample_id, embedding=emb.tolist()))
                pending_logs.append(("sample_image", sm.sample_id, "insert"))
                samples_inserted += 1

            proto, threshold = compute_class_prototype(embs)
            db.add(
                ClassPrototypeVits14(
                    class_id=pc.class_id,
                    embedding=proto.tolist(),
                    threshold=threshold,
                    sample_count=len(rel_paths),
                )
            )
            pending_logs.append(("class_prototype_vits14", pc.class_id, "insert"))

        lists_inserted = 0
        items_inserted = 0
        for scene_id in range(1, 21):
            scene_dir = test_root / f"{scene_id:06d}"
            el = ExpectedList(code=f"W-{scene_id:04d}", source_scene=scene_id, dataset_id=tless_ds_id)
            db.add(el)
            db.flush()
            pending_logs.append(("expected_list", el.list_id, "insert"))
            lists_inserted += 1

            gt_counts = read_scene_gt_counts(scene_dir)
            for obj_id, qty in gt_counts.items():
                if obj_id in obj_to_class_id and qty > 0:
                    cid = obj_to_class_id[obj_id]
                    db.add(ExpectedItem(list_id=el.list_id, class_id=cid, quantity=qty))
                    pending_logs.append(("expected_item", f"{el.list_id}:{cid}", "insert"))
                    items_inserted += 1

        manifest = build_eval_manifest(
            data_dir=data_dir,
            sample_ids_by_obj=sample_ids_by_obj,
            unseen_ids=unseen_ids,
            obj_to_class_id=obj_to_class_id,
            max_sim_by_obj=max_sim_by_obj,
            seed=RANDOM_SEED,
        )

        db.commit()

        for table, pk, action in pending_logs:
            log_db_write(table, pk, action)

        manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")

        elapsed_ms = (time.perf_counter() - t0) * 1000
        summary = {
            "skipped_already_imported": False,
            "classes_created": len(obj_to_class_id),
            "samples_created": samples_inserted,
            "prototypes_created": len(obj_to_class_id),
            "expected_lists_created": lists_inserted,
            "expected_items_created": items_inserted,
            "single_test_images": len(manifest["single_tests"]),
            "scene_test_images": len(manifest["scene_tests"]),
            "unseen_object_ids": unseen_ids,
            "vram": get_gpu_memory_mib(),
        }
        log_event("job.import_tless.done", {"manifest": str(manifest_path)}, summary, elapsed_ms)
        return summary
    except Exception as exc:
        db.rollback()
        log_error("job.import_tless.error", {"data_dir": str(data_dir)}, exc, (time.perf_counter() - t0) * 1000)
        raise
    finally:
        db.close()
        request_id_var.reset(token)


if __name__ == "__main__":
    result = run_import()
    print(json.dumps(result, indent=2, ensure_ascii=False))
