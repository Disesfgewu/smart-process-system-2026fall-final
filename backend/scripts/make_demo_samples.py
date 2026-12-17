"""依目前資料庫類別編號與工單重建 30 張 Demo 測試樣本與答案對照表（支援冪等重跑與特徵驗證）。"""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image
from sqlalchemy import select
from sqlalchemy.orm import Session

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.applog import log_error, log_event, request_id_var, setup_logging
from app.config import get_settings
from app.db.models import ExpectedItem, ExpectedList, PartClass
from app.db.session import get_session_factory
from app.services.eval_tasks import _ensure_eval_images
from app.services.vision_db import (
    get_active_image_model_name,
    load_active_class_samples,
    load_active_prototypes,
)
from app.vision.classify import DEFAULT_GRACE_MARGIN, decide_class, decide_class_1nn
from app.vision.embed import extract_embeddings, tight_crop_foreground

SPEC_PATH = Path(__file__).resolve().parent / "demo_samples_spec.json"
EDGE_DESCRIPTIONS: dict[str, str] = {
    "edge_oversized": "邊界測試：超大照片（2160×1620，首次失敗後自動縮小重試成功）",
    "edge_blank": "邊界測試：無零件空白圖（應誠實回報沒有找到零件，不猜測）",
}


def _load_active_class_map(db: Session) -> dict[int, int]:
    rows = db.execute(
        select(PartClass.dataset_object_id, PartClass.class_id)
        .where(PartClass.status == "active", PartClass.dataset_object_id.is_not(None))
        .order_by(PartClass.class_id)
    ).all()
    return {int(obj_id): int(cid) for obj_id, cid in rows}


def _load_work_order_items(db: Session, code: str) -> list[dict[str, int]]:
    el = db.execute(select(ExpectedList).where(ExpectedList.code == code)).scalars().first()
    if el is None:
        raise ValueError(f"資料庫找不到工單：{code}")
    rows = db.execute(
        select(ExpectedItem.class_id, ExpectedItem.quantity)
        .where(ExpectedItem.list_id == el.list_id)
        .order_by(ExpectedItem.class_id)
    ).all()
    return [{"class_id": int(cid), "quantity": int(qty)} for cid, qty in rows]


def _clean_output_dir(out_dir: Path) -> int:
    out_dir.mkdir(parents=True, exist_ok=True)
    targets = list(out_dir.glob("*.png")) + [out_dir / "answer_key.json", out_dir / "ANSWER_KEY.md"]
    removed = 0
    for path in targets:
        if path.exists():
            path.unlink(missing_ok=True)
            removed += 1
    return removed


def _verify_single_parts(
    db: Session, out_dir: Path, entries: list[dict[str, Any]], expected_known_cid: dict[str, int]
) -> tuple[str, list[dict[str, Any]]]:
    model_name = get_active_image_model_name(db)
    prototypes = load_active_prototypes(db, model_name)
    class_samples, thresholds = load_active_class_samples(db, model_name)
    if class_samples:
        for cid, proto, threshold in prototypes:
            if cid not in class_samples:
                class_samples[cid] = np.asarray([proto])
                thresholds[cid] = threshold

    singles = [e for e in entries if e["group"] == "known_single" or e["group"].startswith("unseen_")]
    crops: list[Image.Image] = []
    for e in singles:
        with Image.open(out_dir / e["file"]) as raw_im:
            crops.append(tight_crop_foreground(raw_im.convert("RGB"), thr=25, margin=0.05))
    embeddings = extract_embeddings(crops, model_name=model_name)

    unseen_vecs: dict[str, list[np.ndarray]] = defaultdict(list)
    mismatches: list[dict[str, Any]] = []
    for entry, vec in zip(singles, embeddings):
        decision, pred_cid, sim = (
            decide_class_1nn(vec, class_samples, thresholds, grace=DEFAULT_GRACE_MARGIN)
            if class_samples
            else decide_class(vec, prototypes, grace=DEFAULT_GRACE_MARGIN)
        )
        entry["verified_decision"] = decision
        entry["verified_class_id"] = pred_cid
        entry["verified_similarity"] = round(float(sim), 4)

        if entry["group"] == "known_single":
            exp_cid = expected_known_cid[entry["file"]]
            if decision != "known" or pred_cid != exp_cid:
                mismatches.append(
                    {"file": entry["file"], "expected": f"known (class {exp_cid})", "actual": f"{decision} (class {pred_cid})", "similarity": entry["verified_similarity"]}
                )
        else:
            unseen_vecs[entry["group"]].append(vec)
            if decision != "unseen":
                mismatches.append(
                    {"file": entry["file"], "expected": "unseen", "actual": f"{decision} (class {pred_cid})", "similarity": entry["verified_similarity"]}
                )

    for grp, vecs in unseen_vecs.items():
        if len(vecs) >= 2:
            mat = np.vstack(vecs)
            sims = [float(mat[i] @ mat[j]) for i in range(len(vecs)) for j in range(i + 1, len(vecs))]
            intra = round(float(np.mean(sims)), 4)
            for entry in singles:
                if entry["group"] == grp:
                    entry["intra_group_sim"] = intra
    return model_name, mismatches


def _render_markdown(
    entries: list[dict[str, Any]], *, verified: bool, model_name: str | None, next_class_hint: int
) -> str:
    known = [e for e in entries if e["group"] == "known_single"]
    unseen = [e for e in entries if e["group"].startswith("unseen_")]
    scenes = [e for e in entries if e["group"] == "scene_or_edge"]
    lines = [
        f"# Demo 測試樣本正確答案對照表（共 {len(entries)} 張，零訓練集重疊）",
        "",
        "> **注意**：本表之類別編號與工單內容均依目前資料庫（`part_class.dataset_object_id -> class_id`）即時產生。",
        "> 重建方式：`PYTHONPATH=backend python backend/scripts/make_demo_samples.py`（加 `--no-verify` 可略過特徵驗證）。",
    ]
    if verified and model_name:
        lines.append(f"> 驗證模型：`{model_name}`（前景緊裁 + DINOv2 特徵 + 1-NN 類別門檻）。")
    lines += [
        "",
        "位置：`data/samples/demo_samples/`",
        "",
        f"## 一、已知類別單件照（{len(known)} 張，各對應不同已知類別）",
        "| 檔名 | 正確答案 | T-LESS 編號 | 實測 1-NN 判定 / 相似度 | 原始檔案 |",
        "| --- | --- | :---: | :---: | --- |",
    ]
    for e in known:
        sim = f"`{e['verified_decision']}` (cls {e['verified_class_id']}, {e['verified_similarity']:.4f})" if "verified_similarity" in e else "未驗證"
        lines.append(f"| `{e['file']}` | **{e['ground_truth']}** | `{e['tless_object_id']:06d}` | {sim} | `{e['source']}` |")

    lines += [
        "",
        f"## 二、未見類別單件照（{len(unseen)} 張，4 組未見類別、每組皆有 2–3 張同類不同角度）",
        f"> 展示建議：先上傳 `16_unseen_A_view1.png` 觸發「沒看過」→ 送審並核准建成新類別（例如類別 {next_class_hint}）"
        "→ 再上傳同類的 `17_unseen_A_view2.png`、`18_unseen_A_view3.png`，現場驗證系統立刻學會並辨識為新類別！"
        "或先連續上傳 `19_unseen_B_view1.png` 與 `20_unseen_B_view2.png`，展示未見候選自動聚類。",
        "",
        "| 檔名 | 正確答案（同字母即為同一未見類） | T-LESS 編號 | 實測最高已知相似度 | 同組角度相似度 | 原始檔案 |",
        "| --- | --- | :---: | :---: | :---: | --- |",
    ]
    for e in unseen:
        sim = f"{e['verified_similarity']:.4f} (`{e['verified_decision']}`)" if "verified_similarity" in e else "未驗證"
        intra = f"{e['intra_group_sim']:.4f}" if "intra_group_sim" in e else "-"
        lines.append(f"| `{e['file']}` | **{e['ground_truth']}** | `{e['tless_object_id']:06d}` | {sim} | {intra} | `{e['source']}` |")

    lines += [
        "",
        f"## 三、多零件實景與邊界防呆展示圖（{len(scenes)} 張）",
        "| 檔名 | 展示情境與正確答案 | 原始檔案 |",
        "| --- | --- | --- |",
    ]
    for e in scenes:
        lines.append(f"| `{e['file']}` | {e['ground_truth']} | `{e['source']}` |")
    return "\n".join(lines) + "\n"


def build_demo_samples(verify: bool = True) -> dict[str, Any]:
    setup_logging()
    token = request_id_var.set("job-make-demo-samples")
    t0 = time.perf_counter()
    data_dir = get_settings().data_path
    out_dir = data_dir / "samples" / "demo_samples"

    db = get_session_factory()()
    try:
        log_event("job.make_demo_samples.start", {"verify": verify, "spec": str(SPEC_PATH)}, {}, 0)
        _ensure_eval_images()
        spec: list[dict[str, Any]] = json.loads(SPEC_PATH.read_text(encoding="utf-8"))
        obj_to_cid = _load_active_class_map(db)
        next_class_hint = (max(obj_to_cid.values()) + 1) if obj_to_cid else 1
        removed = _clean_output_dir(out_dir)

        entries: list[dict[str, Any]] = []
        expected_known_cid: dict[str, int] = {}
        for item in sorted(spec, key=lambda x: int(x["order"])):
            order, slug, group = int(item["order"]), str(item["slug"]), str(item["group"])
            obj_id, src_rel = item.get("tless_object_id"), str(item["source"])
            src_path = data_dir / src_rel
            if not src_path.is_file():
                raise FileNotFoundError(f"找不到來源影像：{src_path}")

            entry: dict[str, Any] = {"file": "", "group": group, "ground_truth": "", "tless_object_id": obj_id, "source": src_rel}
            if group == "known_single":
                if obj_id is None or int(obj_id) not in obj_to_cid:
                    raise KeyError(f"資料庫缺少 active 類別對應 T-LESS 物件 {obj_id}")
                cid = obj_to_cid[int(obj_id)]
                entry["file"] = f"{order:02d}_known_cls{cid}.png"
                entry["ground_truth"] = f"類別 {cid}"
                expected_known_cid[entry["file"]] = cid
            elif group.startswith("unseen_"):
                letter = group.split("_", 1)[1]
                entry["file"] = f"{order:02d}_{slug}.png"
                entry["ground_truth"] = f"未見類別 {letter}（T-LESS {int(obj_id):06d}，與同組 {letter} 為同一零件）"
            elif item.get("work_order_code"):
                code = str(item["work_order_code"])
                items = _load_work_order_items(db, code)
                desc = "、".join(f"類別 {it['class_id']}×{it['quantity']}" for it in items)
                entry["file"] = f"{order:02d}_{slug}.png"
                entry["ground_truth"] = f"多零件場景（對應工單 {code}：{desc}）"
                entry["work_order_code"] = code
                entry["expected_items"] = items
            else:
                entry["file"] = f"{order:02d}_{slug}.png"
                entry["ground_truth"] = EDGE_DESCRIPTIONS.get(slug, f"邊界測試：{slug}")

            with Image.open(src_path) as raw_im:
                raw_im.convert("RGB").save(out_dir / entry["file"], format="PNG")
            entries.append(entry)

        model_name, mismatches = _verify_single_parts(db, out_dir, entries, expected_known_cid) if verify else (None, [])
        (out_dir / "answer_key.json").write_text(json.dumps(entries, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        (out_dir / "ANSWER_KEY.md").write_text(
            _render_markdown(entries, verified=verify, model_name=model_name, next_class_hint=next_class_hint),
            encoding="utf-8",
        )

        summary = {
            "output_dir": str(out_dir),
            "removed_stale_files": removed,
            "generated_images": len(entries),
            "verified": verify,
            "model_name": model_name,
            "verified_single_parts": sum(1 for e in entries if "verified_decision" in e),
            "mismatch_count": len(mismatches),
            "mismatches": mismatches,
        }
        log_event("job.make_demo_samples.done", {"verify": verify}, summary, (time.perf_counter() - t0) * 1000)
        return summary
    except Exception as exc:
        log_error("job.make_demo_samples.error", {"verify": verify}, exc, (time.perf_counter() - t0) * 1000)
        raise
    finally:
        db.close()
        request_id_var.reset(token)


def main() -> int:
    parser = argparse.ArgumentParser(description="依目前資料庫重建 30 張 Demo 測試樣本與答案對照表。")
    parser.add_argument("--verify", action=argparse.BooleanOptionalAction, default=True, help="是否驗證單一零件分類與相似度（預設開啟；加 --no-verify 略過）。")
    args = parser.parse_args()
    summary = build_demo_samples(verify=bool(args.verify))
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 1 if summary["mismatch_count"] > 0 else 0


if __name__ == "__main__":
    raise SystemExit(main())
