"""階段 10 整合與單元測試：樣本刪除 T18、最後一張保護 T19、對話保留 T20、金鑰保護 T21 與 MCP 權限。"""

from __future__ import annotations

import asyncio

import numpy as np
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.agent.mcp_server import PartInspectorMCPServer
from app.config import get_settings
from app.db.models import (
    ClassPrototypeVits14,
    Conversation,
    ExpectedList,
    Inspection,
    Message,
    ModelEntry,
    ProviderCredential,
    SampleEmbeddingVits14,
    SampleImage,
    ToolCall,
)
from app.db.models.vectors import VECTOR_TABLES_BY_MODEL
from app.db.session import get_session_factory
from app.main import app
from app.services.chat import create_conversation_service
from app.services.sample_ops import add_detection_sample_service, recompute_class_prototype
from app.services.tool_audit import set_tool_enabled_service
from app.vision.classify import compute_class_prototype
from tests.stage5_helpers import (
    cleanup_created_class,
    cleanup_uploaded_image_and_deps,
    create_temp_candidate,
    get_first_active_class_id,
    get_scene_image_id,
    mcp_call_tool,
    mcp_rpc,
)


def test_t18_delete_sample_removes_all_vectors_and_recomputes_075() -> None:
    client = TestClient(app)
    sf = get_session_factory()
    settings = get_settings()
    img1: int | None = None
    path1 = None
    img2: int | None = None
    path2 = None
    new_cid: int | None = None
    try:
        with sf() as db:
            cand_id, _det1, img1, path1 = create_temp_candidate(db, similarity=0.45)
            r_app = client.post(f"/api/candidates/{cand_id}/approve")
            assert r_app.status_code == 200
            new_cid = int(r_app.json()["class_id"])

            cand2, det2, img2, path2 = create_temp_candidate(db, similarity=0.80, near_class_id=new_cid)
            added = add_detection_sample_service(db, det2, new_cid)
            del_sid = int(added["sample_id"])
            sample_row = db.get(SampleImage, del_sid)
            assert sample_row is not None and int(added["sample_count"]) == 2
            sample_file = settings.data_path / sample_row.file_path
            assert sample_file.is_file()

            # 補寫第二組向量表 (dinov2_vitb14) 與原型，確認刪除同時清除所有模型向量並移除孤立原型
            _s14, proto_s_tbl, _d14 = VECTOR_TABLES_BY_MODEL["dinov2_vits14"]
            emb_b_tbl, proto_b_tbl, _d_b = VECTOR_TABLES_BY_MODEL["dinov2_vitb14"]
            vec_b = np.zeros(768, dtype=np.float32)
            vec_b[0] = 1.0
            db.add(emb_b_tbl(sample_id=del_sid, embedding=vec_b.tolist()))
            db.flush()
            recompute_class_prototype(db, new_cid, "dinov2_vitb14", [])
            db.commit()

        resp = client.delete(f"/api/samples/{del_sid}")
        assert resp.status_code == 200
        body = resp.json()
        assert body["deleted"] is True and body["sample_count"] == 1
        assert body["threshold"] == pytest.approx(0.75)
        assert not sample_file.exists()
        with sf() as db:
            assert db.get(SampleImage, del_sid) is None
            for _mname, (s_tbl, _p_tbl, _d_tbl) in VECTOR_TABLES_BY_MODEL.items():
                assert db.get(s_tbl, del_sid) is None
            proto_s = db.get(proto_s_tbl, new_cid)
            assert proto_s is not None and int(proto_s.sample_count) == 1
            assert float(proto_s.threshold) == pytest.approx(0.75)
            # dinov2_vitb14 剩餘向量數為 0，應清理過期原型列
            assert db.get(proto_b_tbl, new_cid) is None
    finally:
        with sf() as db:
            if new_cid is not None:
                cleanup_created_class(db, new_cid)
            if img2 is not None and path2 is not None:
                cleanup_uploaded_image_and_deps(db, img2, path2)
            if img1 is not None and path1 is not None:
                cleanup_uploaded_image_and_deps(db, img1, path1)


def test_t18_dataset_source_file_preserved_and_identical_loo_cap() -> None:
    same = np.array([[1.0, 0.0, 0.0], [1.0, 0.0, 0.0]], dtype=np.float32)
    _proto, capped_thr = compute_class_prototype(same)
    assert capped_thr == pytest.approx(0.90)

    client = TestClient(app)
    sf = get_session_factory()
    keep_rel = "tless/_pytest_keep_dataset_sample.png"
    keep_abs = get_settings().data_path / keep_rel
    ds_sid: int | None = None
    target_cid: int | None = None
    try:
        keep_abs.parent.mkdir(parents=True, exist_ok=True)
        keep_abs.write_bytes(b"keep-dataset-png")

        with sf() as db:
            target_cid = get_first_active_class_id(db)
            before_cnt = int(
                db.execute(select(func.count()).select_from(SampleImage).where(SampleImage.class_id == target_cid)).scalar_one()
            )
            ds_sample = SampleImage(class_id=target_cid, file_path=keep_rel, source="dataset")
            db.add(ds_sample)
            db.flush()
            ds_sid = int(ds_sample.sample_id)
            vec = np.zeros(384, dtype=np.float32)
            vec[0] = 1.0
            db.add(SampleEmbeddingVits14(sample_id=ds_sid, embedding=vec.tolist()))
            db.commit()

        resp = client.delete(f"/api/samples/{ds_sid}")
        assert resp.status_code == 200
        assert resp.json()["sample_count"] == before_cnt
        assert keep_abs.is_file(), "source='dataset' 樣本刪除不得移除原始資料檔"
    finally:
        keep_abs.unlink(missing_ok=True)
        with sf() as db:
            if ds_sid is not None:
                for row in (db.get(SampleEmbeddingVits14, ds_sid), db.get(SampleImage, ds_sid)):
                    if row is not None:
                        db.delete(row)
                db.flush()
            if target_cid is not None:
                recompute_class_prototype(db, target_cid, "dinov2_vits14", [])
            db.commit()


def test_t19_delete_last_sample_refused() -> None:
    client = TestClient(app)
    sf = get_session_factory()
    img_id: int | None = None
    img_path = None
    new_class_id: int | None = None
    try:
        with sf() as db:
            cand_id, _det_id, img_id, img_path = create_temp_candidate(db, similarity=0.45)
        r_app = client.post(f"/api/candidates/{cand_id}/approve")
        assert r_app.status_code == 200
        new_class_id = int(r_app.json()["class_id"])
        with sf() as db:
            only_sid = int(
                db.execute(select(SampleImage.sample_id).where(SampleImage.class_id == new_class_id)).scalar_one()
            )
        r_del = client.delete(f"/api/samples/{only_sid}")
        assert r_del.status_code == 409
        err = r_del.json()
        assert err["code"] == "last_sample_cannot_delete" and err["message"] and err["hint"]
        with sf() as db:
            assert db.get(SampleImage, only_sid) is not None
            assert db.get(SampleEmbeddingVits14, only_sid) is not None
            proto = db.get(ClassPrototypeVits14, new_class_id)
            assert proto is not None and int(proto.sample_count) == 1
    finally:
        with sf() as db:
            if new_class_id is not None:
                cleanup_created_class(db, new_class_id)
            if img_id is not None and img_path is not None:
                cleanup_uploaded_image_and_deps(db, img_id, img_path)


def test_t20_t21_and_delete_not_exposed_to_mcp() -> None:
    client = TestClient(app)
    sf = get_session_factory()
    server = PartInspectorMCPServer()
    listed = asyncio.run(mcp_rpc(server, "tools/list", req_id=1))
    tool_names = {t["name"] for t in listed["tools"]}
    assert tool_names.isdisjoint({"delete_sample", "delete_conversation", "delete_provider_key"})
    assert len(tool_names) == 9

    cid: int | None = None
    mid: int | None = None
    iid: int | None = None
    tid: int | None = None
    try:
        with sf() as db:
            scene_id = get_scene_image_id(db)
            conv = create_conversation_service(db)
            cid = int(conv["conversation_id"])
            msg = Message(conversation_id=cid, role="user", content="t20 check")
            db.add(msg)
            db.flush()
            mid = int(msg.message_id)
            insp = Inspection(image_id=scene_id, message_id=mid, result="undetermined")
            tc = ToolCall(message_id=mid, tool_name="locate_parts", attempt_no=1, arguments={}, status="ok")
            db.add_all([insp, tc])
            db.commit()
            iid, tid = int(insp.inspection_id), int(tc.call_id)

        assert client.delete(f"/api/conversations/{cid}").status_code == 200
        with sf() as db:
            assert db.get(Conversation, cid) is None and db.get(Message, mid) is None
            assert db.get(Inspection, iid).message_id is None
            assert db.get(ToolCall, tid).message_id is None
    finally:
        with sf() as db:
            if iid is not None and db.get(Inspection, iid) is not None:
                db.delete(db.get(Inspection, iid))
            if tid is not None and db.get(ToolCall, tid) is not None:
                db.delete(db.get(ToolCall, tid))
            if cid is not None and db.get(Conversation, cid) is not None:
                db.delete(db.get(Conversation, cid))
            db.commit()

    created_haiku_id: int | None = None
    created_cred = False
    with sf() as db:
        orig_active = db.execute(select(ModelEntry.model_id).where(ModelEntry.kind == "chat", ModelEntry.is_active.is_(True))).scalar_one_or_none()
        if db.get(ProviderCredential, "anthropic") is None:
            db.add(ProviderCredential(provider="anthropic", key_encrypted=b"pytest-fake-encrypted-key"))
            db.flush()
            created_cred = True
        haiku = db.execute(select(ModelEntry).where(ModelEntry.provider == "anthropic", ModelEntry.kind == "chat").limit(1)).scalars().first()
        if haiku is None:
            haiku = ModelEntry(provider="anthropic", name="_pytest-t21-haiku", kind="chat", supports_tools=True, is_active=False)
            db.add(haiku)
            db.flush()
            created_haiku_id = int(haiku.model_id)
        haiku_id = int(haiku.model_id)
        db.commit()

    try:
        assert client.post(f"/api/models/{haiku_id}/activate", json={"confirm_recompute": False}).status_code == 200
        r_blk = client.delete("/api/providers/anthropic/key")
        assert r_blk.status_code == 409 and r_blk.json()["code"] == "active_model_key_cannot_delete"
    finally:
        if orig_active is not None:
            r_restore = client.post(f"/api/models/{int(orig_active)}/activate", json={"confirm_recompute": False})
            assert r_restore.status_code == 200 and r_restore.json()["is_active"] is True
        with sf() as db:
            if orig_active is None and (h_row := db.get(ModelEntry, haiku_id)) is not None:
                h_row.is_active = False
            if created_haiku_id is not None and (c_row := db.get(ModelEntry, created_haiku_id)) is not None:
                db.delete(c_row)
                db.flush()
            if created_cred and (cred_row := db.get(ProviderCredential, "anthropic")) is not None:
                db.delete(cred_row)
            db.commit()
            if orig_active is not None:
                active_now = int(db.execute(select(ModelEntry.model_id).where(ModelEntry.kind == "chat", ModelEntry.is_active.is_(True))).scalar_one())
                assert active_now == int(orig_active)


def test_t10_disabled_expected_list_cannot_be_bypassed_via_classify_parts() -> None:
    sf = get_session_factory()
    server = PartInspectorMCPServer()
    bound_img_id, bound_img_path = None, None
    img_id, img_path = None, None
    try:
        with sf() as db:
            w2_id = int(db.execute(select(ExpectedList.list_id).where(ExpectedList.code == "W-0002")).scalar_one())
            _bc, _bd, bound_img_id, bound_img_path = create_temp_candidate(db, similarity=0.45)
            bound_insp = db.execute(select(Inspection).where(Inspection.image_id == bound_img_id)).scalar_one()
            bound_insp.list_id = w2_id
            bound_insp_id = int(bound_insp.inspection_id)
            db.commit()
            assert db.get(Inspection, bound_insp_id).list_id == w2_id
            set_tool_enabled_service(db, "get_expected_list", enabled=False)

        ok_blk, res_blk = asyncio.run(
            mcp_call_tool(server, "classify_parts", {"inspection_id": bound_insp_id, "expected_list_code": "W-0002"}, req_id=101)
        )
        assert not ok_blk and ("tool_disabled" in str(res_blk) or "停用" in str(res_blk)) and "expected_counts" not in str(res_blk)

        ok_bound, res_bound = asyncio.run(mcp_call_tool(server, "classify_parts", {"inspection_id": bound_insp_id}, req_id=102))
        assert not ok_bound and ("tool_disabled" in str(res_bound) or "停用" in str(res_bound)) and "expected_counts" not in str(res_bound)

        with sf() as db:
            _cid, _did, img_id, img_path = create_temp_candidate(db, similarity=0.45)
            temp_id = int(db.execute(select(Inspection.inspection_id).where(Inspection.image_id == img_id)).scalar_one())
            assert db.get(Inspection, temp_id).list_id is None
        ok_plain, res_plain = asyncio.run(mcp_call_tool(server, "classify_parts", {"inspection_id": temp_id}, req_id=103))
        assert ok_plain and res_plain["inspection_id"] == temp_id and res_plain["list_id"] is None and res_plain["expected_counts"] is None
    finally:
        with sf() as db:
            set_tool_enabled_service(db, "get_expected_list", enabled=True)
            for iid_u, p_u in ((img_id, img_path), (bound_img_id, bound_img_path)):
                if iid_u is not None and p_u is not None:
                    cleanup_uploaded_image_and_deps(db, iid_u, p_u)
