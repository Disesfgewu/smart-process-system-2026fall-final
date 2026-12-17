"""階段 9：模型設定、金鑰加密、三家服務模型清單、切換、補算確認與評測同步測試。"""

from __future__ import annotations

import asyncio
import time

from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.config import get_settings
from app.db.models import Candidate, EvalResult, EvalRun, EvalTask, Inspection, ModelEntry, ProviderCredential, UploadedImage
from app.db.session import get_engine, get_session_factory
from app.main import app
from app.services.approval import wait_for_approval
from app.services.eval_tasks import cleanup_eval_side_effects, finalize_stale_eval_runs, sync_eval_tasks
from app.services.evaluation import _run_eval_suite, get_model_evaluation_service
from app.services.model_listing import list_models_service
from app.services.tool_audit import ToolExecutionContext, use_tool_context
from tests.stage5_helpers import make_rollback_session_factory


def _assert_no_secrets_leaked(secrets: list[str], extra_payloads: list[str]) -> None:
    log_path = get_settings().log_path / "app.log"
    full_log = log_path.read_text(encoding="utf-8", errors="ignore") if log_path.is_file() else ""
    for sec in secrets:
        clean = sec.strip()
        if not clean:
            continue
        assert clean not in full_log, f"發現金鑰字串出現在 {log_path}"
        for text in extra_payloads:
            assert clean not in text, "發現金鑰字串出現在 HTTP 回應"


def test_missing_encryption_key_refuses_save() -> None:
    settings = get_settings()
    orig_key = settings.app_encryption_key
    client = TestClient(app)
    sf = get_session_factory()
    with sf() as db:
        cred_before = db.get(ProviderCredential, "anthropic")
        enc_before = bytes(cred_before.key_encrypted) if cred_before is not None else None

    try:
        object.__setattr__(settings, "app_encryption_key", "")
        resp = client.put("/api/providers/anthropic/key", json={"api_key": "sk-ant-test-temp-key-123"})
        assert resp.status_code == 500
        body = resp.json()
        assert body["code"] == "missing_encryption_key"
        assert body["message"]
        assert body["hint"]
        with sf() as db:
            cred_after = db.get(ProviderCredential, "anthropic")
            enc_after = bytes(cred_after.key_encrypted) if cred_after is not None else None
            assert enc_after == enc_before
    finally:
        object.__setattr__(settings, "app_encryption_key", orig_key)


def test_auto_reject_write_for_eval() -> None:
    ctx = ToolExecutionContext(message_id=None, auto_reject_write=True)

    async def _run():
        with use_tool_context(ctx):
            return await wait_for_approval(999999, timeout_seconds=5.0)

    assert asyncio.run(_run()) is False


def test_eval_tasks_sync_and_image_recompute_confirm() -> None:
    sf = get_session_factory()
    with sf() as db:
        sync_eval_tasks(db)
        rows = db.execute(select(EvalTask).order_by(EvalTask.task_id.asc())).scalars().all()
        assert len(rows) == 40
        assert all(sum(r.task_type == kind for r in rows) == 8
                   for kind in ("single", "multi", "write", "refuse", "recover"))
        assert {str(r.task_type) for r in rows} == {"single", "multi", "write", "refuse", "recover"}
        vitb = db.execute(
            select(ModelEntry).where(ModelEntry.kind == "image_feature", ModelEntry.name == "dinov2_vitb14")
        ).scalars().first()
        assert vitb is not None
        vitb_id = int(vitb.model_id)

    client = TestClient(app)
    resp = client.post(f"/api/models/{vitb_id}/activate", json={"confirm_recompute": False})
    assert resp.status_code == 400
    assert resp.json()["code"] == "image_model_confirm_required"


def test_eval_error_marks_finished_at_and_scoped_cleanup() -> None:
    with get_engine().connect() as conn:
        tx = conn.begin()
        try:
            rb_sf = make_rollback_session_factory(conn)
            with rb_sf() as db:
                img = UploadedImage(file_path="tmp/eval_scope_test.png", width=100, height=100)
                db.add(img)
                db.flush()
                concurrent_insp = Inspection(image_id=int(img.image_id), result="undetermined")
                eval_insp = Inspection(image_id=int(img.image_id), result="undetermined")
                concurrent_cand = Candidate(status="pending")
                eval_cand = Candidate(status="pending")
                db.add_all([concurrent_insp, eval_insp, concurrent_cand, eval_cand])
                db.flush()
                c_insp_id = int(concurrent_insp.inspection_id)
                e_insp_id = int(eval_insp.inspection_id)
                c_cand_id = int(concurrent_cand.candidate_id)
                e_cand_id = int(eval_cand.candidate_id)

                cleanup_eval_side_effects(db, inspection_ids=[e_insp_id], candidate_ids=[e_cand_id])
                assert db.get(Inspection, e_insp_id) is None
                assert db.get(Candidate, e_cand_id) is None
                assert db.get(Inspection, c_insp_id) is not None
                assert db.get(Candidate, c_cand_id) is not None

                target_chat = db.execute(
                    select(ModelEntry).where(ModelEntry.kind == "chat", ModelEntry.provider.is_(None)).order_by(ModelEntry.model_id.asc()).limit(1)
                ).scalar_one_or_none()
                if target_chat is None:
                    target_chat = ModelEntry(provider=None, name="_pytest-local-chat", kind="chat", supports_tools=True, is_active=False)
                    db.add(target_chat)
                    db.flush()
                target_mid = int(target_chat.model_id)
                task1_id = int(db.execute(select(EvalTask.task_id).order_by(EvalTask.task_id.asc()).limit(1)).scalar_one())
                err_run = EvalRun(model_id=target_mid, with_skills=True)
                partial_run = EvalRun(model_id=target_mid, with_skills=True)
                db.add_all([err_run, partial_run])
                db.flush()
                err_run_id = int(err_run.run_id)
                partial_run_id = int(partial_run.run_id)
                db.add(EvalResult(run_id=partial_run_id, task_id=task1_id, tool_correct=True, completed=True, latency_ms=120, trace={}))
                db.flush()

            asyncio.run(_run_eval_suite(rb_sf, run_id=err_run_id, model_id=999999, model_name="nonexistent", with_skills=True))
            with rb_sf() as db:
                err_row = db.get(EvalRun, err_run_id)
                assert err_row is not None and err_row.finished_at is not None
                assert finalize_stale_eval_runs(db) >= 1
                partial_eval = get_model_evaluation_service(db, target_mid)
                assert partial_eval["evaluated"] is False
                assert partial_eval["incomplete"] is True
                assert partial_eval["metrics"] is None
                listed = list_models_service(db, provider="local")
                item = next(m for m in listed["items"] if m["model_id"] == target_mid)
                assert item["evaluated"] is False
        finally:
            tx.rollback()


def test_live_providers_keys_listing_delete_guard_and_eval_empty() -> None:
    settings = get_settings()
    client = TestClient(app)
    sf = get_session_factory()

    with sf() as db:
        orig_active_chat = db.execute(
            select(ModelEntry.model_id).where(ModelEntry.kind == "chat", ModelEntry.is_active.is_(True))
        ).scalar_one_or_none()
        orig_active_text = db.execute(
            select(ModelEntry.model_id).where(ModelEntry.kind == "text_embedding", ModelEntry.is_active.is_(True))
        ).scalar_one_or_none()
        orig_creds = {
            str(r.provider): (bytes(r.key_encrypted), r.saved_at)
            for r in db.execute(select(ProviderCredential)).scalars().all()
        }
        orig_cred_providers = set(orig_creds.keys())

    payloads: list[str] = []
    real_keys = [settings.anthropic_api_key, settings.google_api_key, settings.nvidia_api_key]
    invalid_tok = "sk-ant-invalid-stage9-test-000"

    try:
        # 1. T11 儲存三家真實金鑰並讀取可用模型（驗證結構化欄位與 listed_at 更新）
        for prov, key_val in (
            ("anthropic", settings.anthropic_api_key),
            ("google", settings.google_api_key),
            ("nvidia", settings.nvidia_api_key),
        ):
            r_put = client.put(f"/api/providers/{prov}/key", json={"api_key": key_val})
            assert r_put.status_code == 200
            assert r_put.json()["has_key"] is True
            payloads.append(r_put.text)

            r_ref = client.post(f"/api/providers/{prov}/models/refresh")
            assert r_ref.status_code == 200
            payloads.append(r_ref.text)
            items = r_ref.json()["items"]
            names = [m["name"] for m in items]
            assert len(names) >= 3
            assert all("source_label" not in m for m in items)
            if prov == "anthropic":
                assert "claude-haiku-5-5" in names
                assert "claude-sonnet-5-5" in names
            elif prov == "google":
                assert "gemini-3.5-flash-lite" in names
                assert all(m["supports_tools"] is None for m in items if m["kind"] == "chat")
            elif prov == "nvidia":
                assert any(m["kind"] == "text_embedding" for m in items)

        # 驗證 listed_at 於重新讀取後確實推進
        with sf() as db:
            before_listed = max(
                r.listed_at for r in db.execute(select(ModelEntry).where(ModelEntry.provider == "anthropic")).scalars().all()
            )
            anth_count_before = int(
                db.execute(select(func.count()).select_from(ModelEntry).where(ModelEntry.provider == "anthropic")).scalar_one()
            )
            enc_before = bytes(db.get(ProviderCredential, "anthropic").key_encrypted)
        time.sleep(0.05)
        r_ref2 = client.post("/api/providers/anthropic/models/refresh")
        assert r_ref2.status_code == 200
        with sf() as db:
            after_listed = max(
                r.listed_at for r in db.execute(select(ModelEntry).where(ModelEntry.provider == "anthropic")).scalars().all()
            )
            assert after_listed > before_listed

        # 2. T12：以無效金鑰更換既有金鑰 -> 400 且不覆蓋既有密文與模型清單筆數
        put_bad = client.put("/api/providers/anthropic/key", json={"api_key": invalid_tok})
        assert put_bad.status_code == 400
        assert put_bad.json()["code"] == "invalid_provider_key"
        with sf() as db:
            enc_after = bytes(db.get(ProviderCredential, "anthropic").key_encrypted)
            anth_count_after = int(
                db.execute(select(func.count()).select_from(ModelEntry).where(ModelEntry.provider == "anthropic")).scalar_one()
            )
            assert enc_after == enc_before
            assert anth_count_after == anth_count_before

        # 3. 確認 GET /api/providers 不含金鑰且 ?poll=1 不重複記錄日誌
        r_provs = client.get("/api/providers")
        assert r_provs.status_code == 200
        payloads.append(r_provs.text)
        assert all("key_encrypted" not in it and "api_key" not in it for it in r_provs.json()["items"])

        log_file = settings.log_path / "app.log"
        size_before = log_file.stat().st_size if log_file.is_file() else 0
        r_poll = client.get("/api/models/image-feature/status?poll=1")
        assert r_poll.status_code == 200
        assert "error_code" in r_poll.json()
        if log_file.is_file():
            appended = log_file.read_text(encoding="utf-8", errors="ignore")[size_before:]
            assert "API GET /api/models/image-feature/status" not in appended

        # 4. 未評測模型回傳空評測指標 + 檢查 unavailable_code 代碼欄位
        r_models = client.get("/api/models", params={"kind": "chat", "provider": "anthropic"})
        assert r_models.status_code == 200
        sources = r_models.json()["text_embedding_sources"]
        assert all("unavailable_code" in s and "unavailable_reason" not in s for s in sources)
        haiku = next(m for m in r_models.json()["items"] if m["name"] == "claude-haiku-5-5")
        haiku_id = int(haiku["model_id"])
        r_eval = client.get(f"/api/models/{haiku_id}/evaluation")
        assert r_eval.status_code == 200
        if not r_eval.json()["evaluated"]:
            assert r_eval.json()["metrics"] is None

        # 5. T21：使用中模型所屬服務的金鑰不可移除
        r_act = client.post(f"/api/models/{haiku_id}/activate", json={"confirm_recompute": False})
        assert r_act.status_code == 200
        r_del_blocked = client.delete("/api/providers/anthropic/key")
        assert r_del_blocked.status_code == 409
        assert r_del_blocked.json()["code"] == "active_model_key_cannot_delete"

        _assert_no_secrets_leaked([*real_keys, invalid_tok], payloads)
    finally:
        if orig_active_chat is not None:
            client.post(f"/api/models/{orig_active_chat}/activate", json={"confirm_recompute": False})
        with sf() as db:
            if orig_active_chat is None:
                for row in db.execute(select(ModelEntry).where(ModelEntry.kind == "chat")).scalars().all():
                    row.is_active = False
            for row in db.execute(select(ModelEntry).where(ModelEntry.kind == "text_embedding")).scalars().all():
                row.is_active = orig_active_text is not None and int(row.model_id) == orig_active_text
            for prov, (enc, saved_at) in orig_creds.items():
                cred = db.get(ProviderCredential, prov)
                if cred is not None:
                    cred.key_encrypted, cred.saved_at = enc, saved_at
            db.commit()
        for prov in ("anthropic", "google", "nvidia"):
            if prov not in orig_cred_providers:
                client.delete(f"/api/providers/{prov}/key")


def test_five_type_aggregation_unit():
    from types import SimpleNamespace
    from app.services.eval_checks import aggregate_task_types, TASK_TYPE_ORDER
    rows = [(SimpleNamespace(tool_correct=i != 0, completed=i < 6, latency_ms=100), kind)
            for kind in TASK_TYPE_ORDER for i in range(8)]
    result = aggregate_task_types(rows)
    assert [r["task_type"] for r in result] == list(TASK_TYPE_ORDER)
    for row in result:
        assert row["total"] == 8
        assert row["tool_correct_count"] == 7 and row["completed_count"] == 6
        assert row["tool_accuracy"] == 7 / 8 and row["completion_rate"] == 6 / 8
        assert row["tool_correct"] is False and row["completed"] is False
