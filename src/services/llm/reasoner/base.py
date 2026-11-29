"""Reasoner protocol, the per-call VisualCheckMeter, and the visual-check constants."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Protocol

from src.core.errors import ValidationError
from src.db.models import InspectionAnswer
from src.schemas.inspection import SensorSummary, VisualCheckRequest, VisualCheckResult
from src.schemas.llm import ModelIdentity
from src.schemas.training import ChecklistProposalRequest

# The first ask plus one format re-ask on an unparseable reply.
VISUAL_CHECK_MAX_REQUESTS = 2
# Bump whenever build_visual_check_prompt changes what the model is asked: cached VLM
# observations are keyed by it, so old answers are never reused for a new prompt.
VISUAL_CHECK_PROMPT_VERSION = "vc-1"
# Longest error summary a VisualCheckMeter keeps (it ends up in the batch report).
VISUAL_CHECK_ERROR_CHARS = 500


@dataclass
class VisualCheckMeter:
    """Per-call cap and tally of the model requests one ``visual_check`` sends.

    A reasoner that sends requests sets ``metered`` and counts each request in ``sent``
    (the format re-ask included) and never sends more than ``max_requests``. A reasoner that
    does not report (``metered`` stays False) is counted as one request per call.

    ``error`` is set when a request itself failed (CLI exit, timeout, BackendError, provider
    unavailable) rather than the model answering without valid JSON; ``visual_check`` still
    returns None in both cases, so only a metering caller (the batch) tells them apart.
    """

    max_requests: int = VISUAL_CHECK_MAX_REQUESTS
    sent: int = 0
    metered: bool = False
    error: str | None = None

    def fail(self, exc: BaseException) -> None:
        """Record a failed request as a one-line summary (type and message, truncated)."""
        text = " ".join(f"{type(exc).__name__}: {exc}".split())
        self.error = text[:VISUAL_CHECK_ERROR_CHARS]

    @property
    def requests(self) -> int:
        return self.sent if self.metered else 1


_VISUAL_CHECK_METER: ContextVar[VisualCheckMeter | None] = ContextVar(
    "visual_check_meter", default=None
)


@contextmanager
def metered_visual_check(
    max_requests: int = VISUAL_CHECK_MAX_REQUESTS,
) -> Iterator[VisualCheckMeter]:
    """Meter the ``visual_check`` awaited inside this block (task-local, so concurrency-safe)."""
    if not 1 <= max_requests <= VISUAL_CHECK_MAX_REQUESTS:
        raise ValidationError(
            f"max_requests must be 1..{VISUAL_CHECK_MAX_REQUESTS}, got {max_requests}"
        )
    meter = VisualCheckMeter(max_requests=max_requests)
    token = _VISUAL_CHECK_METER.set(meter)
    try:
        yield meter
    finally:
        _VISUAL_CHECK_METER.reset(token)


def current_visual_check_meter() -> VisualCheckMeter | None:
    """The meter of the enclosing ``metered_visual_check`` block, if any."""
    return _VISUAL_CHECK_METER.get()


class Reasoner(Protocol):
    """Strategy interface for generating SKILL.md bodies and inspection answers."""

    @property
    def backend(self) -> str:
        """Identifier written to audit_logs.router_backend: 'rule' | 'cli' | 'api'."""
        ...

    @property
    def identity(self) -> ModelIdentity | None:
        """Provider, model name and effort answering ``visual_check`` (None: not a model)."""
        ...

    async def describe_defect(
        self,
        defect_name: str,
        description: str,
        summary: SensorSummary,
    ) -> str:
        """Generate the markdown body for a distilled SKILL.md."""
        ...

    async def compose_answer(self, answer: InspectionAnswer) -> str:
        """Generate the human-readable text field of an InspectionAnswer."""
        ...

    async def visual_check(self, request: VisualCheckRequest) -> VisualCheckResult | None:
        """Multimodal re-check of one visual node; None means "no opinion" (never raises)."""
        ...

    async def propose_checklists(self, request: ChecklistProposalRequest) -> list[str]:
        """Up to ``request.k`` rewritten checklists (untrusted text; [] = none, never raises)."""
        ...

    async def aclose(self) -> None:
        """Release any underlying client resources."""
        ...


def reasoner_identity(reasoner: Reasoner) -> ModelIdentity | None:
    """The reasoner's model identity; reasoners that do not report one count as None."""
    return getattr(reasoner, "identity", None)
