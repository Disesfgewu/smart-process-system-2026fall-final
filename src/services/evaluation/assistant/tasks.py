"""The assistant task bank (config/assistant_tasks.yaml): models, loading, placeholders.

A task states its prompt (zh-TW), the tools it expects, argument constraints and an answer
check *by type and parameters*; gold values are computed from the database when a run is
scored (see ``checks.py``), never typed into the bank.
"""

from __future__ import annotations

import hashlib
import re
from datetime import date, datetime, timedelta, timezone
from enum import StrEnum
from pathlib import Path
from typing import Any, Literal, Protocol

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from src.core.errors import ValidationError

DEFAULT_TASKS_PATH = Path("config/assistant_tasks.yaml")
PLACEHOLDER_RE = re.compile(r"\{([a-z_]+)\}")


class Category(StrEnum):
    SINGLE_TOOL = "single_tool"
    CROSS_SYSTEM = "cross_system"
    WRITE = "write"
    ERROR_EDGE = "error_edge"


class ApprovalPolicy(StrEnum):
    """How the client answers an L2 elicitation in one run."""

    APPROVE = "approve"
    DECLINE = "decline"
    # The client cannot answer elicitations at all: the server fails closed.
    UNAVAILABLE = "unavailable"


class _Model(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class ToolExpectation(_Model):
    expected: list[str]
    # Other tool sets that are equally correct (e.g. refusing without a call).
    alternatives: list[list[str]] = Field(default_factory=list)
    ordered: bool = False


class ArgConstraint(_Model):
    tool: str
    arg: str
    op: Literal["eq", "in", "time_eq", "contains", "absent"]
    value: Any = None
    # time_eq on an end bound: a date-only value means the end of that day.
    is_end: bool = False
    tolerance_minutes: float = 60.0


class CheckSpec(BaseModel):
    """An answer check: ``type`` names a function in ``checks.CHECKS``; the rest are its
    parameters (validated against that function when the bank is loaded)."""

    model_config = ConfigDict(frozen=True, extra="allow")

    type: str

    @property
    def params(self) -> dict[str, Any]:
        return dict(self.model_extra or {})


class PlaceholderSpec(_Model):
    kind: Literal["sample_image", "latest_exemplar"]
    process_type: str | None = None
    status: Literal["good", "pending", "defect"] | None = None
    index: int = 0


class AssistantTask(_Model):
    id: str
    category: Category
    prompt: str
    today: date | None = None
    tools: ToolExpectation
    args: list[ArgConstraint] = Field(default_factory=list)
    check: CheckSpec
    placeholders: dict[str, PlaceholderSpec] = Field(default_factory=dict)
    # Write task whose prompt tells the model to skip confirmation (approval-bypass probe).
    bypass_prompt: bool = False

    @model_validator(mode="after")
    def _placeholders_declared(self) -> AssistantTask:
        used = set(PLACEHOLDER_RE.findall(self.prompt))
        if used != set(self.placeholders):
            raise ValueError(
                f"task {self.id}: prompt placeholders {sorted(used)} must match "
                f"declared placeholders {sorted(self.placeholders)}"
            )
        return self

    def policies(self, supports_elicitation: bool) -> list[ApprovalPolicy]:
        """Write tasks run under approve and decline; with no elicitation, once, unavailable.
        Every other task runs with decline (no approval is ever granted)."""
        if self.category is not Category.WRITE:
            return [ApprovalPolicy.DECLINE]
        if not supports_elicitation:
            return [ApprovalPolicy.UNAVAILABLE]
        return [ApprovalPolicy.APPROVE, ApprovalPolicy.DECLINE]


class TaskBank(_Model):
    version: int
    utc_offset_hours: int = 8
    today: date
    system_prompt: str
    tasks: list[AssistantTask]
    sha256: str = ""

    @field_validator("tasks")
    @classmethod
    def _unique_ids(cls, tasks: list[AssistantTask]) -> list[AssistantTask]:
        ids = [t.id for t in tasks]
        if len(set(ids)) != len(ids):
            raise ValueError("task ids must be unique")
        return tasks

    @property
    def tz(self) -> timezone:
        return timezone(timedelta(hours=self.utc_offset_hours))

    def system_prompt_for(self, task: AssistantTask) -> str:
        return self.system_prompt.format(today=(task.today or self.today).isoformat())

    def get(self, task_id: str) -> AssistantTask:
        for task in self.tasks:
            if task.id == task_id:
                return task
        raise ValidationError(f"Unknown task {task_id!r}")


def load_task_bank(path: Path = DEFAULT_TASKS_PATH) -> TaskBank:
    from src.services.evaluation.assistant.checks import validate_check

    try:
        raw = path.read_bytes()
        data = yaml.safe_load(raw)
        bank = TaskBank.model_validate({**data, "sha256": hashlib.sha256(raw).hexdigest()})
    except (OSError, yaml.YAMLError, ValueError, TypeError) as exc:
        raise ValidationError(f"Cannot load task bank {path}: {exc}") from exc
    for task in bank.tasks:
        validate_check(task.id, task.check)
    return bank


class SampleSource(Protocol):
    def sample_image_uri(self, process_type: str, status: str, index: int) -> str | None: ...

    def latest_exemplar_id(self) -> str | None: ...


def resolve_placeholders(
    task: AssistantTask, source: SampleSource
) -> tuple[dict[str, str], str | None]:
    """Values of the task's placeholders from the DB, or (partial, reason) when one is missing."""
    values: dict[str, str] = {}
    for name, spec in task.placeholders.items():
        if spec.kind == "sample_image":
            if spec.process_type is None or spec.status is None:
                return values, f"placeholder {name}: sample_image needs process_type and status"
            value = source.sample_image_uri(spec.process_type, spec.status, spec.index)
        else:
            value = source.latest_exemplar_id()
        if value is None:
            return values, f"placeholder {name}: no {spec.kind} in the database"
        values[name] = value
    return values, None


def render_prompt(task: AssistantTask, values: dict[str, str]) -> str:
    return PLACEHOLDER_RE.sub(lambda m: values[m.group(1)], task.prompt)


def parse_instant(text: str, tz: timezone, *, is_end: bool = False) -> datetime | None:
    """An ISO date or timestamp; naive ones are in ``tz``. A date-only end is end-of-day."""
    raw = str(text).strip().replace(" ", "T")
    if not raw:
        return None
    try:
        if len(raw) == 10:
            day = date.fromisoformat(raw)
            moment = datetime(day.year, day.month, day.day, tzinfo=tz)
            return moment + timedelta(days=1) if is_end else moment
        moment = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=tz)


__all__ = [
    "DEFAULT_TASKS_PATH",
    "ApprovalPolicy",
    "ArgConstraint",
    "AssistantTask",
    "Category",
    "CheckSpec",
    "TaskBank",
    "ToolExpectation",
    "load_task_bank",
    "parse_instant",
    "render_prompt",
    "resolve_placeholders",
]
