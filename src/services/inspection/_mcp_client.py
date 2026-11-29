"""MCP client transport, error decoding, elicitation parsing, and run-event helpers."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from http import HTTPStatus
from typing import Any, Literal
from uuid import UUID

import mcp.types as types
from mcp import ClientSession
from mcp.client.session import ElicitationFnT
from mcp.client.streamable_http import streamablehttp_client
from mcp.shared.exceptions import McpError

from src.core.errors import (
    BackendError,
    EvoSkillError,
    NotFoundError,
    SafetyError,
    ValidationError,
)
from src.schemas.common import RunEventType, Verdict, VisualHitSource
from src.schemas.inspection import LocateResult, RunEvent, SensorSummary, VisualCheckResult
from src.schemas.skill import SkillAuditReport, SkillSpec
from src.services.llm.decision import DecisionRule, RawDecision
from src.services.sensors import holds
from src.services.skills.audit import review

Emit = Callable[[RunEvent], Awaitable[None]]
ElicitationFn = ElicitationFnT
Connect = Callable[
    [ElicitationFn | None, types.Implementation],
    AbstractAsyncContextManager[ClientSession],
]

_TOOL_ERROR_TYPES: dict[str, type[EvoSkillError]] = {
    "ValidationError": ValidationError,
    "NotFoundError": NotFoundError,
    "SafetyError": SafetyError,
    "BackendError": BackendError,
}


_VERDICT_SEVERITY: dict[Verdict, int] = {
    Verdict.INCONCLUSIVE: 0,
    Verdict.NOT_DETECTED: 1,
    Verdict.SUSPECTED: 2,
    Verdict.DEFECT_CONFIRMED: 3,
}


VlmRecheckMode = Literal["off", "on_miss", "always"]


@dataclass(frozen=True, slots=True)
class VisualDecision:
    """Outcome of the visual-hit rule for one image against one visual skill."""

    hit: bool
    vlm_hit: bool
    hit_by: VisualHitSource | None


def needs_visual_recheck(mode: VlmRecheckMode, locate_matched: bool) -> bool:
    """Whether the VLM re-check runs: never when off, only on a locate miss when on_miss."""
    return mode == "always" or (mode == "on_miss" and not locate_matched)


def decide_visual_hit(
    locate_matched: bool,
    check: VisualCheckResult | None,
    *,
    min_confidence: float | None = None,
    rule: DecisionRule | None = None,
) -> VisualDecision:
    """Sole visual-hit rule (harness and batch evaluation share it).

    Visual hit = locate matched or the decision rule calls the VLM answer a defect; ``rule``
    defaults to the raw rule (VLM judged defect with confidence >= ``min_confidence``).
    A missing VLM opinion (None) never contributes a hit.
    """
    if rule is None:
        if min_confidence is None:
            raise ValueError("decide_visual_hit needs a rule or min_confidence")
        rule = RawDecision(min_confidence)
    vlm_hit = check is not None and rule.vlm_defect(check)
    hit_by: VisualHitSource | None = "locate" if locate_matched else ("vlm" if vlm_hit else None)
    return VisualDecision(hit=locate_matched or vlm_hit, vlm_hit=vlm_hit, hit_by=hit_by)


def _default_connect(
    mcp_url: str,
    *,
    tool_timeout_s: float = 120.0,
    publish_timeout_s: float = 600.0,
) -> Connect:
    """Build the default streamable-HTTP MCP connector for Settings.mcp_url."""
    sse_read_timeout = max(tool_timeout_s, publish_timeout_s)

    @asynccontextmanager
    async def _connect(
        elicitation_callback: ElicitationFn | None,
        client_info: types.Implementation,
    ) -> AsyncIterator[ClientSession]:
        async with streamablehttp_client(
            mcp_url,
            sse_read_timeout=sse_read_timeout,
        ) as (read_stream, write_stream, _):
            async with ClientSession(
                read_stream,
                write_stream,
                elicitation_callback=elicitation_callback,
                client_info=client_info,
            ) as session:
                await asyncio.wait_for(session.initialize(), timeout=tool_timeout_s)
                yield session

    return _connect


def _is_mcp_timeout(exc: BaseException) -> bool:
    return isinstance(exc, TimeoutError) or (
        isinstance(exc, McpError) and exc.error.code == HTTPStatus.REQUEST_TIMEOUT
    )


def _extract_tool_text(result: types.CallToolResult) -> str:
    parts = [
        block.text
        for block in result.content
        if isinstance(block, types.TextContent) and block.text
    ]
    return "\n".join(parts)


def _error_from_tool_message(tool_name: str, message: str) -> EvoSkillError:
    prefix, sep, rest = message.partition(": ")
    if sep and prefix in _TOOL_ERROR_TYPES:
        return _TOOL_ERROR_TYPES[prefix](rest)
    detail = message or f"MCP tool {tool_name!r} returned an error"
    return BackendError(detail)


def _parse_elicitation_message(
    message: str,
    fallback_md: str,
) -> tuple[SkillAuditReport, str]:
    """Extract (SkillAuditReport, rule_md) from the server elicitation prompt."""
    skill_md = fallback_md
    marker = "\n\nSKILL.md:\n"
    if marker in message:
        header, tail = message.split(marker, 1)
        skill_md = tail
    else:
        header = message

    report: SkillAuditReport | None = None
    for line in header.splitlines():
        if line.startswith("Audit report: "):
            raw_json = line[len("Audit report: ") :].strip()
            try:
                report = SkillAuditReport.model_validate_json(raw_json)
            except Exception:
                report = None
            break

    if report is None:
        report = review(skill_md)
    return report, skill_md


def _extract_node_evidence(
    spec: SkillSpec,
    detection: LocateResult | None,
    sensor: SensorSummary | None,
) -> tuple[bool, bool, int, bool]:
    """Extract (visual_hit, has_exemplar, n_conditions, conditions_hold) for a DAG node."""
    has_exemplar = spec.exemplar_id is not None
    visual_hit = detection is not None and detection.visual_hit
    n_conditions = len(spec.sensor_conditions)
    conditions_hold = (
        sensor is not None and all(holds(cond, sensor) for cond in spec.sensor_conditions)
        if n_conditions > 0
        else True
    )
    return visual_hit, has_exemplar, n_conditions, conditions_hold


def _make_emitter(
    run_id: UUID,
    emit: Emit,
) -> Callable[[RunEventType, dict[str, Any]], Awaitable[None]]:
    seq = 0

    async def _emit(event_type: RunEventType, payload: dict[str, Any]) -> None:
        nonlocal seq
        seq += 1
        await emit(
            RunEvent(
                run_id=run_id,
                seq=seq,
                type=event_type,
                payload=payload,
                ts=datetime.now(UTC),
            )
        )

    return _emit
