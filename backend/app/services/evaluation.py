"""對話助理 40 題評測背景執行與評測數據查詢服務（SPEC 4.5、7.7、9.4）。"""

from __future__ import annotations

import asyncio
import time
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from disesfgewuAgent import AgentClient

from app.agent.client import InProcessMCPBridge
from app.agent.events import AppLlmAuditBridge
from app.agent.mcp_server import create_mcp_server
from app.agent.prompt import build_conversation_prompt, load_system_prompt
from app.applog import log_error, log_event
from app.config import PROJECT_ROOT
from app.db.models import EvalResult, EvalRun, EvalTask, ModelEntry
from app.db.session import get_session_factory
from app.errors import ERR_EVAL_ALREADY_RUNNING, ERR_MODEL_NOT_CHAT, ERR_RECORD_NOT_FOUND, AppError
from app.services.chat_models import build_chat_api_config
from app.services.eval_checks import aggregate_task_types, load_task_definitions
from app.services.eval_fixtures import prepare_eval_task_fixture, cleanup_eval_task_outputs
from app.services.eval_tasks import evaluate_task_outcome, sync_eval_tasks
from app.services.inspection_classify import commit_and_log
from app.services.tool_audit import ToolExecutionContext, use_tool_context
from app.services.tools_mgmt import ensure_embedding_env

TASK_TYPE_ORDER: tuple[str, ...] = ("single", "multi", "write", "refuse", "recover")
_running_eval_models: set[int] = set()
_running_eval_lock = asyncio.Lock()

__all__ = ["get_model_evaluation_service", "start_model_evaluation_service", "sync_eval_tasks"]


async def _run_eval_suite(
    session_factory: sessionmaker[Session],
    *,
    run_id: int,
    model_id: int,
    model_name: str,
    with_skills: bool,
) -> None:
    t0 = time.perf_counter()
    skills_dir = PROJECT_ROOT / "backend" / "skills"
    skills_cfg = skills_dir / ("skills.json" if with_skills else "skills_empty.json")
    try:
        with session_factory() as db:
            source = "backend/eval/tasks/default_tasks.json"
            tasks = db.execute(select(EvalTask).where(EvalTask.source_file == source)
                               .order_by(EvalTask.task_id.asc())).scalars().all()
            metadata = load_task_definitions()
            if len(tasks) != len(metadata):
                raise ValueError("Sync A01..A40 before running evaluation")
            entry = db.get(ModelEntry, model_id)
            if entry is None:
                log_error(
                    "eval.agent.error",
                    {"run_id": run_id, "model_id": model_id, "model": model_name},
                    ValueError(f"ModelEntry {model_id} not found"),
                    (time.perf_counter() - t0) * 1000,
                )
                return
            _mid, _mname, api_cfg = build_chat_api_config(db, entry)

        log_event(
            "eval.agent.start",
            {"run_id": run_id, "model_id": model_id, "model": model_name, "with_skills": with_skills},
            {"task_count": len(tasks)},
            0,
        )
        ensure_embedding_env()

        for idx, task in enumerate(tasks, start=1):
            task_t0 = time.perf_counter()
            steps: list[dict[str, Any]] = []
            ctx = ToolExecutionContext(
                message_id=None,
                approval_timeout_seconds=10.0,
                auto_reject_write=True,
                on_step_finished=lambda p, buf=steps: buf.append(dict(p)),
            )
            client: AgentClient | None = None
            status = "error"
            answer = ""
            task_meta = metadata[idx - 1]
            try:
                with prepare_eval_task_fixture(session_factory, task_meta) as task_meta:
                    # Only user input and structured state enter userPrompt, never checks/fixtures.
                    prompt_text = build_conversation_prompt(
                        current_message=task_meta["prompt"], image_id=task.image_id,
                        recent_turns=[], latest_inspection_id=None, pending_candidate_ids=[],
                    )
                    bridge = InProcessMCPBridge(create_mcp_server(session_factory=session_factory))
                    tools = await bridge.build_agent_tools()
                    client = AgentClient(
                        skillConfigPath=str(skills_cfg),
                        skillFolderPath=str(skills_dir),
                        apiConfig=[api_cfg],
                        tools=tools,
                        toolProtocol="native",
                        multimodal=False,
                        onApprove=None,
                        auditLog=AppLlmAuditBridge(),
                        maxIterations=8,
                        maxToolCalls=8,
                        maxRetries=1,
                        requestTimeout=120.0,
                    )
                    with use_tool_context(ctx):
                        res = await client.ask(systemPrompt=load_system_prompt(), userPrompt=prompt_text)
                status = str(res.get("status") or "error")
                answer = str(res.get("answer") or "")
            except Exception as exc:
                log_error("eval.agent.task_error", {"run_id": run_id, "task_id": int(task.task_id), "task_type": task.task_type}, exc, 0)
            finally:
                if client is not None:
                    try:
                        await client.aclose()
                    except Exception:
                        pass
                cleanup_eval_task_outputs(session_factory, ctx)

            latency_ms = max(0, int(round((time.perf_counter() - task_t0) * 1000)))
            tool_ok, completed = evaluate_task_outcome(task, steps, answer, status, task_meta=task_meta)
            with session_factory() as db:
                db.add(
                    EvalResult(
                        run_id=run_id,
                        task_id=int(task.task_id),
                        tool_correct=tool_ok,
                        completed=completed,
                        latency_ms=latency_ms,
                        trace={"status": status, "tools": steps, "answer_preview": answer[:400]},
                    )
                )
                commit_and_log(db, [("eval_result", f"{run_id}:{int(task.task_id)}", "insert")])

            log_event(
                "eval.agent.progress",
                {"run_id": run_id, "task_index": idx, "total": len(tasks), "task_type": task.task_type},
                {"tool_correct": tool_ok, "completed": completed, "latency_ms": latency_ms},
                latency_ms,
            )

        with session_factory() as db:
            run_row = db.get(EvalRun, run_id)
            if run_row is not None and run_row.finished_at is None:
                run_row.finished_at = datetime.now(timezone.utc)
                commit_and_log(db, [("eval_run", run_id, "update")])

        log_event(
            "eval.agent.finish",
            {"run_id": run_id, "model_id": model_id, "model": model_name},
            {"completed_tasks": len(tasks)},
            (time.perf_counter() - t0) * 1000,
        )
    except Exception as exc:
        log_error(
            "eval.agent.error",
            {"run_id": run_id, "model_id": model_id, "model": model_name},
            exc,
            (time.perf_counter() - t0) * 1000,
        )
    finally:
        try:
            with session_factory() as db:
                run_row = db.get(EvalRun, run_id)
                if run_row is not None and run_row.finished_at is None:
                    run_row.finished_at = datetime.now(timezone.utc)
                    commit_and_log(db, [("eval_run", run_id, "update")])
        except Exception as exc:
            log_error(
                "eval.agent.finalize_error",
                {"run_id": run_id, "model_id": model_id},
                exc,
                (time.perf_counter() - t0) * 1000,
            )
        async with _running_eval_lock:
            _running_eval_models.discard(model_id)


async def start_model_evaluation_service(
    db: Session,
    model_id: int,
    *,
    with_skills: bool = True,
    session_factory: sessionmaker[Session] | None = None,
) -> dict[str, Any]:
    """為指定對話模型建立並於背景執行 40 題助理評測。"""
    entry = db.get(ModelEntry, model_id)
    if entry is None:
        raise AppError(ERR_RECORD_NOT_FOUND.code, ERR_RECORD_NOT_FOUND.message, ERR_RECORD_NOT_FOUND.hint, 404)
    if str(entry.kind) != "chat":
        raise AppError(ERR_MODEL_NOT_CHAT.code, ERR_MODEL_NOT_CHAT.message, ERR_MODEL_NOT_CHAT.hint, ERR_MODEL_NOT_CHAT.status_code)
    build_chat_api_config(db, entry)

    async with _running_eval_lock:
        if model_id in _running_eval_models:
            raise AppError(
                ERR_EVAL_ALREADY_RUNNING.code,
                ERR_EVAL_ALREADY_RUNNING.message,
                ERR_EVAL_ALREADY_RUNNING.hint,
                ERR_EVAL_ALREADY_RUNNING.status_code,
            )
        _running_eval_models.add(model_id)

    try:
        task_count = len(db.execute(select(EvalTask.task_id)).scalars().all())
        if task_count == 0:
            sync_eval_tasks(db)
            task_count = len(db.execute(select(EvalTask.task_id)).scalars().all())
        run = EvalRun(model_id=model_id, with_skills=with_skills)
        db.add(run)
        db.flush()
        run_id = int(run.run_id)
        commit_and_log(db, [("eval_run", run_id, "insert")])
    except Exception:
        async with _running_eval_lock:
            _running_eval_models.discard(model_id)
        raise

    sf = session_factory or get_session_factory()
    asyncio.create_task(_run_eval_suite(sf, run_id=run_id, model_id=model_id, model_name=str(entry.name), with_skills=with_skills))
    return {"run_id": run_id, "model_id": int(model_id), "with_skills": with_skills, "status": "running", "total_tasks": task_count}


def get_model_evaluation_service(db: Session, model_id: int) -> dict[str, Any]:
    """取得指定模型最近一次評測之三項指標與五類任務結果；未評測過回傳空結果（SPEC 7.7、8.9）。"""
    entry = db.get(ModelEntry, model_id)
    if entry is None:
        raise AppError(ERR_RECORD_NOT_FOUND.code, ERR_RECORD_NOT_FOUND.message, ERR_RECORD_NOT_FOUND.hint, 404)

    total_tasks = len(db.execute(select(EvalTask.task_id)).scalars().all()) or 5
    latest_run = db.execute(select(EvalRun).where(EvalRun.model_id == model_id).order_by(EvalRun.run_id.desc()).limit(1)).scalars().first()
    if latest_run is None:
        return {
            "model_id": int(model_id),
            "evaluated": False,
            "incomplete": False,
            "running": False,
            "run_id": None,
            "with_skills": None,
            "started_at": None,
            "finished_at": None,
            "completed_tasks": 0,
            "total_tasks": total_tasks,
            "metrics": None,
            "by_task_type": [],
        }

    rows = db.execute(
        select(EvalResult, EvalTask.task_type)
        .join(EvalTask, EvalTask.task_id == EvalResult.task_id)
        .where(EvalResult.run_id == latest_run.run_id)
        .order_by(EvalTask.task_id.asc())
    ).all()
    by_task_type = aggregate_task_types(rows)

    completed_tasks = len(rows)
    running = latest_run.finished_at is None
    is_complete = (not running) and (completed_tasks >= total_tasks) and (total_tasks > 0)
    incomplete = (not running) and (completed_tasks < total_tasks)
    metrics = None
    if is_complete:
        metrics = {
            "tool_accuracy": round(sum(1 for r, _ in rows if r.tool_correct) / completed_tasks, 4),
            "completion_rate": round(sum(1 for r, _ in rows if r.completed) / completed_tasks, 4),
            "avg_latency_ms": int(round(sum(int(r.latency_ms) for r, _ in rows) / completed_tasks)),
        }
    return {
        "model_id": int(model_id),
        "evaluated": is_complete,
        "incomplete": incomplete,
        "running": running,
        "run_id": int(latest_run.run_id),
        "with_skills": bool(latest_run.with_skills),
        "started_at": latest_run.started_at.isoformat() if latest_run.started_at else None,
        "finished_at": latest_run.finished_at.isoformat() if latest_run.finished_at else None,
        "completed_tasks": completed_tasks,
        "total_tasks": total_tasks,
        "metrics": metrics,
        "by_task_type": by_task_type,
    }
