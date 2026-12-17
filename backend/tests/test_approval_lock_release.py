"""Regression: deciding a chat approval must not keep the row lock while the waiting tool wakes.

The HTTP approve/reject routes are sync handlers whose session is only closed after the
response is sent. If decide_approval_service still held SELECT ... FOR UPDATE when it woke
the waiting tool, the tool's own lock_approval_row (run on the event-loop thread) blocked
the event loop, which in turn prevented the request from finishing: the whole server hung.
"""

from __future__ import annotations

import asyncio
import threading
import time
from typing import Any

import pytest

from app.agent.mcp_server import PartInspectorMCPServer
from app.applog import request_id_var
from app.db.models import Approval, Candidate, ToolCall
from app.db.session import get_session_factory
from app.errors import ERR_APPROVAL_ALREADY_DECIDED, ERR_APPROVAL_DENIED, AppError
from app.services.approval import decide_approval_service
from app.services.tool_audit import ToolExecutionContext, use_tool_context
from tests.stage5_helpers import (
    cleanup_created_class,
    cleanup_uploaded_image_and_deps,
    create_temp_candidate,
    get_first_active_class_id,
    mcp_call_tool,
)

HOLD_SESSION_SECONDS = 3.0


@pytest.mark.parametrize("approved", [False, True])
def test_chat_decision_releases_row_lock_before_waking_tool(approved: bool) -> None:
    tok = request_id_var.set(f"pytest-approval-lock-{approved}")
    server, sf = PartInspectorMCPServer(), get_session_factory()
    with sf() as db:
        cand_id, _det, img_id, img_path = create_temp_candidate(
            db, similarity=0.45, near_class_id=get_first_active_class_id(db)
        )
    pending: list[dict[str, Any]] = []
    decided = threading.Event()
    second_error: list[str] = []
    stamps: dict[str, float] = {}

    def _decide_like_http(aid: int) -> None:
        # Mimic FastAPI: the session stays open until after the response has been sent.
        db = sf()
        try:
            decide_approval_service(db, aid, approved=approved)
            stamps["decided"] = time.perf_counter()
            decided.set()
            time.sleep(HOLD_SESSION_SECONDS)
        finally:
            db.close()

    async def _run() -> tuple[bool, dict[str, Any], float]:
        ctx = ToolExecutionContext(approval_timeout_seconds=30.0, on_approval_required=lambda ev: pending.append(dict(ev)))

        async def _invoke() -> tuple[bool, dict[str, Any]]:
            with use_tool_context(ctx):
                out = await mcp_call_tool(server, "propose_class", {"candidate_id": cand_id}, req_id=301)
            stamps["tool_done"] = time.perf_counter()
            return out

        task = asyncio.create_task(_invoke())
        for _ in range(250):
            if pending or task.done():
                break
            await asyncio.sleep(0.02)
        assert pending, "propose_class never asked for approval"
        worker = threading.Thread(target=_decide_like_http, args=(int(pending[0]["approval_id"]),))
        worker.start()
        await asyncio.to_thread(decided.wait, 10.0)
        ok, res = await asyncio.wait_for(task, timeout=10.0)
        # Measured from the decision itself: if the loop is blocked, awaiting here proves nothing.
        elapsed = stamps["tool_done"] - stamps["decided"]
        await asyncio.to_thread(worker.join, 10.0)
        try:  # a second click on the same card must be refused, never re-executed
            with sf() as other:
                decide_approval_service(other, int(pending[0]["approval_id"]), approved=not approved)
        except AppError as err:
            second_error.append(err.code)
        return ok, res, elapsed

    try:
        ok, res, elapsed = asyncio.run(_run())
        assert elapsed < HOLD_SESSION_SECONDS - 1.0, f"tool waited {elapsed:.2f}s for the HTTP session's row lock"
        assert second_error == [ERR_APPROVAL_ALREADY_DECIDED.code]
        aid, call_id = int(pending[0]["approval_id"]), int(pending[0]["call_id"])
        with sf() as db:
            ap, tc, cand = db.get(Approval, aid), db.get(ToolCall, call_id), db.get(Candidate, cand_id)
            if approved:
                assert ok is True, res
                assert ap.status == "approved" and tc.status == "ok" and cand.status == "approved"
            else:
                assert ok is False and res.get("code") == ERR_APPROVAL_DENIED.code
                assert ap.status == "rejected" and tc.status == "denied" and cand.status == "pending"
    finally:
        with sf() as db:  # read from the DB so a failed assertion cannot leak the class
            cand = db.get(Candidate, cand_id)
            if cand is not None and cand.result_class_id is not None:
                cleanup_created_class(db, int(cand.result_class_id))
            cleanup_uploaded_image_and_deps(db, img_id, img_path)
        request_id_var.reset(tok)
