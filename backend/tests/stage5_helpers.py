"""階段 5 MCP 測試輔助工具：MCP JSON-RPC 呼叫、暫時測試資料建立與稽核安全清理。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from uuid import uuid4

from PIL import Image
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.agent.mcp_server import PartInspectorMCPServer
from app.config import get_settings
from app.db.models import (
    Approval,
    Candidate,
    CandidateImage,
    ClassPrototypeVits14,
    Detection,
    DetectionEmbeddingVits14,
    Inspection,
    PartClass,
    SampleImage,
    UploadedImage,
)
from app.services.inspection import register_uploaded_image
from app.services.inspection_classify import commit_and_log
from app.services.sample_ops import recompute_class_prototype


async def mcp_rpc(
    server: PartInspectorMCPServer,
    method: str,
    params: dict[str, Any] | None = None,
    req_id: int = 1,
) -> dict[str, Any]:
    msg: dict[str, Any] = {"jsonrpc": "2.0", "id": req_id, "method": method}
    if params is not None:
        msg["params"] = params
    reply = await server.handle(msg)
    assert isinstance(reply, dict) and "result" in reply, f"預期正常 JSON-RPC 回應，實際：{reply}"
    return reply["result"]


async def mcp_call_tool(
    server: PartInspectorMCPServer,
    name: str,
    arguments: dict[str, Any],
    req_id: int = 1,
) -> tuple[bool, dict[str, Any]]:
    res = await mcp_rpc(server, "tools/call", {"name": name, "arguments": arguments}, req_id=req_id)
    text = (res.get("content") or [{}])[0].get("text", "{}")
    data = json.loads(text)
    return (not bool(res.get("isError"))), data


def make_synthetic_image(size: tuple[int, int], *, use_scene_copy: bool = False) -> tuple[int, Path]:
    """在 data/uploads 建立測試照片並登記為 UploadedImage。"""
    settings = get_settings()
    uploads_dir = settings.data_path / "uploads"
    uploads_dir.mkdir(parents=True, exist_ok=True)
    rel_path = f"uploads/test_s5_{uuid4().hex[:8]}.png"
    full_path = settings.data_path / rel_path
    if use_scene_copy:
        src = settings.data_path / "tless/test_primesense/000002/rgb/000003.png"
        with Image.open(src) as im:
            im.convert("RGB").resize(size, Image.Resampling.BICUBIC).save(full_path)
    else:
        Image.new("RGB", size, (128, 128, 128)).save(full_path)

    from app.db.session import get_session_factory

    with get_session_factory()() as db:
        row = register_uploaded_image(db, rel_path)
        return int(row.image_id), full_path


def cleanup_uploaded_image_and_deps(db: Session, image_id: int, file_path: Path) -> None:
    """刪除暫存測試 UploadedImage 與連鎖檢驗／候選（保留 tool_call 與 approval 稽核紀錄，且寫入刪除日誌）。"""
    insp_ids = list(db.execute(select(Inspection.inspection_id).where(Inspection.image_id == image_id)).scalars().all())
    for iid in insp_ids:
        cleanup_inspection_and_deps(db, int(iid))
    img = db.get(UploadedImage, image_id)
    if img is not None:
        db.delete(img)
        commit_and_log(db, [("uploaded_image", image_id, "delete")])
    file_path.unlink(missing_ok=True)


def cleanup_inspection_and_deps(db: Session, inspection_id: int) -> None:
    """刪除暫存測試檢驗、偵測與孤立候選（絕不刪除 approval / tool_call，並完整寫入日誌）。"""
    settings = get_settings()
    dets = db.execute(select(Detection).where(Detection.inspection_id == inspection_id)).scalars().all()
    pending_logs: list[tuple[str, object, str]] = []
    cand_ids: set[int] = set()
    for d in dets:
        did = int(d.detection_id)
        if db.get(DetectionEmbeddingVits14, did) is not None:
            pending_logs.append(("detection_embedding_vits14", did, "delete"))
        for cid in db.execute(select(CandidateImage.candidate_id).where(CandidateImage.detection_id == did)).scalars().all():
            ic = int(cid)
            cand_ids.add(ic)
            pending_logs.append(("candidate_image", f"{ic}:{did}", "delete"))
        if d.mask_path:
            (settings.data_path / d.mask_path).unlink(missing_ok=True)
        pending_logs.append(("detection", did, "delete"))

    insp = db.get(Inspection, inspection_id)
    if insp is not None:
        db.delete(insp)
        pending_logs.append(("inspection", inspection_id, "delete"))
    db.flush()

    for cid in cand_ids:
        rem = db.execute(select(CandidateImage).where(CandidateImage.candidate_id == cid)).scalars().first()
        if rem is None:
            for ap in db.execute(select(Approval).where(Approval.candidate_id == cid)).scalars().all():
                ap.candidate_id = None
                pending_logs.append(("approval", int(ap.approval_id), "update"))
            db.flush()
            cand = db.get(Candidate, cid)
            if cand is not None:
                db.delete(cand)
                pending_logs.append(("candidate", cid, "delete"))
    if pending_logs:
        commit_and_log(db, pending_logs)


SCENE_REL_PATH = "tless/test_primesense/000002/rgb/000003.png"


def get_scene_image_id(db: Session) -> int:
    """登記（或取回）固定之 T-LESS 場景照並回傳其 image_id，避免硬編碼 image_id=1。

    全新匯入之資料庫只有類別樣本，沒有任何 UploadedImage；以資料集內之檔案路徑登記為冪等操作，
    不複製檔案，因此不需清除。
    """
    return int(register_uploaded_image(db, SCENE_REL_PATH).image_id)


def get_first_active_class_id(db: Session) -> int:
    """動態取得資料庫中第一個啟用中的零件類別編號，避免硬編碼 class_id。"""
    return int(
        db.execute(
            select(PartClass.class_id).where(PartClass.status == "active").order_by(PartClass.class_id.asc()).limit(1)
        ).scalar_one()
    )


def create_temp_candidate(db: Session, *, similarity: float, near_class_id: int | None = None) -> tuple[int, int, int, Path]:
    """依現有場景圖建立一組臨時檢驗／偵測／待核准候選供核准測試。"""
    if near_class_id is None:
        near_class_id = get_first_active_class_id(db)
    settings = get_settings()
    uploads_dir = settings.data_path / "uploads"
    uploads_dir.mkdir(parents=True, exist_ok=True)
    rel_path = f"uploads/test_cand_{uuid4().hex[:8]}.png"
    full_path = settings.data_path / rel_path
    src = settings.data_path / "tless/test_primesense/000002/rgb/000003.png"
    with Image.open(src) as im:
        im.convert("RGB").save(full_path)

    pending_logs: list[tuple[str, object, str]] = []
    img = UploadedImage(file_path=rel_path, width=720, height=540)
    db.add(img)
    db.flush()
    pending_logs.append(("uploaded_image", int(img.image_id), "insert"))

    insp = Inspection(image_id=int(img.image_id), list_id=None, result="mismatch")
    db.add(insp)
    db.flush()
    pending_logs.append(("inspection", int(insp.inspection_id), "insert"))

    det = Detection(
        inspection_id=int(insp.inspection_id),
        class_id=None,
        decision="unseen",
        similarity=round(similarity, 6),
        bbox_x=220,
        bbox_y=150,
        bbox_w=120,
        bbox_h=120,
        mask_path=None,
        find_mode="all",
    )
    db.add(det)
    db.flush()
    pending_logs.append(("detection", int(det.detection_id), "insert"))

    vec = [1.0 / (384.0 ** 0.5)] * 384
    db.add(DetectionEmbeddingVits14(detection_id=int(det.detection_id), embedding=vec))
    pending_logs.append(("detection_embedding_vits14", int(det.detection_id), "insert"))

    cand = Candidate(status="pending", nearest_class_id=near_class_id, nearest_similarity=similarity)
    db.add(cand)
    db.flush()
    pending_logs.append(("candidate", int(cand.candidate_id), "insert"))

    db.add(CandidateImage(candidate_id=int(cand.candidate_id), detection_id=int(det.detection_id)))
    pending_logs.append(("candidate_image", f"{cand.candidate_id}:{det.detection_id}", "insert"))
    commit_and_log(db, pending_logs)
    return int(cand.candidate_id), int(det.detection_id), int(img.image_id), full_path


def cleanup_created_class(db: Session, class_id: int) -> None:
    """刪除暫存測試核准後建立的類別、樣本與代表特徵並完整寫入日誌。"""
    settings = get_settings()
    pending_logs: list[tuple[str, object, str]] = []
    for c in db.execute(select(Candidate).where(Candidate.result_class_id == class_id)).scalars().all():
        c.result_class_id = None
        pending_logs.append(("candidate", int(c.candidate_id), "update"))
    for c in db.execute(select(Candidate).where(Candidate.nearest_class_id == class_id)).scalars().all():
        c.nearest_class_id = None
        pending_logs.append(("candidate", int(c.candidate_id), "update"))
    db.flush()

    samples = db.execute(select(SampleImage).where(SampleImage.class_id == class_id)).scalars().all()
    for s in samples:
        sid = int(s.sample_id)
        (settings.data_path / s.file_path).unlink(missing_ok=True)
        pending_logs.append(("sample_embedding_vits14", sid, "delete"))
        db.delete(s)
        pending_logs.append(("sample_image", sid, "delete"))
    db.flush()

    proto = db.get(ClassPrototypeVits14, class_id)
    if proto is not None:
        db.delete(proto)
        pending_logs.append(("class_prototype_vits14", class_id, "delete"))
    db.flush()

    pcls = db.get(PartClass, class_id)
    if pcls is not None:
        db.delete(pcls)
        pending_logs.append(("part_class", class_id, "delete"))
    if pending_logs:
        commit_and_log(db, pending_logs)


def cleanup_added_sample(db: Session, sample_id: int, class_id: int) -> None:
    """刪除暫存 add_sample 測試建立的樣本、重算代表特徵並完整寫入日誌。"""
    settings = get_settings()
    s = db.get(SampleImage, sample_id)
    if s is not None:
        pending_logs: list[tuple[str, object, str]] = []
        (settings.data_path / s.file_path).unlink(missing_ok=True)
        pending_logs.append(("sample_embedding_vits14", sample_id, "delete"))
        db.delete(s)
        pending_logs.append(("sample_image", sample_id, "delete"))
        db.flush()
        recompute_class_prototype(db, class_id, "dinov2_vits14", pending_logs)
        commit_and_log(db, pending_logs)


def make_rollback_session_factory(conn) -> sessionmaker[Session]:
    """建立僅 flush 不永久 commit 的 Session 工廠，用於安全模擬交易測試。"""
    class _NestedSession(Session):
        def commit(self) -> None:
            self.flush()

    return sessionmaker(bind=conn, class_=_NestedSession, autoflush=False, autocommit=False, expire_on_commit=False)
