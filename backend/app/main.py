"""FastAPI 應用程式進入點、啟動紀錄、Request ID 中介層與 /api/health。"""

from __future__ import annotations

import importlib.metadata
import platform
import time
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone

from fastapi import Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.api import candidates, chat, classes, datasets, expected_lists, inspections, models, tools
from app.applog import log_error, log_event, request_id_var, setup_logging
from app.config import get_settings
from app.db.models import Candidate, PartClass
from app.db.session import get_db, get_session_factory, seed_initial_data
from app.errors import ERR_INTERNAL, AppError
from app.services.dataset_import import recover_interrupted_imports_service
from app.services.dataset_scope import get_active_dataset_brief
from app.services.eval_tasks import finalize_stale_eval_runs
from app.services.evaluation import sync_eval_tasks


def _collect_startup_versions() -> dict[str, object]:
    info: dict[str, object] = {
        "python": platform.python_version(),
    }
    for pkg in ("torch", "torchvision", "numpy", "transformers", "timm", "disesfgewu-agent", "fastapi"):
        try:
            info[pkg] = importlib.metadata.version(pkg)
        except importlib.metadata.PackageNotFoundError:
            info[pkg] = "not-installed"
    try:
        import torch

        cuda_ok = bool(torch.cuda.is_available())
        info["cuda_available"] = cuda_ok
        if cuda_ok:
            props = torch.cuda.get_device_properties(0)
            info["gpu_name"] = props.name
            info["gpu_total_mib"] = round(props.total_memory / (1024 * 1024), 1)
            info["gpu_allocated_mib"] = round(torch.cuda.memory_allocated(0) / (1024 * 1024), 1)
    except Exception as exc:
        info["cuda_check_error"] = f"{type(exc).__name__}: {exc}"
    return info


@asynccontextmanager
async def lifespan(_app: FastAPI):
    setup_logging()
    settings = get_settings()
    settings.data_path.mkdir(parents=True, exist_ok=True)
    versions = _collect_startup_versions()
    log_event(
        "startup versions_and_config",
        {"config": settings.safe_config_summary()},
        versions,
        0,
    )

    t0 = time.perf_counter()
    try:
        db = get_session_factory()()
        try:
            db.execute(text("SELECT 1"))
            seeded = seed_initial_data(db)
            synced_eval = sync_eval_tasks(db)
            finalized_eval = finalize_stale_eval_runs(db)
            recovered_imports = recover_interrupted_imports_service(db)
            elapsed = (time.perf_counter() - t0) * 1000
            log_event(
                "startup db_ready",
                {"target": settings.safe_config_summary()["database_target"]},
                {**seeded, "eval_tasks": synced_eval, "finalized_stale_eval_runs": finalized_eval, "dataset_imports": recovered_imports},
                elapsed,
            )
        finally:
            db.close()
    except Exception as exc:
        elapsed = (time.perf_counter() - t0) * 1000
        log_error("startup db_failed", {"target": settings.safe_config_summary()["database_target"]}, exc, elapsed)

    yield
    log_event("shutdown", None, {"status": "stopped"}, 0)


def _is_poll_request(request: Request) -> bool:
    if request.query_params.get("poll") != "1" or request.method != "GET":
        return False
    path = request.url.path
    if path in ("/api/health", "/api/models", "/api/models/image-feature/status"):
        return True
    return path.startswith("/api/models/") and path.endswith("/evaluation")


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(title="零件檢驗助理 API", version="0.1.0", lifespan=lifespan)

    allowed_origins = [
        f"http://127.0.0.1:{settings.frontend_port}",
        f"http://localhost:{settings.frontend_port}",
    ]
    app.add_middleware(
        CORSMiddleware,
        allow_origins=allowed_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.middleware("http")
    async def request_context_middleware(request: Request, call_next):
        rid = uuid.uuid4().hex[:8]
        token = request_id_var.set(rid)
        is_poll = _is_poll_request(request)
        t0 = time.perf_counter()
        if not is_poll:
            log_event(
                f"API {request.method} {request.url.path}",
                {"query": dict(request.query_params)},
                {"phase": "enter"},
                0,
            )
        try:
            response = await call_next(request)
            elapsed = (time.perf_counter() - t0) * 1000
            response.headers["X-Request-Id"] = rid
            if not is_poll:
                log_event(
                    f"API {request.method} {request.url.path}",
                    {"query": dict(request.query_params)},
                    {"status_code": response.status_code},
                    elapsed,
                )
            return response
        except Exception as exc:
            elapsed = (time.perf_counter() - t0) * 1000
            log_error(f"API {request.method} {request.url.path}", {"query": dict(request.query_params)}, exc, elapsed)
            raise
        finally:
            request_id_var.reset(token)

    @app.exception_handler(AppError)
    async def handle_app_error(_request: Request, exc: AppError) -> JSONResponse:
        return JSONResponse(status_code=exc.status_code, content=exc.to_dict())

    @app.exception_handler(Exception)
    async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
        log_error(f"unhandled {request.method} {request.url.path}", None, exc, 0)
        return JSONResponse(
            status_code=ERR_INTERNAL.status_code,
            content={
                "code": ERR_INTERNAL.code,
                "message": ERR_INTERNAL.message,
                "hint": ERR_INTERNAL.hint,
            },
        )

    @app.get("/api/health")
    def get_health(db: Session = Depends(get_db)) -> dict[str, object]:
        db.execute(text("SELECT 1"))
        class_count = db.execute(
            select(func.count()).select_from(PartClass).where(PartClass.status == "active")
        ).scalar_one()
        pending_candidates = db.execute(
            select(func.count()).select_from(Candidate).where(Candidate.status == "pending")
        ).scalar_one()
        return {
            "status": "ok",
            "db_connected": True,
            "class_count": int(class_count),
            "pending_candidates": int(pending_candidates),
            "active_dataset": get_active_dataset_brief(db),
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }

    app.include_router(chat.router)
    app.include_router(classes.router)
    app.include_router(candidates.router)
    app.include_router(inspections.router)
    app.include_router(tools.router)
    app.include_router(models.router)
    app.include_router(datasets.router)
    app.include_router(expected_lists.router)

    return app


app = create_app()
