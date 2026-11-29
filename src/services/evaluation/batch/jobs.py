"""Job ids, report files and event files shared by every job kind (batch, training, calibration)."""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from pydantic import BaseModel

from src.core.config import write_atomic
from src.core.errors import NotFoundError, ValidationError
from src.schemas.batch import BATCH_ID_PATTERN, BatchEvent

JOB_ID_RE = re.compile(BATCH_ID_PATTERN)

EmitEvent = Callable[[BatchEvent], Awaitable[None]]


def new_job_id(now: datetime | None = None) -> str:
    """Timestamped id shared by batch and prompt-training jobs."""
    stamp = (now or datetime.now(UTC)).strftime("%Y%m%dT%H%M%S")
    return f"{stamp}-{uuid4().hex[:8]}"


new_batch_id = new_job_id


def checked_job_id(job_id: str, kind: str = "batch") -> str:
    """Validate a job id (batch and training ids share one pattern and generator)."""
    if not JOB_ID_RE.fullmatch(job_id):
        raise ValidationError(f"Invalid {kind} id: {job_id!r}")
    return job_id


def checked_batch_id(batch_id: str) -> str:
    return checked_job_id(batch_id, "batch")


def job_file(directory: Path, job_id: str, kind: str, suffix: str) -> Path:
    """``<directory>/<job_id><suffix>`` for a validated job id of ``kind``."""
    return directory / f"{checked_job_id(job_id, kind)}{suffix}"


def write_json_report(path: Path, report: BaseModel) -> None:
    """Write a job report atomically as indented JSON."""
    write_atomic(path, (report.model_dump_json(indent=2) + "\n").encode("utf-8"))


def read_json_report[R: BaseModel](path: Path, model: type[R], label: str) -> R:
    """Read one job report; ``label`` names the kind in the not-found error."""
    if not path.is_file():
        raise NotFoundError(f"{label} report not found: {path.stem}")
    return model.model_validate_json(path.read_text(encoding="utf-8"))


class JsonlEventWriter:
    """Append each job event (batch or training) as one JSON line, flushed per event."""

    def __init__(self, path: Path) -> None:
        self._path = path
        path.parent.mkdir(parents=True, exist_ok=True)

    async def __call__(self, event: BaseModel) -> None:
        with self._path.open("a", encoding="utf-8") as fh:
            fh.write(event.model_dump_json() + "\n")
            fh.flush()


__all__ = [
    "JOB_ID_RE",
    "EmitEvent",
    "JsonlEventWriter",
    "checked_batch_id",
    "checked_job_id",
    "job_file",
    "new_batch_id",
    "new_job_id",
    "read_json_report",
    "write_json_report",
]
