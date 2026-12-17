"""Regression tests for concurrency fixes in vision segmentation and approval flows."""

from __future__ import annotations

import asyncio
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import numpy as np
import pytest
from PIL import Image
from sqlalchemy import func, select

from app.agent.mcp_server import PartInspectorMCPServer
from app.applog import request_id_var
from app.config import get_settings
from app.db.models import Approval, Candidate, PartClass, ToolCall
from app.db.session import get_session_factory
from app.errors import (
    ERR_APPROVAL_ALREADY_DECIDED,
    ERR_APPROVAL_DENIED,
    ERR_CANDIDATE_ALREADY_DECIDED,
    AppError,
)
from app.services.approval import decide_approval_service
from app.services.candidate import approve_candidate_service, reject_candidate_service
from app.services.tool_audit import ToolExecutionContext, use_tool_context
from app.vision import segment as segment_mod
from app.vision.locate import LocatedBox
from app.vision.registry import get_mobilesam
from tests.stage5_helpers import (
    cleanup_created_class,
    cleanup_uploaded_image_and_deps,
    create_temp_candidate,
    get_first_active_class_id,
    mcp_call_tool,
)


def _count_part_classes(sf) -> int:
    with sf() as db:
        return int(db.execute(select(func.count()).select_from(PartClass)).scalar_one())


async def _start_propose_until_pending(
    server: PartInspectorMCPServer,
    cand_id: int,
    *,
    timeout_seconds: float,
    req_id: int,
) -> tuple[asyncio.Task[tuple[bool, dict[str, Any]]], dict[str, Any]]:
    pending_events: list[dict[str, Any]] = []
    ctx = ToolExecutionContext(
        approval_timeout_seconds=timeout_seconds,
        on_approval_required=lambda ev: pending_events.append(dict(ev)),
    )

    async def _invoke() -> tuple[bool, dict[str, Any]]:
        with use_tool_context(ctx):
            return await mcp_call_tool(server, "propose_class", {"candidate_id": cand_id}, req_id=req_id)

    task = asyncio.create_task(_invoke())
    for _ in range(200):
        if pending_events:
            return task, pending_events[0]
        if task.done():
            break
        await asyncio.sleep(0.02)
    task.cancel()
    raise AssertionError("Expected on_approval_required to fire for propose_class")


def test_segment_boxes_serializes_concurrent_calls(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fix 1: concurrent segment_boxes calls serialize set_image+predict under _predictor_lock."""
    rgb_dir = get_settings().data_path / "tless/test_primesense/000002/rgb"
    with Image.open(rgb_dir / "000003.png") as im_a, Image.open(rgb_dir / "000055.png") as im_b:
        img_a, img_b = im_a.convert("RGB"), im_b.convert("RGB")

    boxes_a = [LocatedBox(180, 130, 140, 140, 0.95), LocatedBox(340, 160, 130, 130, 0.90)]
    boxes_b = [LocatedBox(200, 140, 150, 150, 0.95), LocatedBox(360, 180, 120, 120, 0.90)]
    ref_a = [m for m, _ in segment_mod.segment_boxes(img_a, boxes_a)]
    ref_b = [m for m, _ in segment_mod.segment_boxes(img_b, boxes_b)]
    assert not np.array_equal(ref_a[0], ref_b[0]), "Reference masks from distinct images must differ"

    predictor = get_mobilesam()
    orig_predict = predictor.predict
    lock_states: list[bool] = []

    def _wrapped_predict(*args: Any, **kwargs: Any):
        lock_states.append(segment_mod._predictor_lock.locked())
        return orig_predict(*args, **kwargs)

    monkeypatch.setattr(predictor, "predict", _wrapped_predict)
    barrier = threading.Barrier(2)

    def _worker(img: Image.Image, boxes: list[LocatedBox]) -> list[np.ndarray]:
        barrier.wait(timeout=10.0)
        return [m for m, _ in segment_mod.segment_boxes(img, boxes)]

    with ThreadPoolExecutor(max_workers=2) as pool:
        fut_a, fut_b = pool.submit(_worker, img_a, boxes_a), pool.submit(_worker, img_b, boxes_b)
        got_a, got_b = fut_a.result(timeout=60.0), fut_b.result(timeout=60.0)

    assert len(lock_states) == len(boxes_a) + len(boxes_b)
    assert all(lock_states), f"Expected _predictor_lock to be held during predict, got {lock_states}"
    for got, ref in zip(got_a, ref_a, strict=True):
        assert np.array_equal(got, ref)
    for got, ref in zip(got_b, ref_b, strict=True):
        assert np.array_equal(got, ref)


def test_external_approve_wakes_chat_propose_class_without_duplicate() -> None:
    """Fix 2a: external approve_candidate_service wakes propose_class without re-executing."""
    tok = request_id_var.set("pytest-conc-ext-approve")
    server, sf = PartInspectorMCPServer(), get_session_factory()
    created_class_id: int | None = None
    with sf() as db:
        near_cid = get_first_active_class_id(db)
        cand_id, _det_id, img_id, img_path = create_temp_candidate(db, similarity=0.48, near_class_id=near_cid)
    before_cls = _count_part_classes(sf)

    async def _run() -> None:
        nonlocal created_class_id
        task, ev = await _start_propose_until_pending(server, cand_id, timeout_seconds=30.0, req_id=101)
        aid, call_id = int(ev["approval_id"]), int(ev["call_id"])
        try:
            def _approve_outside() -> dict[str, Any]:
                with sf() as ext_db:
                    return approve_candidate_service(ext_db, cand_id)

            ext_res = await asyncio.to_thread(_approve_outside)
            created_class_id = int(ext_res["class_id"])
            t_wake = time.perf_counter()
            ok, res = await asyncio.wait_for(task, timeout=5.0)
            wake_elapsed = time.perf_counter() - t_wake
        except BaseException:
            task.cancel()
            raise

        assert wake_elapsed < 5.0
        assert ok is True, f"Expected tool success, got {res}"
        assert res.get("status") == "approved" and res.get("decided_outside_chat") is True
        assert int(res.get("approval_id")) == aid
        with sf() as db:
            ap, tc, cand = db.get(Approval, aid), db.get(ToolCall, call_id), db.get(Candidate, cand_id)
            assert ap is not None and ap.status == "approved"
            assert tc is not None and tc.status == "ok"
            assert cand is not None and cand.status == "approved"
        assert _count_part_classes(sf) == before_cls + 1

    try:
        asyncio.run(_run())
    finally:
        with sf() as db:
            if created_class_id is not None:
                cleanup_created_class(db, created_class_id)
            cleanup_uploaded_image_and_deps(db, img_id, img_path)
        request_id_var.reset(tok)


def test_external_reject_wakes_chat_propose_class_with_denied() -> None:
    """Fix 2b: external reject_candidate_service wakes propose_class with approval_denied."""
    tok = request_id_var.set("pytest-conc-ext-reject")
    server, sf = PartInspectorMCPServer(), get_session_factory()
    with sf() as db:
        near_cid = get_first_active_class_id(db)
        cand_id, _det_id, img_id, img_path = create_temp_candidate(db, similarity=0.47, near_class_id=near_cid)
    before_cls = _count_part_classes(sf)

    async def _run() -> None:
        task, ev = await _start_propose_until_pending(server, cand_id, timeout_seconds=30.0, req_id=102)
        aid, call_id = int(ev["approval_id"]), int(ev["call_id"])
        try:
            def _reject_outside() -> dict[str, Any]:
                with sf() as ext_db:
                    return reject_candidate_service(ext_db, cand_id)

            await asyncio.to_thread(_reject_outside)
            t_wake = time.perf_counter()
            ok, res = await asyncio.wait_for(task, timeout=5.0)
            wake_elapsed = time.perf_counter() - t_wake
        except BaseException:
            task.cancel()
            raise

        assert wake_elapsed < 5.0
        assert ok is False and res.get("code") == ERR_APPROVAL_DENIED.code
        with sf() as db:
            ap, tc, cand = db.get(Approval, aid), db.get(ToolCall, call_id), db.get(Candidate, cand_id)
            assert ap is not None and ap.status == "rejected"
            assert tc is not None and tc.status == "denied"
            assert cand is not None and cand.status == "rejected"
        assert _count_part_classes(sf) == before_cls

    try:
        asyncio.run(_run())
    finally:
        with sf() as db:
            cleanup_uploaded_image_and_deps(db, img_id, img_path)
        request_id_var.reset(tok)


def test_timeout_blocks_late_approval_decision() -> None:
    """Fix 3a: after approval timeout, late decide_approval_service(approved=True) is rejected."""
    tok = request_id_var.set("pytest-conc-timeout")
    server, sf = PartInspectorMCPServer(), get_session_factory()
    with sf() as db:
        near_cid = get_first_active_class_id(db)
        cand_id, _det_id, img_id, img_path = create_temp_candidate(db, similarity=0.46, near_class_id=near_cid)
    before_cls = _count_part_classes(sf)
    captured_aids: list[int] = []

    async def _run() -> None:
        ctx = ToolExecutionContext(
            approval_timeout_seconds=0.15,
            on_approval_required=lambda ev: captured_aids.append(int(ev["approval_id"])),
        )
        with use_tool_context(ctx):
            ok, res = await mcp_call_tool(server, "propose_class", {"candidate_id": cand_id}, req_id=103)
        assert ok is False and res.get("code") == "approval_timeout"
        assert len(captured_aids) == 1

    try:
        asyncio.run(_run())
        aid = captured_aids[0]
        with sf() as db:
            with pytest.raises(AppError) as exc_info:
                decide_approval_service(db, aid, approved=True)
            assert exc_info.value.code == ERR_APPROVAL_ALREADY_DECIDED.code
            ap, cand = db.get(Approval, aid), db.get(Candidate, cand_id)
            assert ap is not None and ap.status == "rejected"
            assert cand is not None and cand.status == "pending"
        assert _count_part_classes(sf) == before_cls
    finally:
        with sf() as db:
            cand = db.get(Candidate, cand_id)
            if cand is not None and cand.result_class_id is not None:
                cleanup_created_class(db, int(cand.result_class_id))
            cleanup_uploaded_image_and_deps(db, img_id, img_path)
        request_id_var.reset(tok)


def test_concurrent_approve_candidate_allows_only_one_class() -> None:
    """Fix 3b: two concurrent approve_candidate_service calls create exactly one PartClass."""
    tok = request_id_var.set("pytest-conc-double-approve")
    sf = get_session_factory()
    with sf() as db:
        near_cid = get_first_active_class_id(db)
        cand_id, _det_id, img_id, img_path = create_temp_candidate(db, similarity=0.44, near_class_id=near_cid)
    before_cls = _count_part_classes(sf)
    created_class_ids: list[int] = []
    barrier = threading.Barrier(2)

    def _try_approve() -> tuple[str, Any]:
        with sf() as db:
            barrier.wait(timeout=10.0)
            try:
                return ("ok", approve_candidate_service(db, cand_id))
            except AppError as err:
                db.rollback()
                return ("err", err)

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            f1, f2 = pool.submit(_try_approve), pool.submit(_try_approve)
            outcomes = [f1.result(timeout=60.0), f2.result(timeout=60.0)]

        successes = [val for kind, val in outcomes if kind == "ok"]
        errors = [val for kind, val in outcomes if kind == "err"]
        created_class_ids.extend(int(s["class_id"]) for s in successes)

        assert len(successes) == 1, f"Expected 1 success, got {outcomes}"
        assert len(errors) == 1 and errors[0].code == ERR_CANDIDATE_ALREADY_DECIDED.code
        assert _count_part_classes(sf) == before_cls + 1
    finally:
        with sf() as db:
            for cid in created_class_ids:
                cleanup_created_class(db, cid)
            cleanup_uploaded_image_and_deps(db, img_id, img_path)
        request_id_var.reset(tok)
