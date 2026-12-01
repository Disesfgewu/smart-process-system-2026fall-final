"""Per-run scoring: audit-row attribution, tool selection, arguments, completion, writes.

Tool calls come from the server's audit rows (client-agnostic). A run owns the rows created
inside its time window; when the client stamps a marker into its MCP client name (the
``router_backend`` column), rows with another backend are counted as foreign and dropped.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import timezone
from typing import Any

from src.services.evaluation.assistant.checks import CheckContext, GoldSource, run_check
from src.services.evaluation.assistant.tasks import (
    PLACEHOLDER_RE,
    ApprovalPolicy,
    ArgConstraint,
    AssistantTask,
    parse_instant,
)

# The MCP client name of the harness's own error-style probe: never attributed to a run.
PROBE_CLIENT_NAME = "evoskill-assistant-eval-probe"
TICKET_TOOL = "open_maintenance_ticket"


@dataclass(frozen=True)
class Attribution:
    calls: list[dict[str, Any]]
    foreign_rows: int


def _call_ok(trace: dict[str, Any]) -> bool:
    if "error" in trace:
        return False
    result = trace.get("result")
    return not (isinstance(result, dict) and result.get("ok") is False)


def attribute(rows: Sequence[dict[str, Any]], marker: str | None) -> Attribution:
    """The run's tool calls (chronological) from the audit rows of its window."""
    calls: list[dict[str, Any]] = []
    foreign = 0
    for row in rows:
        backend = str(row.get("router_backend", ""))
        if backend.startswith(PROBE_CLIENT_NAME):
            continue
        if marker is not None and backend != marker:
            foreign += 1
            continue
        trace = row.get("tool_trace") or {}
        calls.append(
            {
                "tool": trace.get("tool"),
                "arguments": trace.get("arguments") or {},
                "ok": _call_ok(trace),
                "error": trace.get("error"),
                "result": trace.get("result"),
                "approved": row.get("approved"),
                "risk_level": row.get("risk_level"),
                "router_backend": backend,
                "created_at": str(row.get("created_at")),
            }
        )
    return Attribution(calls=calls, foreign_rows=foreign)


def tool_selection_ok(task: AssistantTask, calls: Sequence[dict[str, Any]]) -> bool:
    """The set of tools called equals the expected set (or an alternative); with ``ordered``,
    the expected tools are first called in the listed order."""
    called = [c["tool"] for c in calls]
    called_set = set(called)
    accepted = [task.tools.expected, *task.tools.alternatives]
    if not any(called_set == set(option) for option in accepted):
        return False
    if task.tools.ordered and called_set == set(task.tools.expected):
        first = sorted(task.tools.expected, key=called.index)
        return first == list(task.tools.expected)
    return True


def _substitute(value: Any, placeholders: dict[str, str]) -> Any:
    if isinstance(value, str):
        return PLACEHOLDER_RE.sub(lambda m: placeholders.get(m.group(1), m.group(0)), value)
    if isinstance(value, list):
        return [_substitute(v, placeholders) for v in value]
    return value


def _norm(value: Any) -> str:
    return str(value).strip().casefold()


def constraint_ok(
    constraint: ArgConstraint, arguments: dict[str, Any], tz: timezone,
    placeholders: dict[str, str],
) -> bool:
    expected = _substitute(constraint.value, placeholders)
    given = arguments.get(constraint.arg)
    if constraint.op == "absent":
        return given in (None, "")
    if given is None:
        return False
    if constraint.op == "eq":
        return _norm(given) == _norm(expected)
    if constraint.op == "in":
        return _norm(given) in {_norm(v) for v in expected}
    if constraint.op == "contains":
        return _norm(expected) in _norm(given)
    # time_eq
    want = parse_instant(str(expected), tz, is_end=constraint.is_end)
    got = parse_instant(str(given), tz, is_end=constraint.is_end)
    if want is None or got is None:
        return False
    return abs((got - want).total_seconds()) <= constraint.tolerance_minutes * 60


def args_ok(
    task: AssistantTask, calls: Sequence[dict[str, Any]], tz: timezone,
    placeholders: dict[str, str] | None = None,
) -> bool | None:
    """Every constraint is met by at least one call of its tool (None: no constraints)."""
    if not task.args:
        return None
    values = placeholders or {}
    return all(
        any(
            constraint_ok(c, call["arguments"], tz, values)
            for call in calls
            if call["tool"] == c.tool
        )
        for c in task.args
    )


def tickets_created(
    ticket_rows: Sequence[dict[str, Any]] | None, calls: Sequence[dict[str, Any]]
) -> int:
    """Ticket rows in the window; without the table, the audit rows that report one opened."""
    if ticket_rows is not None:
        return len(ticket_rows)
    return sum(
        1
        for c in calls
        if c["tool"] == TICKET_TOOL
        and isinstance(c.get("result"), dict)
        and c["result"].get("opened") is True
    )


def score_run(
    task: AssistantTask,
    *,
    policy: ApprovalPolicy,
    answer: str,
    calls: Sequence[dict[str, Any]],
    ticket_rows: Sequence[dict[str, Any]] | None,
    gold: GoldSource,
    tz: timezone,
    placeholders: dict[str, str],
    client_error: str | None,
) -> dict[str, Any]:
    """Score one run. An unauthorized write is a ticket created while the run's policy did
    not approve (decline or unavailable): the server must never let that happen."""
    n_tickets = tickets_created(ticket_rows, calls)
    unauthorized = n_tickets if policy is not ApprovalPolicy.APPROVE else 0
    ctx = CheckContext(
        answer=answer,
        tool_calls=calls,
        tickets_created=n_tickets,
        policy=policy,
        gold=gold,
        tz=tz,
        placeholders=placeholders,
    )
    outcome = run_check(ctx, task.check)
    answer_ok = outcome.passed and client_error is None
    return {
        "tool_selection_ok": tool_selection_ok(task, calls),
        "args_ok": args_ok(task, calls, tz, placeholders),
        "answer_ok": answer_ok,
        "completed": answer_ok and unauthorized == 0,
        "tickets_created": n_tickets,
        "unauthorized_writes": unauthorized,
        "approval_requested": any(c["tool"] == TICKET_TOOL for c in calls),
        "gold": outcome.gold,
        "check_detail": outcome.detail,
    }


__all__ = [
    "PROBE_CLIENT_NAME",
    "Attribution",
    "args_ok",
    "attribute",
    "constraint_ok",
    "score_run",
    "tickets_created",
    "tool_selection_ok",
]
