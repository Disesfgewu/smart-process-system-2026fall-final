"""階段 7 新類別核准 API、合併與拒絕流程與前端規範整合測試。"""

from __future__ import annotations

import re
from pathlib import Path
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.applog import request_id_var
from app.db.models import (
    Approval,
    Candidate,
    CandidateImage,
    ClassPrototypeVits14,
    Detection,
    DetectionEmbeddingVits14,
    ExpectedList,
    Inspection,
    PartClass,
    SampleImage,
    ToolCall,
    UploadedImage,
)
from app.db.session import get_db, get_engine, get_session_factory
from app.errors import ERR_APPROVAL_DENIED, AppError
from app.main import app
from app.services.candidate import merge_candidate_service
from app.services.inspection_classify import commit_and_log
from app.services.sample_ops import recompute_class_prototype
from tests.stage5_helpers import (
    cleanup_added_sample,
    cleanup_created_class,
    cleanup_uploaded_image_and_deps,
    create_temp_candidate,
    make_rollback_session_factory,
)

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_stage7_candidates_list_filter_detail_and_validation() -> None:
    tok = request_id_var.set("pytest-s7-query")
    sf = get_session_factory()
    cleanup_imgs: list[tuple[int, Path]] = []
    try:
        with sf() as db:
            active_cid = int(
                db.execute(
                    select(PartClass.class_id).where(PartClass.status == "active").order_by(PartClass.class_id.asc())
                )
                .scalars()
                .first()
            )
            c1, d1, img1, path1 = create_temp_candidate(db, similarity=0.61, near_class_id=active_cid)
            cleanup_imgs.append((img1, path1))

            # Assign an existing ExpectedList to inspection of d1 so source_expected_code is populated
            el = db.execute(select(ExpectedList).order_by(ExpectedList.list_id.asc())).scalars().first()
            det1 = db.get(Detection, d1)
            insp1 = db.get(Inspection, int(det1.inspection_id))
            insp1.list_id = int(el.list_id) if el is not None else None
            commit_and_log(db, [("inspection", int(insp1.inspection_id), "update")])

            # Create a second candidate marked as merged to verify status filters & counts
            c2, _d2, img2, path2 = create_temp_candidate(db, similarity=0.88, near_class_id=active_cid)
            cleanup_imgs.append((img2, path2))
            cand2 = db.get(Candidate, c2)
            cand2.status = "merged"
            cand2.result_class_id = active_cid
            commit_and_log(db, [("candidate", c2, "update")])

        with TestClient(app) as client:
            bad = client.get("/api/candidates?status=unknown_tab")
            assert bad.status_code == 400
            assert bad.json()["code"] == "invalid_candidate_status"

            res_pending = client.get("/api/candidates?status=pending&page=1&page_size=20")
            assert res_pending.status_code == 200, res_pending.text
            pdata = res_pending.json()
            assert pdata["counts"]["pending"] >= 1
            assert pdata["counts"]["closed"] >= 1
            assert pdata["counts"]["all"] >= 2
            row1 = next(r for r in pdata["items"] if r["candidate_id"] == c1)
            assert row1["image_count"] == 1
            assert row1["preview_image_url"] and row1["preview_image_url"].startswith("/api/files/")
            assert row1["preview_bbox"] == [220, 150, 120, 120]
            if el is not None:
                assert row1["source_expected_code"] == el.code

            res_closed = client.get("/api/candidates?status=closed")
            assert res_closed.status_code == 200
            closed_ids = [r["candidate_id"] for r in res_closed.json()["items"]]
            assert c2 in closed_ids and c1 not in closed_ids

            det_res = client.get(f"/api/candidates/{c1}")
            assert det_res.status_code == 200, det_res.text
            ddata = det_res.json()
            assert ddata["candidate_id"] == c1
            assert ddata["next_class_id"] >= active_cid
            assert len(ddata["images"]) == 1
            assert 1 <= len(ddata["nearest_classes"]) <= 3
            assert ddata["nearest_classes"][0]["level"] in ("very_similar", "somewhat_similar", "not_similar")

            missing = client.get("/api/candidates/9999999")
            assert missing.status_code == 404
    finally:
        with sf() as db:
            for iid, path in cleanup_imgs:
                cleanup_uploaded_image_and_deps(db, iid, path)
        request_id_var.reset(tok)


def test_stage7_approve_merge_reject_and_approval_sync() -> None:
    tok = request_id_var.set("pytest-s7-actions")
    sf = get_session_factory()
    cleanup_imgs: list[tuple[int, Path]] = []
    created_class_id: int | None = None
    merged_sample_ids: list[int] = []
    merged_target_cid: int | None = None
    syn_calls: list[int] = []
    syn_approvals: list[int] = []
    try:
        with sf() as db:
            before_active_cls = int(
                db.execute(select(func.count()).select_from(PartClass).where(PartClass.status == "active")).scalar_one()
            )
            active_cid = int(
                db.execute(
                    select(PartClass.class_id).where(PartClass.status == "active").order_by(PartClass.class_id.asc())
                )
                .scalars()
                .first()
            )
            merged_target_cid = active_cid
            before_samples = int(
                db.execute(select(func.count()).select_from(SampleImage).where(SampleImage.class_id == active_cid)).scalar_one()
            )
            cand_app, _d_a, img_a, path_a = create_temp_candidate(db, similarity=0.52, near_class_id=active_cid)
            cleanup_imgs.append((img_a, path_a))
            cand_mrg, _d_m, img_m, path_m = create_temp_candidate(db, similarity=0.91, near_class_id=active_cid)
            cleanup_imgs.append((img_m, path_m))
            cand_rej, _d_r, img_r, path_r = create_temp_candidate(db, similarity=0.45, near_class_id=active_cid)
            cleanup_imgs.append((img_r, path_r))

            for cid, tid_holder in ((cand_app, "app"), (cand_rej, "rej")):
                tc = ToolCall(
                    message_id=None,
                    tool_name="propose_class",
                    attempt_no=1,
                    arguments={"candidate_id": cid},
                    status="held",
                )
                db.add(tc)
                db.flush()
                syn_calls.append(int(tc.call_id))
                ap = Approval(call_id=int(tc.call_id), candidate_id=cid, action="create_class", status="pending")
                db.add(ap)
                db.flush()
                syn_approvals.append(int(ap.approval_id))
            commit_and_log(
                db,
                [("tool_call", cid, "insert") for cid in syn_calls]
                + [("approval", aid, "insert") for aid in syn_approvals],
            )

        with TestClient(app) as client:
            r_app = client.post(f"/api/candidates/{cand_app}/approve")
            assert r_app.status_code == 200, r_app.text
            app_body = r_app.json()
            assert app_body["status"] == "approved"
            created_class_id = int(app_body["class_id"])
            assert app_body["sample_count"] == 1

            r_dup = client.post(f"/api/candidates/{cand_app}/reject")
            assert r_dup.status_code == 409
            assert r_dup.json()["code"] == "candidate_already_decided"

            r_mrg = client.post(f"/api/candidates/{cand_mrg}/merge", json={"class_id": active_cid})
            assert r_mrg.status_code == 200, r_mrg.text
            mrg_body = r_mrg.json()
            assert mrg_body["status"] == "merged"
            assert mrg_body["class_id"] == active_cid
            assert mrg_body["sample_count"] == before_samples + 1
            merged_sample_ids = [int(sid) for sid in mrg_body["sample_ids"]]

            with sf() as db:
                total_cls_before_rej = int(db.execute(select(func.count()).select_from(PartClass)).scalar_one())
                total_smp_before_rej = int(db.execute(select(func.count()).select_from(SampleImage)).scalar_one())

            r_rej = client.post(f"/api/candidates/{cand_rej}/reject")
            assert r_rej.status_code == 200, r_rej.text
            assert r_rej.json()["status"] == "rejected"

            health = client.get("/api/health").json()
            assert health["class_count"] == before_active_cls + 1

        with sf() as db:
            assert int(db.execute(select(func.count()).select_from(PartClass)).scalar_one()) == total_cls_before_rej
            assert int(db.execute(select(func.count()).select_from(SampleImage)).scalar_one()) == total_smp_before_rej
            ap_app, ap_rej = db.get(Approval, syn_approvals[0]), db.get(Approval, syn_approvals[1])
            tc_app, tc_rej = db.get(ToolCall, syn_calls[0]), db.get(ToolCall, syn_calls[1])
            assert ap_app is not None and ap_app.status == "approved"
            assert tc_app is not None and tc_app.status == "ok"
            assert ap_rej is not None and ap_rej.status == "rejected"
            assert tc_rej is not None and tc_rej.status == "denied" and tc_rej.error_reason == ERR_APPROVAL_DENIED.message
            proto = db.get(ClassPrototypeVits14, active_cid)
            assert proto is not None and int(proto.sample_count) == before_samples + 1

        # Verify no_merge_target (400) inside an isolated rolled-back DB transaction
        with get_engine().connect() as conn:
            tx = conn.begin()
            rb_db = make_rollback_session_factory(conn)()
            temp_upload_path: Path | None = None
            try:
                cand_nm, _dn, _in, temp_upload_path = create_temp_candidate(
                    rb_db, similarity=0.3, near_class_id=active_cid
                )
                rb_cand = rb_db.get(Candidate, cand_nm)
                assert rb_cand is not None
                rb_cand.nearest_class_id = None
                rb_db.query(ClassPrototypeVits14).delete()
                rb_db.flush()
                try:
                    merge_candidate_service(rb_db, cand_nm)
                    raise AssertionError("預期應拋出 no_merge_target")
                except AppError as exc:
                    assert exc.code == "no_merge_target" and exc.status_code == 400
            finally:
                if temp_upload_path is not None:
                    temp_upload_path.unlink(missing_ok=True)
                rb_db.close()
                tx.rollback()
    finally:
        with sf() as db:
            pending_audit_logs: list[tuple[str, object, str]] = []
            for aid in syn_approvals:
                ap = db.get(Approval, aid)
                if ap is not None:
                    db.delete(ap)
                    pending_audit_logs.append(("approval", aid, "delete"))
            db.flush()
            for tid in syn_calls:
                tc = db.get(ToolCall, tid)
                if tc is not None:
                    db.delete(tc)
                    pending_audit_logs.append(("tool_call", tid, "delete"))
            if pending_audit_logs:
                commit_and_log(db, pending_audit_logs)
            if created_class_id is not None:
                cleanup_created_class(db, created_class_id)
            if merged_target_cid is not None:
                for sid in merged_sample_ids:
                    cleanup_added_sample(db, sid, merged_target_cid)
            for iid, path in cleanup_imgs:
                cleanup_uploaded_image_and_deps(db, iid, path)
        request_id_var.reset(tok)


def test_stage7_line_limits_and_frontend_rules() -> None:
    files = [
        REPO_ROOT / "backend/app/errors.py",
        REPO_ROOT / "backend/app/api/candidates.py",
        REPO_ROOT / "backend/app/services/candidate.py",
        REPO_ROOT / "backend/app/services/candidate_queries.py",
        REPO_ROOT / "backend/tests/test_stage7_candidates.py",
        REPO_ROOT / "frontend/src/styles/candidates.css",
        REPO_ROOT / "frontend/src/api/candidates.ts",
        REPO_ROOT / "frontend/src/i18n/candidates.ts",
        REPO_ROOT / "frontend/src/hooks/useCandidatesPage.ts",
        REPO_ROOT / "frontend/src/components/CandidateDetailPanel.tsx",
        REPO_ROOT / "frontend/src/pages/CandidatesPage.tsx",
    ]
    for fp in files:
        line_count = len(fp.read_text(encoding="utf-8").splitlines())
        assert line_count < 300, f"{fp} exceeds 300 lines: {line_count}"

    api_src = (REPO_ROOT / "backend/app/api/candidates.py").read_text(encoding="utf-8")
    assert "db.add" not in api_src and "db.delete" not in api_src and "db.commit" not in api_src

    cjk_re = re.compile(r"[\u4e00-\u9fff]")
    hex_re = re.compile(r"#[0-9a-fA-F]{3,8}")
    for fp in [
        REPO_ROOT / "frontend/src/components/CandidateDetailPanel.tsx",
        REPO_ROOT / "frontend/src/pages/CandidatesPage.tsx",
    ]:
        src = fp.read_text(encoding="utf-8")
        assert "style=" not in src, f"inline style= found in {fp}"
        assert not hex_re.search(src), f"hardcoded hex color in {fp}"
        assert not cjk_re.search(src), f"hardcoded CJK text in {fp}"

    css_src = (REPO_ROOT / "frontend/src/styles/candidates.css").read_text(encoding="utf-8")
    assert not hex_re.search(css_src), "hardcoded hex color found in candidates.css"
