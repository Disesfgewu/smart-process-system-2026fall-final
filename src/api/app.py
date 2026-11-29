"""FastAPI application factory: routers, error mapping, and the static frontend."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.responses import Response

from src.api.routes import ALL_ROUTERS
from src.api.routes import batches as batch_routes
from src.api.routes import calibrations as calibration_routes
from src.api.routes import datasets as dataset_routes
from src.api.routes import llm as llm_routes
from src.api.routes import trainings as training_routes
from src.core.config import Settings
from src.core.errors import (
    BackendError,
    EvoSkillError,
    NotFoundError,
    SafetyError,
    ValidationError,
)
from src.db.repos import Repositories
from src.services.datasets import DatasetCatalog
from src.services.evaluation.jobs import JobManager
from src.services.inspection.harness import Harness
from src.services.inspection.runs import DEFAULT_APPROVAL_TIMEOUT_SECONDS, RunManager
from src.services.llm.providers import ProviderRegistry
from src.services.llm.reasoner import Reasoner, SwitchableReasoner


class _RevalidatedStaticFiles(StaticFiles):
    """Frontend modules with ``Cache-Control: no-cache``: browsers revalidate (cheap 304s)
    instead of running a heuristically cached, outdated module after an update."""

    def file_response(self, *args: Any, **kwargs: Any) -> Response:
        response = super().file_response(*args, **kwargs)
        response.headers["Cache-Control"] = "no-cache"
        return response


FRONTEND_DIR = Path(__file__).resolve().parents[2] / "frontend"
DEFAULT_FRONTEND_INDEX = FRONTEND_DIR / "index.html"

_ERROR_STATUS: dict[type[EvoSkillError], int] = {
    ValidationError: 422,
    NotFoundError: 404,
    SafetyError: 403,
    BackendError: 502,
}


def _error_response(status_code: int, error_type: str, message: str) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={"error": {"type": error_type, "message": message}},
    )


def _status_for_evoskill_error(exc: EvoSkillError) -> int:
    for err_type, status_code in _ERROR_STATUS.items():
        if isinstance(exc, err_type):
            return status_code
    return 500


def _register_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(EvoSkillError)
    async def _handle_evoskill_error(_request: Request, exc: EvoSkillError) -> JSONResponse:
        status_code = _status_for_evoskill_error(exc)
        return _error_response(status_code, type(exc).__name__, str(exc))

    @app.exception_handler(RequestValidationError)
    async def _handle_request_validation_error(
        _request: Request,
        exc: RequestValidationError,
    ) -> JSONResponse:
        details = []
        for item in exc.errors():
            loc = ".".join(str(part) for part in item.get("loc", ()))
            msg = str(item.get("msg", "Invalid value"))
            details.append(f"{loc}: {msg}" if loc else msg)
        return _error_response(422, "ValidationError", "; ".join(details) or "Invalid request")

    @app.exception_handler(StarletteHTTPException)
    async def _handle_http_exception(
        _request: Request,
        exc: StarletteHTTPException,
    ) -> JSONResponse:
        err_type = "NotFoundError" if exc.status_code == 404 else "HTTPError"
        return _error_response(exc.status_code, err_type, str(exc.detail))


def create_app(
    settings: Settings,
    repo: Repositories,
    harness: Harness,
    *,
    approval_timeout: float = DEFAULT_APPROVAL_TIMEOUT_SECONDS,
    frontend_path: Path | None = None,
    dataset_catalog: DatasetCatalog | None = None,
    batch_manager: JobManager | None = None,
    reasoner: Reasoner | None = None,
    provider_registry: ProviderRegistry | None = None,
) -> FastAPI:
    """Create the EvoSkill FastAPI application with injected dependencies.

    ``reasoner`` must be the instance the harness uses; when it is a SwitchableReasoner,
    PUT /api/llm switches it and job subprocesses (batch, prompt training) inherit its
    current selection. ``batch_manager`` is the one JobManager for every job kind.
    """
    manager = RunManager(harness, approval_timeout=approval_timeout)
    switchable = reasoner if isinstance(reasoner, SwitchableReasoner) else None
    batches = (
        batch_manager
        if batch_manager is not None
        else JobManager(
            settings,
            llm_selection=(lambda: switchable.selection) if switchable is not None else None,
        )
    )
    index_file = frontend_path if frontend_path is not None else DEFAULT_FRONTEND_INDEX

    @asynccontextmanager
    async def _lifespan(_app: FastAPI) -> AsyncIterator[None]:
        try:
            yield
        finally:
            await batches.aclose()
            await manager.aclose()
            await harness.aclose()

    app = FastAPI(
        title="EvoSkill-MCP API",
        version="0.1.0",
        lifespan=_lifespan,
    )
    app.state.settings = settings
    app.state.repo = repo
    app.state.run_manager = manager
    app.state.dataset_catalog = (
        dataset_catalog if dataset_catalog is not None else DatasetCatalog(settings)
    )
    app.state.dataset_import_lock = asyncio.Lock()
    app.state.batch_manager = batches
    app.state.reasoner = reasoner
    app.state.provider_registry = provider_registry
    app.state.llm_lock = asyncio.Lock()
    _register_error_handlers(app)

    @app.get("/", include_in_schema=False)
    def serve_frontend() -> FileResponse:
        if not index_file.is_file():
            raise NotFoundError(f"Frontend index file not found: {index_file}")
        return FileResponse(index_file, media_type="text/html; charset=utf-8")

    for router in ALL_ROUTERS:
        app.include_router(router)
    app.include_router(dataset_routes.router)
    app.include_router(batch_routes.router)
    app.include_router(training_routes.router)
    app.include_router(calibration_routes.router)
    app.include_router(llm_routes.router)
    app.mount(
        "/static",
        _RevalidatedStaticFiles(directory=index_file.parent, check_dir=False),
        name="static",
    )
    return app
