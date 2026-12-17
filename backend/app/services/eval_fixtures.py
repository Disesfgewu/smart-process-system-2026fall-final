"""Build isolated, real-ID evaluation prerequisites and restore them on every exit."""
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timedelta

from sqlalchemy import select

from app.db.models import Candidate, CandidateImage, Detection, ExpectedList, Inspection, SampleImage, UploadedImage
from app.services.eval_state import fixture_state
from app.services.eval_tasks import cleanup_eval_side_effects
from app.services.inspection import register_uploaded_image, locate_parts_service
from app.services.inspection_classify import classify_parts_service
from app.services.tool_audit import ToolExecutionContext, use_tool_context
from app.services.vision_db import get_active_image_model_name, get_vector_models


@contextmanager
def prepare_eval_task_fixture(session_factory, task_meta):
    meta = deepcopy(task_meta)
    fixture = meta.get("fixture") or {}
    inspections, candidates, images = [], [], []
    token = fixture_state.set(fixture)
    try:
        if fixture.get("existing") or fixture.get("candidate"):
            with session_factory() as db:
                if fixture.get("candidate") == "new":
                    path = "tless/train_primesense/000030/rgb/000000.png"
                    existing = db.execute(select(UploadedImage).where(UploadedImage.file_path == path)).scalars().first()
                    image = register_uploaded_image(db, path)
                    if existing is None:
                        images.append(int(image.image_id))
                    ctx = ToolExecutionContext()
                    try:
                        with use_tool_context(ctx):
                            located = locate_parts_service(db, image_id=image.image_id)
                            # Keep fixture candidates separate from existing pending user data.
                            classify_parts_service(db, inspection_id=located["inspection_id"], cluster_threshold=2.0)
                    finally:
                        inspections.extend(ctx.created_inspection_ids)
                        candidates.extend(ctx.created_candidate_ids)
                    if not candidates:
                        raise ValueError("Unseen fixture did not produce a pending candidate")
                    meta["prompt"] = meta["prompt"].format(candidate_id=candidates[0])
                    meta["fixture_ids"] = {"candidate_id": candidates[0]}
                else:
                    _prepare_existing(db, fixture, meta, inspections, candidates, images)
        values = {"yesterday": (datetime.now().astimezone().date() - timedelta(days=1)).isoformat(),
                  **meta.get("fixture_ids", {})}
        for args in meta.get("check", {}).get("required_args", {}).values():
            for key, value in args.items():
                if isinstance(value, str) and value.startswith("{"):
                    args[key] = values[value.strip("{}")]
        if meta.get("task_code") == "A07":
            meta["prompt"] += f"（昨天日期：{values['yesterday']}）"
        yield meta
    finally:
        try:
            if inspections or candidates or images:
                with session_factory() as db:
                    cleanup_eval_side_effects(db, inspection_ids=inspections, candidate_ids=candidates)
                    for image_id in images:
                        row = db.get(UploadedImage, image_id)
                        if row is not None:
                            db.delete(row)
                    db.commit()
        finally:
            fixture_state.reset(token)


def _prepare_existing(db, fixture, meta, inspections, candidates, images):
    # Use a real stored sample and its feature, never a fabricated detection vector.
    sample = db.execute(select(SampleImage).where(SampleImage.class_id == (48 if fixture.get("candidate") == "similar" else 30))
                        .order_by(SampleImage.sample_id).limit(1)).scalars().first()
    if sample is None:
        raise ValueError("Evaluation fixture requires a real class 30 sample")
    existing = db.execute(select(UploadedImage).where(UploadedImage.file_path == str(sample.file_path))).scalars().first()
    image = register_uploaded_image(db, str(sample.file_path))
    if existing is None:
        images.append(int(image.image_id))
    order = db.execute(select(ExpectedList).where(ExpectedList.code == "W-0002")).scalars().first()
    if order is None:
        raise ValueError("Evaluation fixture requires W-0002")
    insp = Inspection(image_id=image.image_id, list_id=order.list_id, result="undetermined")
    db.add(insp)
    db.flush()
    inspections.append(int(insp.inspection_id))
    det = Detection(inspection_id=insp.inspection_id, class_id=sample.class_id, decision="known",
                    similarity=1, bbox_x=0, bbox_y=0, bbox_w=image.width,
                    bbox_h=image.height, find_mode="all")
    db.add(det)
    db.flush()
    values = dict(inspection_id=int(insp.inspection_id), detection_id=int(det.detection_id))
    sample_tbl, _, det_tbl = get_vector_models(get_active_image_model_name(db))
    embedding = db.get(sample_tbl, sample.sample_id)
    if embedding is None:
        raise ValueError("Evaluation fixture requires an existing sample embedding")
    db.add(det_tbl(detection_id=det.detection_id, embedding=list(embedding.embedding)))
    if fixture.get("candidate"):
        similar = fixture["candidate"] == "similar"
        candidate = Candidate(status="pending", nearest_class_id=48 if similar else None,
                              nearest_similarity=1.0 if similar else 0.0)
        db.add(candidate)
        db.flush()
        candidates.append(int(candidate.candidate_id))
        db.add(CandidateImage(candidate_id=candidate.candidate_id, detection_id=det.detection_id))
        values["candidate_id"] = int(candidate.candidate_id)
    db.commit()
    meta["prompt"] = meta["prompt"].format(**values)
    meta["fixture_ids"] = values


def cleanup_eval_task_outputs(session_factory, ctx):
    from app.config import get_settings
    try:
        with session_factory() as db:
            cleanup_eval_side_effects(db, inspection_ids=ctx.created_inspection_ids,
                                      candidate_ids=ctx.created_candidate_ids)
    finally:
        for relative in ctx.created_report_paths:
            (get_settings().data_path / relative).unlink(missing_ok=True)
