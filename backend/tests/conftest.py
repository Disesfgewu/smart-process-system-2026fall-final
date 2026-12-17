"""全測試共用的資料庫前後還原 fixture，確保 pytest 執行後不留測試痕跡（N2）。"""

from __future__ import annotations

import pytest
from sqlalchemy import func, select, text

from app.db.models import Approval, EvalResult, EvalRun, ModelEntry, ProviderCredential, ToolCall
from app.db.session import get_session_factory


@pytest.fixture(scope="session", autouse=True)
def _preserve_database_state():
    """於整套測試前後記錄稽核表最大值與時間欄位，結束時清除測試產生的暫時紀錄並還原。"""
    sf = get_session_factory()
    with sf() as db:
        max_call_id = int(db.execute(select(func.coalesce(func.max(ToolCall.call_id), 0))).scalar_one())
        max_approval_id = int(db.execute(select(func.coalesce(func.max(Approval.approval_id), 0))).scalar_one())
        max_eval_run_id = int(db.execute(select(func.coalesce(func.max(EvalRun.run_id), 0))).scalar_one())
        orig_listed_at = {
            int(m.model_id): m.listed_at
            for m in db.execute(select(ModelEntry)).scalars().all()
        }
        orig_creds = {
            str(c.provider): (bytes(c.key_encrypted), c.saved_at)
            for c in db.execute(select(ProviderCredential)).scalars().all()
        }

    try:
        yield
    finally:
        with sf() as db:
            for ap in db.execute(select(Approval).where(Approval.approval_id > max_approval_id)).scalars().all():
                db.delete(ap)
            db.flush()
            for tc in db.execute(select(ToolCall).where(ToolCall.call_id > max_call_id)).scalars().all():
                db.delete(tc)
            for er in db.execute(select(EvalResult).where(EvalResult.run_id > max_eval_run_id)).scalars().all():
                db.delete(er)
            db.flush()
            for run in db.execute(select(EvalRun).where(EvalRun.run_id > max_eval_run_id)).scalars().all():
                db.delete(run)
            for row in db.execute(select(ModelEntry)).scalars().all():
                if int(row.model_id) in orig_listed_at:
                    row.listed_at = orig_listed_at[int(row.model_id)]
            for prov, (enc, saved_at) in orig_creds.items():
                cred = db.get(ProviderCredential, prov)
                if cred is not None:
                    cred.key_encrypted = enc
                    cred.saved_at = saved_at
            db.commit()
            # 測試建立後刪除的暫存類別會消耗流水號；還原為「現有最大編號 + 1」，
            # 讓跑過測試的系統展示時新類別仍從下一個連續編號開始（而非跳號）。
            db.execute(text(
                "SELECT setval(pg_get_serial_sequence('part_class', 'class_id'), "
                "COALESCE((SELECT MAX(class_id) FROM part_class), 0) + 1, false)"
            ))
            db.commit()
