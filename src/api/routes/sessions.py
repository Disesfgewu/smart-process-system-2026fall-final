"""Inspection session listing, upload creation, and detection listing routes."""

from __future__ import annotations

import csv
import io
import math
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from fastapi import APIRouter, File, Form, UploadFile
from PIL import Image, UnidentifiedImageError

from src.api.deps import RepoDep, SettingsDep
from src.core.config import storage_path, storage_uri, write_atomic
from src.core.errors import ValidationError
from src.db.models.detection import Detection
from src.db.models.sensor import SensorReading
from src.db.models.session import InspectionSession
from src.schemas.common import Metric, SessionStatus

MAX_UPLOAD_BYTES = 10 * 1024 * 1024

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

router = APIRouter()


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


def _decode_telemetry_csv(raw: bytes) -> str:
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValidationError(f"telemetry_csv must be valid UTF-8: {exc}") from exc


def _normalize_telemetry_headers(fieldnames: Sequence[str] | None) -> list[str]:
    """Lower-case and validate the CSV header row against the allowed telemetry columns."""
    if not fieldnames:
        raise ValidationError("telemetry_csv is missing a header row")

    normalized_headers = [name.strip().lower() for name in fieldnames if name is not None]
    if len(normalized_headers) != len(fieldnames) or any(not col for col in normalized_headers):
        raise ValidationError("telemetry_csv contains empty header names")

    unknown = [col for col in normalized_headers if col not in _ALLOWED_CSV_COLUMNS]
    if unknown:
        raise ValidationError(f"telemetry_csv contains unsupported columns: {unknown}")

    if not any(col in _METRIC_COLUMNS for col in normalized_headers):
        raise ValidationError(
            "telemetry_csv must contain at least one metric column "
            f"({', '.join(sorted(_METRIC_COLUMNS))})"
        )
    return normalized_headers


def _parse_row_timestamp(row: dict[str, str], row_idx: int, base_ts: datetime) -> datetime:
    """Parse the optional `ts` cell; rows without one are spaced one second after `base_ts`."""
    raw_ts = (row.get("ts") or "").strip()
    if not raw_ts:
        return base_ts + timedelta(seconds=row_idx - 1)
    try:
        parsed_ts = datetime.fromisoformat(raw_ts)
    except ValueError as exc:
        raise ValidationError(
            f"telemetry_csv row {row_idx} has invalid timestamp {raw_ts!r}"
        ) from exc
    if parsed_ts.tzinfo is None:
        parsed_ts = parsed_ts.replace(tzinfo=UTC)
    return parsed_ts


def _parse_metric_cell(raw_val: str, row_idx: int, col: str) -> float | None:
    """Parse one metric cell: blank means None, otherwise a finite float4-range number."""
    if raw_val == "":
        return None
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
    return num


def _parse_telemetry_row(
    row: dict[str, str],
    row_idx: int,
    session_id: UUID,
    base_ts: datetime,
) -> SensorReading | None:
    """Convert one CSV row into a SensorReading; fully blank rows yield None."""
    if None in row:
        raise ValidationError(f"telemetry_csv row {row_idx} has extra unheadered values")
    if all(val is None or val.strip() == "" for val in row.values()):
        return None

    parsed_ts = _parse_row_timestamp(row, row_idx, base_ts)
    values: dict[str, float | None] = {
        col: _parse_metric_cell((row.get(col) or "").strip(), row_idx, col)
        for col in _METRIC_COLUMNS
    }
    return SensorReading(
        reading_id=uuid4(),
        session_id=session_id,
        ts=parsed_ts,
        bed_temp_c=values["bed_temp_c"],
        flow_rate_pct=values["flow_rate_pct"],
        z_offset_mm=values["z_offset_mm"],
        spindle_amp=values["spindle_amp"],
    )


def _parse_telemetry_csv(
    raw: bytes,
    session_id: UUID,
    base_ts: datetime,
) -> list[SensorReading]:
    reader = csv.DictReader(io.StringIO(_decode_telemetry_csv(raw)))
    reader.fieldnames = _normalize_telemetry_headers(reader.fieldnames)

    readings: list[SensorReading] = []
    for row_idx, row in enumerate(reader, start=1):
        reading = _parse_telemetry_row(row, row_idx, session_id, base_ts)
        if reading is not None:
            readings.append(reading)

    if not readings:
        raise ValidationError("telemetry_csv contains no telemetry rows")
    return readings


@router.get("/api/sessions", response_model=list[InspectionSession])
def list_sessions(repo: RepoDep) -> list[InspectionSession]:
    return repo.list_sessions()


@router.post("/api/sessions", response_model=InspectionSession)
async def create_session(
    settings: SettingsDep,
    repo: RepoDep,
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


@router.get("/api/sessions/{session_id}/detections", response_model=list[Detection])
def list_session_detections(session_id: UUID, repo: RepoDep) -> list[Detection]:
    repo.get_session(session_id)
    return repo.list_detections(session_id)
