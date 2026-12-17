"""助理評測題目同步、結果判定與暫存副作用清理輔助模組（SPEC 9.4）。"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timezone

from PIL import Image
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import PROJECT_ROOT, get_settings
from app.db.models import (
    VECTOR_TABLES_BY_MODEL,
    Approval,
    Candidate,
    CandidateImage,
    Detection,
    EvalRun,
    EvalTask,
    Inspection,
)
from app.services.inspection import register_uploaded_image
from app.services.inspection_classify import commit_and_log
from app.services.eval_checks import evaluate as evaluate_task_outcome, load_task_definitions

_TASKS_FILE = PROJECT_ROOT / "backend" / "eval" / "tasks" / "default_tasks.json"


def _ensure_eval_images() -> None:
    """確保 recover 評測任務所使用的 >2000px 測試圖存在（由既有場景放大產生）。"""
    data_root = get_settings().data_path
    blank_path = data_root / "eval" / "blank_scene.png"
    blank_path.parent.mkdir(parents=True, exist_ok=True)
    if not blank_path.is_file():
        Image.new("RGB", (640, 480), (128, 128, 128)).save(blank_path)
    out_path = data_root / "eval" / "oversized_scene.png"
    if out_path.is_file():
        return
    src_path = data_root / "tless" / "test_primesense" / "000002" / "rgb" / "000003.png"
    if not src_path.is_file():
        return
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(src_path) as raw_im:
        resized = raw_im.convert("RGB").resize((2160, 1620), Image.Resampling.BILINEAR)
        resized.save(out_path)


def sync_eval_tasks(db: Session) -> dict[str, int]:
    """於服務啟動時冪等同步 backend/eval/tasks/default_tasks.json 至 eval_task（SPEC 9.4）。"""
    if not _TASKS_FILE.is_file():
        return {"inserted": 0, "updated": 0}
    raw_tasks = load_task_definitions(_TASKS_FILE)
    _ensure_eval_images()
    source_rel = str(_TASKS_FILE.relative_to(PROJECT_ROOT).as_posix())
    existing = db.execute(
        select(EvalTask).where(EvalTask.source_file == source_rel).order_by(EvalTask.task_id.asc())
    ).scalars().all()
    pending: list[tuple[str, object, str]] = []
    inserted = 0
    updated = 0
    for idx, item in enumerate(raw_tasks):
        ttype = str(item["task_type"])
        img_id: int | None = None
        if item.get("image_path"):
            img_row = register_uploaded_image(db, str(item["image_path"]))
            img_id = int(img_row.image_id)
        row = existing[idx] if idx < len(existing) else None
        if row is None:
            row = EvalTask(
                image_id=img_id,
                task_type=ttype,
                prompt=str(item["prompt"]),
                expected_tools=list(item.get("expected_tools") or []),
                expected_outcome=str(item["expected_outcome"]),
                source_file=source_rel,
            )
            db.add(row)
            db.flush()
            pending.append(("eval_task", int(row.task_id), "insert"))
            inserted += 1
        else:
            row.task_type = ttype
            row.image_id = img_id
            row.prompt = str(item["prompt"])
            row.expected_tools = list(item.get("expected_tools") or [])
            row.expected_outcome = str(item["expected_outcome"])
            pending.append(("eval_task", int(row.task_id), "update"))
            updated += 1
    for row in existing[len(raw_tasks):]:
        pending.append(("eval_task", int(row.task_id), "delete"))
        db.delete(row)
    if pending:
        commit_and_log(db, pending)
    return {"inserted": inserted, "updated": updated}


def finalize_stale_eval_runs(db: Session) -> int:
    """於服務啟動時結束上次非正常中斷而未填入 finished_at 的評測執行紀錄。"""
    stale_rows = db.execute(select(EvalRun).where(EvalRun.finished_at.is_(None))).scalars().all()
    if not stale_rows:
        return 0
    now = datetime.now(timezone.utc)
    pending: list[tuple[str, object, str]] = []
    for row in stale_rows:
        row.finished_at = now
        pending.append(("eval_run", int(row.run_id), "update"))
    commit_and_log(db, pending)
    return len(stale_rows)


def cleanup_eval_side_effects(
    db: Session,
    *,
    inspection_ids: Sequence[int],
    candidate_ids: Sequence[int],
) -> None:
    """僅清除本次評測題目所建立的檢驗與候選，不影響並行使用者的資料。"""
    cand_targets = sorted({int(x) for x in candidate_ids})
    insp_targets = sorted({int(x) for x in inspection_ids})
    if not cand_targets and not insp_targets:
        return

    pending: list[tuple[str, object, str]] = []
    data_root = get_settings().data_path

    if cand_targets:
        cand_rows = db.execute(select(Candidate).where(Candidate.candidate_id.in_(cand_targets))).scalars().all()
        actual_cand_ids = [int(c.candidate_id) for c in cand_rows]
        if actual_cand_ids:
            for app in db.execute(select(Approval).where(Approval.candidate_id.in_(actual_cand_ids))).scalars().all():
                app.candidate_id = None
                pending.append(("approval", int(app.approval_id), "update"))
            for ci in db.execute(select(CandidateImage).where(CandidateImage.candidate_id.in_(actual_cand_ids))).scalars().all():
                pending.append(("candidate_image", f"{ci.candidate_id}:{ci.detection_id}", "delete"))
                db.delete(ci)
            db.flush()
            for c in cand_rows:
                pending.append(("candidate", int(c.candidate_id), "delete"))
                db.delete(c)

    if insp_targets:
        insp_rows = db.execute(select(Inspection).where(Inspection.inspection_id.in_(insp_targets))).scalars().all()
        actual_insp_ids = [int(i.inspection_id) for i in insp_rows]
        if actual_insp_ids:
            dets = db.execute(select(Detection).where(Detection.inspection_id.in_(actual_insp_ids))).scalars().all()
            det_ids = [int(d.detection_id) for d in dets]
            if det_ids:
                rem_cimgs = db.execute(select(CandidateImage).where(CandidateImage.detection_id.in_(det_ids))).scalars().all()
                for ci in rem_cimgs:
                    pending.append(("candidate_image", f"{ci.candidate_id}:{ci.detection_id}", "delete"))
                    db.delete(ci)
                if rem_cimgs:
                    db.flush()
                for _s, _p, det_emb_tbl in VECTOR_TABLES_BY_MODEL.values():
                    for emb in db.execute(select(det_emb_tbl).where(det_emb_tbl.detection_id.in_(det_ids))).scalars().all():
                        pending.append((det_emb_tbl.__tablename__, int(emb.detection_id), "delete"))
                        db.delete(emb)
                for d in dets:
                    if d.mask_path:
                        (data_root / d.mask_path).unlink(missing_ok=True)
                    pending.append(("detection", int(d.detection_id), "delete"))
                    db.delete(d)
            for insp in insp_rows:
                pending.append(("inspection", int(insp.inspection_id), "delete"))
                db.delete(insp)

    if pending:
        commit_and_log(db, pending)
