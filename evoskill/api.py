"""FastAPI REST, SSE event streaming, approval endpoint, and static frontend server."""

from __future__ import annotations

import asyncio
import csv
import io
import logging
import math
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import unquote
from uuid import UUID, uuid4

from fastapi import FastAPI, File, Form, Query, Request, Response, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from PIL import Image, UnidentifiedImageError
from pydantic import BaseModel, Field
from starlette.exceptions import HTTPException as StarletteHTTPException

from evoskill.config import Settings, storage_path, storage_uri, write_atomic
from evoskill.domain import (
    ApprovalRequest,
    AuditLog,
    BBox,
    Detection,
    InspectionSession,
    Metric,
    RunEvent,
    RunEventType,
    SensorReading,
    SessionStatus,
    Skill,
)
from evoskill.errors import (
    BackendError,
    EvoSkillError,
    NotFoundError,
    SafetyError,
    ValidationError,
)
from evoskill.harness import Harness
from evoskill.repository import Repository
from evoskill.skills import slugify

logger = logging.getLogger(__name__)

MAX_UPLOAD_BYTES = 10 * 1024 * 1024
DEFAULT_APPROVAL_TIMEOUT_SECONDS = 300.0
DEFAULT_FRONTEND_INDEX = Path(__file__).resolve().parents[1] / "frontend" / "index.html"

_ERROR_STATUS: dict[type[EvoSkillError], int] = {
    ValidationError: 422,
    NotFoundError: 404,
    SafetyError: 403,
    BackendError: 502,
}

_TERMINAL_EVENTS: frozenset[RunEventType] = frozenset(
    {RunEventType.RUN_FINISHED, RunEventType.ERROR}
)

_PIL_FORMAT_TO_EXT: dict[str, str] = {
    "JPEG": ".jpg",
    "PNG": ".png",
    "WEBP": ".webp",
    "BMP": ".bmp",
    "TIFF": ".tif",
    "GIF": ".gif",
}

_METRIC_COLUMNS: frozenset[str] = frozenset(metric.value for metric in Metric)
_ALLOWED_CSV_COLUMNS: frozenset[str] = _METRIC_COLUMNS | {"ts"}
# Largest finite value of PostgreSQL `real` (float4), the column type of sensor_telemetry metrics.
_PG_REAL_MAX = 3.4028234663852886e38


class RunRequest(BaseModel):
    """Request body for starting an inspection run."""

    session_id: UUID
    question: str = Field(min_length=1)


class DistillRequest(BaseModel):
    """Request body for starting a skill distillation run."""

    session_id: UUID
    defect_name: str = Field(min_length=1)
    description: str = Field(min_length=1)
    bbox: BBox
    requires: list[str] = Field(default_factory=list)


class TicketRequest(BaseModel):
    """Request body for opening an L2 maintenance ticket."""

    session_id: UUID
    summary: str = Field(min_length=1)


class ApprovalDecisionBody(BaseModel):
    """Request body for approving or rejecting a pending L2 approval request."""

    approved: bool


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


@dataclass
class _RunRecord:
    """In-memory state for a single inspection or distillation run."""

    run_id: UUID
    events: list[RunEvent] = field(default_factory=list)
    cond: asyncio.Condition = field(default_factory=asyncio.Condition)
    done: bool = False
    current_approval_id: str | None = None
    current_approval_future: asyncio.Future[bool] | None = None


class RunManager:
    """Manages active/completed runs, SSE replay buffers, and pending L2 approval futures."""

    def __init__(
        self,
        harness: Harness,
        approval_timeout: float = DEFAULT_APPROVAL_TIMEOUT_SECONDS,
    ) -> None:
        if not math.isfinite(approval_timeout) or approval_timeout <= 0:
            raise ValidationError("approval_timeout must be a positive finite number")
        self._harness = harness
        self._approval_timeout = float(approval_timeout)
        self._runs: dict[UUID, _RunRecord] = {}
        self._pending_approvals: dict[str, asyncio.Future[bool]] = {}
        self._tasks: set[asyncio.Task[Any]] = set()

    def get_run(self, run_id: UUID) -> _RunRecord:
        record = self._runs.get(run_id)
        if record is None:
            raise NotFoundError(f"Run not found: {run_id}")
        return record

    async def _publish(self, record: _RunRecord, event: RunEvent) -> None:
        normalized = event.model_copy(update={"run_id": record.run_id})
        if normalized.type == RunEventType.APPROVAL_REQUIRED:
            approval_id = str(normalized.payload.get("approval_id", ""))
            if approval_id:
                loop = asyncio.get_running_loop()
                future: asyncio.Future[bool] = loop.create_future()
                self._pending_approvals[approval_id] = future
                record.current_approval_id = approval_id
                record.current_approval_future = future

        record.events.append(normalized)
        if normalized.type in _TERMINAL_EVENTS:
            record.done = True

        async with record.cond:
            record.cond.notify_all()

    async def _wait_for_approval(
        self,
        record: _RunRecord,
        request: ApprovalRequest,
    ) -> bool:
        approval_id = str(request.approval_id)
        future = (
            record.current_approval_future
            if record.current_approval_id == approval_id
            else self._pending_approvals.get(approval_id)
        )
        if future is None:
            logger.warning(
                "Approval callback invoked without pending approval_id %s; rejecting",
                approval_id,
            )
            return False

        try:
            return bool(await asyncio.wait_for(future, timeout=self._approval_timeout))
        except TimeoutError:
            logger.warning(
                "Approval %s for run %s timed out after %.2fs; treating as rejected",
                approval_id,
                record.run_id,
                self._approval_timeout,
            )
            return False
        finally:
            self._pending_approvals.pop(approval_id, None)
            if record.current_approval_id == approval_id:
                record.current_approval_id = None
                record.current_approval_future = None

    def resolve_approval(self, approval_id: str, approved: bool) -> None:
        future = self._pending_approvals.pop(approval_id, None)
        if future is None or future.done():
            raise NotFoundError(f"Pending approval not found: {approval_id}")
        future.set_result(approved)

    def _spawn(
        self,
        runner: Callable[[_RunRecord], Awaitable[Any]],
    ) -> UUID:
        run_id = uuid4()
        record = _RunRecord(run_id=run_id)
        self._runs[run_id] = record

        async def _execute() -> None:
            try:
                await runner(record)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("Run %s ended with %s: %s", run_id, type(exc).__name__, exc)
                if not record.done:
                    seq = (record.events[-1].seq + 1) if record.events else 1
                    await self._publish(
                        record,
                        RunEvent(
                            run_id=run_id,
                            seq=seq,
                            type=RunEventType.ERROR,
                            payload={"error_type": type(exc).__name__, "message": str(exc)},
                            ts=datetime.now(UTC),
                        ),
                    )
            finally:
                if record.current_approval_id is not None:
                    self._pending_approvals.pop(record.current_approval_id, None)
                    record.current_approval_id = None
                    record.current_approval_future = None
                if not record.done:
                    record.done = True
                    async with record.cond:
                        record.cond.notify_all()

        task = asyncio.create_task(_execute())
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return run_id

    def start_inspect(self, session_id: UUID, question: str) -> UUID:
        async def _run(record: _RunRecord) -> None:
            await self._harness.inspect(
                session_id=session_id,
                question=question,
                emit=lambda ev: self._publish(record, ev),
            )

        return self._spawn(_run)

    def start_distill(
        self,
        session_id: UUID,
        defect_name: str,
        description: str,
        bbox: BBox,
        requires: Sequence[str],
    ) -> UUID:
        req_tuple = tuple(requires)

        async def _run(record: _RunRecord) -> None:
            await self._harness.distill(
                session_id=session_id,
                defect_name=defect_name,
                description=description,
                bbox=bbox,
                requires=req_tuple,
                emit=lambda ev: self._publish(record, ev),
                approve=lambda req: self._wait_for_approval(record, req),
            )

        return self._spawn(_run)

    def start_ticket(self, session_id: UUID, summary: str) -> UUID:
        async def _run(record: _RunRecord) -> None:
            await self._harness.open_ticket(
                session_id=session_id,
                summary=summary,
                emit=lambda ev: self._publish(record, ev),
                approve=lambda req: self._wait_for_approval(record, req),
            )

        return self._spawn(_run)

    async def stream_events(self, run_id: UUID) -> AsyncIterator[RunEvent]:
        record = self.get_run(run_id)
        cursor = 0
        while True:
            while cursor < len(record.events):
                event = record.events[cursor]
                cursor += 1
                yield event
                if event.type in _TERMINAL_EVENTS:
                    return
            if record.done:
                return
            async with record.cond:
                while cursor >= len(record.events) and not record.done:
                    await record.cond.wait()

    async def aclose(self) -> None:
        tasks = list(self._tasks)
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)


async def _read_upload_limited(upload: UploadFile, label: str) -> bytes:
    chunks: list[bytes] = []
    total = 0
    chunk_size = 256 * 1024
    while True:
        chunk = await upload.read(chunk_size)
        if not chunk:
            break
        total += len(chunk)
        if total > MAX_UPLOAD_BYTES:
            raise ValidationError(
                f"Uploaded {label} exceeds maximum allowed size of {MAX_UPLOAD_BYTES} bytes"
            )
        chunks.append(chunk)
    return b"".join(chunks)


def _validate_and_normalize_image(raw: bytes) -> tuple[bytes, str]:
    if not raw:
        raise ValidationError("Uploaded image file is empty")
    try:
        with Image.open(io.BytesIO(raw)) as img:
            img.verify()
        with Image.open(io.BytesIO(raw)) as img:
            fmt = (img.format or "").upper()
            img.load()
            ext = _PIL_FORMAT_TO_EXT.get(fmt)
            if ext is not None:
                return raw, ext
            buf = io.BytesIO()
            img.convert("RGB").save(buf, format="PNG")
            return buf.getvalue(), ".png"
    except (OSError, UnidentifiedImageError, ValueError) as exc:
        raise ValidationError(f"Uploaded file is not a valid image: {exc}") from exc


def _parse_telemetry_csv(
    raw: bytes,
    session_id: UUID,
    base_ts: datetime,
) -> list[SensorReading]:
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValidationError(f"telemetry_csv must be valid UTF-8: {exc}") from exc

    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        raise ValidationError("telemetry_csv is missing a header row")

    normalized_headers = [name.strip().lower() for name in reader.fieldnames if name is not None]
    if len(normalized_headers) != len(reader.fieldnames) or any(
        not col for col in normalized_headers
    ):
        raise ValidationError("telemetry_csv contains empty header names")

    unknown = [col for col in normalized_headers if col not in _ALLOWED_CSV_COLUMNS]
    if unknown:
        raise ValidationError(f"telemetry_csv contains unsupported columns: {unknown}")

    if not any(col in _METRIC_COLUMNS for col in normalized_headers):
        raise ValidationError(
            "telemetry_csv must contain at least one metric column "
            f"({', '.join(sorted(_METRIC_COLUMNS))})"
        )

    reader.fieldnames = normalized_headers
    readings: list[SensorReading] = []

    for row_idx, row in enumerate(reader, start=1):
        if None in row:
            raise ValidationError(f"telemetry_csv row {row_idx} has extra unheadered values")
        if all(val is None or val.strip() == "" for val in row.values()):
            continue

        raw_ts = (row.get("ts") or "").strip()
        if raw_ts:
            try:
                parsed_ts = datetime.fromisoformat(raw_ts)
            except ValueError as exc:
                raise ValidationError(
                    f"telemetry_csv row {row_idx} has invalid timestamp {raw_ts!r}"
                ) from exc
            if parsed_ts.tzinfo is None:
                parsed_ts = parsed_ts.replace(tzinfo=UTC)
        else:
            parsed_ts = base_ts + timedelta(seconds=row_idx - 1)

        values: dict[str, float | None] = {}
        for col in _METRIC_COLUMNS:
            raw_val = (row.get(col) or "").strip()
            if raw_val == "":
                values[col] = None
            else:
                try:
                    num = float(raw_val)
                except ValueError as exc:
                    raise ValidationError(
                        f"telemetry_csv row {row_idx} column {col!r} is not numeric: {raw_val!r}"
                    ) from exc
                if not math.isfinite(num) or abs(num) > _PG_REAL_MAX:
                    raise ValidationError(
                        f"telemetry_csv row {row_idx} column {col!r} must be finite and within "
                        f"±{_PG_REAL_MAX:.7g}: {raw_val!r}"
                    )
                values[col] = num

        readings.append(
            SensorReading(
                reading_id=uuid4(),
                session_id=session_id,
                ts=parsed_ts,
                bed_temp_c=values["bed_temp_c"],
                flow_rate_pct=values["flow_rate_pct"],
                z_offset_mm=values["z_offset_mm"],
                spindle_amp=values["spindle_amp"],
            )
        )

    if not readings:
        raise ValidationError("telemetry_csv contains no telemetry rows")
    return readings


def _validate_bbox_for_image(image_file: Path, bbox: BBox) -> None:
    if not image_file.is_file():
        raise NotFoundError(f"Session image file not found: {image_file.name}")
    try:
        with Image.open(image_file) as img:
            width, height = img.size
    except (OSError, UnidentifiedImageError, ValueError) as exc:
        raise ValidationError(f"Failed to read session image dimensions: {exc}") from exc
    if bbox.x2 > width or bbox.y2 > height:
        raise ValidationError(
            f"BBox ({bbox.x1}, {bbox.y1}, {bbox.x2}, {bbox.y2}) "
            f"exceeds image bounds {width}x{height}"
        )


def _resolve_safe_storage_file(raw_path: str, settings: Settings) -> Path:
    decoded = unquote(raw_path)
    if ".." in decoded.split("/") or "\\" in decoded or "\x00" in decoded:
        raise ValidationError(f"Invalid storage path: {raw_path!r}")
    uri = storage_uri(raw_path)
    target = storage_path(uri, settings)
    if not target.is_file():
        raise NotFoundError(f"Storage file not found: {raw_path}")
    return target


def _parse_optional_uuid(raw: str | None, field_name: str) -> UUID | None:
    if raw is None or raw.strip() == "":
        return None
    try:
        return UUID(raw.strip())
    except ValueError as exc:
        raise ValidationError(f"Invalid {field_name}: {raw!r}") from exc


def create_app(
    settings: Settings,
    repo: Repository,
    harness: Harness,
    *,
    approval_timeout: float = DEFAULT_APPROVAL_TIMEOUT_SECONDS,
    frontend_path: Path | None = None,
) -> FastAPI:
    """Create the EvoSkill FastAPI application with injected dependencies."""
    manager = RunManager(harness, approval_timeout=approval_timeout)
    index_file = frontend_path if frontend_path is not None else DEFAULT_FRONTEND_INDEX

    @asynccontextmanager
    async def _lifespan(_app: FastAPI) -> AsyncIterator[None]:
        try:
            yield
        finally:
            await manager.aclose()
            await harness.aclose()

    app = FastAPI(
        title="EvoSkill-MCP API",
        version="0.1.0",
        lifespan=_lifespan,
    )
    app.state.run_manager = manager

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

    @app.get("/", include_in_schema=False)
    def serve_frontend() -> FileResponse:
        if not index_file.is_file():
            raise NotFoundError(f"Frontend index file not found: {index_file}")
        return FileResponse(index_file, media_type="text/html; charset=utf-8")

    @app.get("/storage/{path:path}", include_in_schema=False)
    def serve_storage(path: str) -> FileResponse:
        target = _resolve_safe_storage_file(path, settings)
        return FileResponse(target)

    @app.get("/api/sessions", response_model=list[InspectionSession])
    def list_sessions() -> list[InspectionSession]:
        return repo.list_sessions()

    @app.post("/api/sessions", response_model=InspectionSession)
    async def create_session(
        image: UploadFile = File(...),  # noqa: B008
        asset_code: str = Form(...),
        process_type: str = Form(...),
        telemetry_csv: UploadFile | None = File(default=None),  # noqa: B008
    ) -> InspectionSession:
        clean_asset = asset_code.strip()
        clean_process = process_type.strip()
        if not clean_asset:
            raise ValidationError("asset_code must not be empty")
        if not clean_process:
            raise ValidationError("process_type must not be empty")

        raw_image = await _read_upload_limited(image, "image")
        image_bytes, ext = _validate_and_normalize_image(raw_image)

        session_id = uuid4()
        now = datetime.now(UTC)

        readings: list[SensorReading] = []
        if telemetry_csv is not None:
            raw_csv = await _read_upload_limited(telemetry_csv, "telemetry_csv")
            if raw_csv or (telemetry_csv.filename and telemetry_csv.filename.strip()):
                readings = _parse_telemetry_csv(raw_csv, session_id, now)

        rel_path = f"images/{session_id}{ext}"
        uri = storage_uri(rel_path)
        dest = storage_path(uri, settings)
        write_atomic(dest, image_bytes)

        try:
            created = repo.create_session_with_readings(
                InspectionSession(
                    session_id=session_id,
                    asset_code=clean_asset,
                    process_type=clean_process,
                    image_uri=uri,
                    status=SessionStatus.PENDING,
                    created_at=now,
                ),
                readings,
            )
        except Exception:
            dest.unlink(missing_ok=True)
            raise

        return created

    @app.get("/api/sessions/{session_id}/detections", response_model=list[Detection])
    def list_session_detections(session_id: UUID) -> list[Detection]:
        repo.get_session(session_id)
        return repo.list_detections(session_id)

    @app.post("/api/runs")
    async def create_run(req: RunRequest) -> dict[str, str]:
        question = req.question.strip()
        if not question:
            raise ValidationError("question must not be empty")
        repo.get_session(req.session_id)
        run_id = manager.start_inspect(req.session_id, question)
        return {"run_id": str(run_id)}

    @app.post("/api/distillations")
    async def create_distillation(req: DistillRequest) -> dict[str, str]:
        defect_name = req.defect_name.strip()
        description = req.description.strip()
        if not defect_name:
            raise ValidationError("defect_name must not be empty")
        if not description:
            raise ValidationError("description must not be empty")
        slugify(defect_name)

        session = repo.get_session(req.session_id)
        image_file = storage_path(session.image_uri, settings)
        _validate_bbox_for_image(image_file, req.bbox)

        run_id = manager.start_distill(
            session_id=req.session_id,
            defect_name=defect_name,
            description=description,
            bbox=req.bbox,
            requires=req.requires,
        )
        return {"run_id": str(run_id)}

    @app.post("/api/tickets")
    async def create_ticket(req: TicketRequest) -> dict[str, str]:
        summary = req.summary.strip()
        if not summary:
            raise ValidationError("summary must not be empty")
        repo.get_session(req.session_id)
        run_id = manager.start_ticket(req.session_id, summary)
        return {"run_id": str(run_id)}

    @app.get("/api/runs/{run_id}/events")
    async def stream_run_events(run_id: UUID) -> StreamingResponse:
        manager.get_run(run_id)

        async def _sse_generator() -> AsyncIterator[str]:
            async for event in manager.stream_events(run_id):
                yield f"data: {event.model_dump_json()}\n\n"

        return StreamingResponse(
            _sse_generator(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
            },
        )

    @app.post("/api/approvals/{approval_id}", status_code=204)
    async def submit_approval(approval_id: str, req: ApprovalDecisionBody) -> Response:
        manager.resolve_approval(approval_id, req.approved)
        return Response(status_code=204)

    @app.get("/api/skills", response_model=list[Skill])
    def list_skills() -> list[Skill]:
        return repo.list_skills()

    @app.get("/api/audit-logs", response_model=list[AuditLog])
    def list_audit_logs(
        session_id: str | None = Query(default=None),
        limit: int = Query(default=100, ge=0, le=500),
    ) -> list[AuditLog]:
        parsed_sid = _parse_optional_uuid(session_id, "session_id")
        return repo.list_audit_logs(session_id=parsed_sid, limit=limit)

    return app
