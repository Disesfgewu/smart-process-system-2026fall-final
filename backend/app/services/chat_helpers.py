"""問助理頁面所需之結構化比對明細、步驟與核准預覽組裝輔助函式。"""

from __future__ import annotations

from collections import Counter
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import (
    Approval,
    Candidate,
    CandidateImage,
    Detection,
    ExpectedItem,
    ExpectedList,
    Inspection,
    ToolCall,
    UploadedImage,
)
from app.errors import ERR_RECORD_NOT_FOUND, AppError
from app.services.candidate import get_next_class_id_preview
from app.services.inspection_confirm import confirmation_fields


def build_comparison_lines(
    expected_counts: dict[int, int] | None,
    dets: list[Detection],
) -> list[dict[str, Any]]:
    """依偵測結果與工單需求產生逐類結構化比對明細。"""
    known_counts: Counter[int] = Counter()
    unseen_count = 0
    uncertain_count = 0
    for d in dets:
        if d.decision == "known" and d.class_id is not None:
            known_counts[int(d.class_id)] += 1
        elif d.decision == "unseen":
            unseen_count += 1
        elif d.decision == "uncertain":
            uncertain_count += 1

    lines: list[dict[str, Any]] = []
    seen_cids: set[int] = set()

    if expected_counts is not None:
        for cid in sorted(expected_counts.keys()):
            seen_cids.add(cid)
            exp_qty = int(expected_counts[cid])
            found_qty = int(known_counts.get(cid, 0))
            diff = found_qty - exp_qty
            status = "match" if diff == 0 else ("shortage" if diff < 0 else "extra")
            lines.append(
                {
                    "kind": "known",
                    "class_id": cid,
                    "expected_count": exp_qty,
                    "found_count": found_qty,
                    "status": status,
                    "delta": abs(diff),
                }
            )

    for cid in sorted(known_counts.keys()):
        if cid in seen_cids:
            continue
        found_qty = int(known_counts[cid])
        lines.append(
            {
                "kind": "known",
                "class_id": cid,
                "expected_count": 0 if expected_counts is not None else None,
                "found_count": found_qty,
                "status": "extra" if expected_counts is not None else "found",
                "delta": found_qty,
            }
        )

    if unseen_count > 0:
        lines.append(
            {
                "kind": "unseen",
                "class_id": None,
                "expected_count": 0 if expected_counts is not None else None,
                "found_count": unseen_count,
                "status": "unseen",
                "delta": unseen_count,
            }
        )

    if uncertain_count > 0:
        lines.append(
            {
                "kind": "uncertain",
                "class_id": None,
                "expected_count": 0 if expected_counts is not None else None,
                "found_count": uncertain_count,
                "status": "uncertain",
                "delta": uncertain_count,
            }
        )

    return lines


def build_inspection_detail_payload(db: Session, inspection_id: int) -> dict[str, Any]:
    """組裝單次檢驗完整照片、偵測方框、候選連結與工單比對結果。"""
    insp = db.get(Inspection, inspection_id)
    if insp is None:
        raise AppError(
            ERR_RECORD_NOT_FOUND.code,
            ERR_RECORD_NOT_FOUND.message,
            ERR_RECORD_NOT_FOUND.hint,
            ERR_RECORD_NOT_FOUND.status_code,
        )
    img = db.get(UploadedImage, int(insp.image_id))
    if img is None:
        raise AppError(
            ERR_RECORD_NOT_FOUND.code,
            ERR_RECORD_NOT_FOUND.message,
            ERR_RECORD_NOT_FOUND.hint,
            ERR_RECORD_NOT_FOUND.status_code,
        )

    expected_code: str | None = None
    expected_counts: dict[int, int] | None = None
    if insp.list_id is not None:
        exp_list = db.get(ExpectedList, int(insp.list_id))
        if exp_list is not None:
            expected_code = str(exp_list.code)
        exp_items = (
            db.execute(select(ExpectedItem).where(ExpectedItem.list_id == int(insp.list_id)))
            .scalars()
            .all()
        )
        expected_counts = {int(item.class_id): int(item.quantity) for item in exp_items}

    dets = (
        db.execute(
            select(Detection)
            .where(Detection.inspection_id == inspection_id)
            .order_by(Detection.detection_id.asc())
        )
        .scalars()
        .all()
    )
    det_ids = [int(d.detection_id) for d in dets]
    cand_map: dict[int, int] = {}
    if det_ids:
        crows = db.execute(
            select(CandidateImage.detection_id, CandidateImage.candidate_id).where(
                CandidateImage.detection_id.in_(det_ids)
            )
        ).all()
        cand_map = {int(did): int(cid) for did, cid in crows}

    known_count = sum(1 for d in dets if d.decision == "known")
    unseen_count = sum(1 for d in dets if d.decision == "unseen")
    uncertain_count = sum(1 for d in dets if d.decision == "uncertain")

    return {
        "inspection_id": int(insp.inspection_id),
        "message_id": int(insp.message_id) if insp.message_id is not None else None,
        "image_id": int(img.image_id),
        "image_url": f"/api/files/{img.file_path}",
        "image_width": int(img.width),
        "image_height": int(img.height),
        "expected_list_code": expected_code,
        "expected_counts": {str(k): v for k, v in (expected_counts or {}).items()},
        "result": str(insp.result),
        "created_at": insp.created_at.isoformat(),
        **confirmation_fields(insp),
        "known_count": known_count,
        "unseen_count": unseen_count,
        "uncertain_count": uncertain_count,
        "detections": [
            {
                "detection_id": int(d.detection_id),
                "class_id": int(d.class_id) if d.class_id is not None else None,
                "decision": str(d.decision),
                "similarity": round(float(d.similarity), 4),
                "bbox": [int(d.bbox_x), int(d.bbox_y), int(d.bbox_w), int(d.bbox_h)],
                "find_mode": str(d.find_mode),
                "candidate_id": cand_map.get(int(d.detection_id)),
            }
            for d in dets
        ],
        "comparison_lines": build_comparison_lines(expected_counts, dets),
    }


def build_approval_preview(db: Session, approval_id: int) -> dict[str, Any]:
    """組裝核准卡所需的候選照片、最近類別與預測新類別編號。"""
    row = db.get(Approval, approval_id)
    if row is None:
        raise AppError(
            ERR_RECORD_NOT_FOUND.code,
            ERR_RECORD_NOT_FOUND.message,
            ERR_RECORD_NOT_FOUND.hint,
            ERR_RECORD_NOT_FOUND.status_code,
        )
    tc = db.get(ToolCall, int(row.call_id))
    args = tc.arguments if (tc is not None and isinstance(tc.arguments, dict)) else {}

    cand = db.get(Candidate, int(row.candidate_id)) if row.candidate_id is not None else None
    det: Detection | None = None
    if row.candidate_id is not None:
        det = (
            db.execute(
                select(Detection)
                .join(CandidateImage, CandidateImage.detection_id == Detection.detection_id)
                .where(CandidateImage.candidate_id == int(row.candidate_id))
                .order_by(Detection.detection_id.asc())
                .limit(1)
            )
            .scalars()
            .first()
        )
    elif args.get("detection_id") is not None:
        det = db.get(Detection, int(args["detection_id"]))

    preview_url: str | None = None
    preview_bbox: list[int] | None = None
    img_w: int | None = None
    img_h: int | None = None
    if det is not None:
        insp = db.get(Inspection, int(det.inspection_id))
        if insp is not None:
            img = db.get(UploadedImage, int(insp.image_id))
            if img is not None:
                preview_url = f"/api/files/{img.file_path}"
                preview_bbox = [int(det.bbox_x), int(det.bbox_y), int(det.bbox_w), int(det.bbox_h)]
                img_w = int(img.width)
                img_h = int(img.height)

    target_cid = args.get("class_id")
    return {
        "approval_id": int(row.approval_id),
        "call_id": int(row.call_id),
        "message_id": int(tc.message_id) if (tc is not None and tc.message_id is not None) else None,
        "action": str(row.action),
        "status": str(row.status),
        "candidate_id": int(row.candidate_id) if row.candidate_id is not None else None,
        "nearest_class_id": int(cand.nearest_class_id) if (cand and cand.nearest_class_id is not None) else None,
        "nearest_similarity": (
            round(float(cand.nearest_similarity), 4)
            if (cand and cand.nearest_similarity is not None)
            else None
        ),
        "result_class_id": int(cand.result_class_id) if (cand and cand.result_class_id is not None) else None,
        "target_class_id": int(target_cid) if target_cid is not None else None,
        "next_class_id": get_next_class_id_preview(db),
        "preview_image_url": preview_url,
        "preview_bbox": preview_bbox,
        "image_width": img_w,
        "image_height": img_h,
        "decided_at": row.decided_at.isoformat() if row.decided_at else None,
    }


def serialize_tool_call_step(tc: ToolCall, display_name: str, effect: str) -> dict[str, Any]:
    """序列化單筆工具執行紀錄供對話步驟清單顯示（不暴露英文程式名稱）。"""
    return {
        "call_id": int(tc.call_id),
        "message_id": int(tc.message_id) if tc.message_id is not None else None,
        "display_name": str(display_name),
        "effect": str(effect),
        "attempt_no": int(tc.attempt_no),
        "status": str(tc.status),
        "error_reason": tc.error_reason,
        "fix_hint": tc.fix_hint,
        "duration_ms": tc.duration_ms,
        "created_at": tc.created_at.isoformat(),
    }
