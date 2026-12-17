"""SPEC 9.3 影像辨識評測主程式（只做推論，輸出數字與使用的資料清單）。"""

from __future__ import annotations

import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from app.applog import log_error, log_event, request_id_var
from sqlalchemy import select

from app.config import get_settings
from app.db.models import PartClass
from app.db.session import get_session_factory
from app.vision.registry import measure_all_models_vram, unload_all
from scripts.eval_scene import run_scene_eval
from scripts.eval_single import run_single_eval


def _extra_classes(db, unseen_ids: list[int]) -> list[int]:
    """評測以資料庫中的類別為已知集合；展示時核准建立的新類別（常取自保留的未見零件）會汙染 E1–E4。"""
    rows = db.execute(select(PartClass.class_id, PartClass.dataset_object_id).where(PartClass.status == "active")).all()
    return [int(cid) for cid, obj in rows if obj is None or int(obj) in set(unseen_ids)]


def main() -> int:
    t0 = time.perf_counter()
    token = request_id_var.set("stage3-eval")
    settings = get_settings()
    data_dir = settings.data_path
    manifest_path = data_dir / "tless" / "eval_manifest.json"
    out_path = data_dir / "tless" / "eval_results.json"

    try:
        log_event("eval.vision.start", {"manifest": str(manifest_path)}, {"status": "started"}, 0)
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        with get_session_factory()() as db:
            extra = _extra_classes(db, manifest["all_unseen_ids"])
        if extra and "--allow-extra-classes" not in sys.argv:
            print(
                f"資料庫有非 T-LESS 匯入或屬於保留未見零件的類別 {extra}，評測結果將與報告不可比較。"
                "請先移除這些類別（或於全新匯入的資料庫執行）；確定要評測請加 --allow-extra-classes。",
                file=sys.stderr,
            )
            return 2

        unload_all()
        vram_snapshot = measure_all_models_vram("dinov2_vits14")
        log_event("eval.vision.progress", {"step": "vram_measured"}, vram_snapshot["after_all_three"], 0)

        SessionLocal = get_session_factory()
        with SessionLocal() as db:
            single_res = run_single_eval(db, data_dir, manifest["single_tests"])
            log_event("eval.vision.progress", {"step": "single_eval_done"}, single_res["data_counts"], 0)

            unload_all()
            scene_res = run_scene_eval(db, data_dir, manifest)
            log_event("eval.vision.progress", {"step": "scene_eval_done"}, scene_res["selected_config"], 0)

        payload = {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "manifest_file": "data/tless/eval_manifest.json",
            "data_list_summary": {
                "seed": manifest["seed"],
                "unseen_object_ids": manifest["all_unseen_ids"],
                "tune_scenes": manifest["tune_scenes"],
                "report_scenes": manifest["report_scenes"],
                "single_test_count": len(manifest["single_tests"]),
                "scene_test_count": len(manifest["scene_tests"]),
            },
            "vram_three_models_simultaneous": vram_snapshot,
            "single_part_eval": single_res,
            "scene_eval": scene_res,
            "E5": scene_res["e5_methods"],
            "E8": {**scene_res["e8_resources"], "three_models_simultaneous": vram_snapshot},
        }
        out_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        elapsed_ms = (time.perf_counter() - t0) * 1000
        log_event("eval.vision.finish", {"output_file": str(out_path)}, {"status": "ok"}, elapsed_ms)
        print(json.dumps(payload, indent=2, ensure_ascii=False))
        return 0
    except BaseException as exc:
        elapsed_ms = (time.perf_counter() - t0) * 1000
        log_error("eval.vision.run", {"manifest": str(manifest_path)}, exc, elapsed_ms)
        return 1
    finally:
        request_id_var.reset(token)


if __name__ == "__main__":
    raise SystemExit(main())
