"""Job kind interface (Strategy) and the in-memory record of one supervised job."""

from __future__ import annotations

import asyncio
import sys
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, ClassVar

from pydantic import BaseModel

from src.core.config import Settings
from src.core.errors import ValidationError
from src.schemas.common import BatchEventType, BatchStatus

FINISHED = BatchEventType.FINISHED.value  # == TrainingEventType.FINISHED


class JobConflictError(ValidationError):
    """Raised when a job is started while another one (of any kind) is still running."""


@dataclass
class _Job:
    job_id: str
    kind: JobKind
    spec: BaseModel
    started_at: datetime
    events: list[Any] = field(default_factory=list)
    cond: asyncio.Condition = field(default_factory=asyncio.Condition)
    done: bool = False
    cancel_requested: bool = False
    process: asyncio.subprocess.Process | None = None
    returncode: int | None = None


class JobKind(ABC):
    """What one kind of job runs, where its files live, and how its report/events look."""

    name: ClassVar[str]
    command: ClassVar[str]  # src.main subcommand
    id_flag: ClassVar[str]
    spec_type: ClassVar[type[BaseModel]]
    event_type: ClassVar[type[BaseModel]]
    id_field: ClassVar[str]

    @abstractmethod
    def reports_dir(self, settings: Settings) -> Path: ...

    @abstractmethod
    def report_path(self, settings: Settings, job_id: str) -> Path: ...

    @abstractmethod
    def events_path(self, settings: Settings, job_id: str) -> Path: ...

    @abstractmethod
    def read_report(self, path: Path) -> Any: ...

    @abstractmethod
    def write_report(self, path: Path, report: Any) -> None: ...

    @abstractmethod
    def list_reports(self, settings: Settings) -> list[Any]: ...

    @abstractmethod
    def running_report(self, job_id: str, spec: BaseModel, started_at: datetime) -> Any: ...

    @abstractmethod
    def terminal_report(
        self, job: _Job, previous: Any | None, status: BatchStatus, error: str | None
    ) -> Any:
        """Final report for a process that exited without writing one."""

    @abstractmethod
    def finished_payload(self, report: Any) -> dict[str, Any]: ...

    def spec_path(self, settings: Settings, job_id: str) -> Path:
        return self.reports_dir(settings) / f"{job_id}.spec.json"

    def log_path(self, settings: Settings, job_id: str) -> Path:
        return self.reports_dir(settings) / f"{job_id}.log"

    def default_command(self, job_id: str, spec_file: Path, events_file: Path) -> list[str]:
        return [
            sys.executable,
            "-m",
            "src.main",
            self.command,
            "--spec-file",
            str(spec_file),
            "--events-file",
            str(events_file),
            self.id_flag,
            job_id,
        ]

    def parse_event(self, line: bytes | str) -> Any:
        return self.event_type.model_validate_json(line)

    def rebind(self, event: Any, job_id: str) -> Any:
        return event.model_copy(update={self.id_field: job_id})

    def make_event(self, job_id: str, seq: int, payload: dict[str, Any]) -> Any:
        return self.event_type.model_validate(
            {
                self.id_field: job_id,
                "seq": seq,
                "type": FINISHED,
                "payload": payload,
                "ts": datetime.now(UTC),
            }
        )
