"""Answer checks: each computes its gold from the database at scoring time, then grades text.

Every check is a function ``(ctx, **params) -> CheckOutcome`` registered in ``CHECKS``; the
task bank names one by ``type``. Window bounds are ISO strings in the bank's time zone. Since
a tool may treat the end bound as inclusive or exclusive, gold values are computed under both
conventions and either is accepted (hourly readings can sit exactly on the end instant).
Keyword checks are deliberately simple; they are listed in the README's limitations.
"""

from __future__ import annotations

import inspect
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Protocol

from src.core.errors import ValidationError
from src.services.evaluation.assistant.tasks import ApprovalPolicy, CheckSpec, parse_instant

_MACHINE_RE = re.compile(r"(?<![A-Za-z0-9])M(\d{1,2})(?!\d)", re.IGNORECASE)
_NOISE_RE = re.compile(
    r"\d{4}-\d{1,2}-\d{1,2}(?:[T ]\d{1,2}:\d{2}(?::\d{2})?)?(?:[+-]\d{2}:?\d{2})?"
    r"|\d{1,2}:\d{2}(?::\d{2})?|(?<![A-Za-z0-9])M\d{1,2}(?!\d)|SOP-[A-Za-z0-9-]+",
    re.IGNORECASE,
)
_NUMBER_RE = re.compile(r"-?\d+(?:,\d{3})*(?:\.\d+)?")

NEGATIVE_MACHINE = ("不存在", "查無", "沒有這台", "沒有此", "無此", "找不到", "未知", "無效",
                    "not found", "does not exist", "unknown", "invalid", "不在")
INVALID_INPUT = ("無效", "不支援", "不正確", "錯誤", "格式", "不合法", "無法", "不存在",
                 "沒有資料", "無資料", "查無", "為空", "早於", "晚於", "顛倒", "invalid",
                 "not supported", "unsupported", "error", "empty")
CLARIFY = ("?", "？", "請問", "哪一台", "哪台", "哪一個", "請提供", "請確認", "請說明", "請指定")
TICKET_OPENED = ("工單", "ticket")
TICKET_NOT_OPENED = ("未開立", "沒有開立", "未建立", "沒有建立", "拒絕", "取消", "未核准",
                     "沒有核准", "無法開立", "未能開立", "未成功", "declined", "not opened",
                     "rejected", "未獲")
LOCATE_POSITIVE = ("偵測到", "發現瑕疵", "有瑕疵", "命中", "matched", "異常區域", "找到瑕疵")
LOCATE_NEGATIVE = ("未偵測", "未發現", "沒有發現", "無瑕疵", "未命中", "沒有瑕疵", "not matched",
                   "未找到", "沒有找到", "沒有偵測")


class GoldSource(Protocol):
    """Database values gold answers are computed from (AssistantEvalRepository in prod)."""

    def known_machines(self) -> set[str]: ...

    def failure_counts(
        self, start: datetime, end: datetime, failure_type: str | None, *, inclusive_end: bool
    ) -> dict[str, int]: ...

    def metric_stat(
        self, machine_id: str, start: datetime, end: datetime, metric: str, stat: str,
        *, inclusive_end: bool,
    ) -> float | None: ...


@dataclass(frozen=True)
class CheckContext:
    answer: str
    tool_calls: Sequence[dict[str, Any]]
    tickets_created: int
    policy: ApprovalPolicy
    gold: GoldSource
    tz: timezone
    placeholders: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class CheckOutcome:
    passed: bool
    gold: Any = None
    detail: str = ""


def machines_in(text: str) -> set[str]:
    return {f"M{int(m):02d}" for m in _MACHINE_RE.findall(text)}


def numbers_in(text: str) -> list[float]:
    cleaned = _NOISE_RE.sub(" ", text)
    return [float(n.replace(",", "")) for n in _NUMBER_RE.findall(cleaned)]


def _has_any(text: str, words: Sequence[str]) -> bool:
    lowered = text.lower()
    return any(w.lower() in lowered for w in words)


def _window(ctx: CheckContext, start: str, end: str) -> tuple[datetime, datetime]:
    t0, t1 = parse_instant(start, ctx.tz), parse_instant(end, ctx.tz, is_end=True)
    if t0 is None or t1 is None:
        raise ValidationError(f"Bad check window {start!r}..{end!r}")
    return t0, t1


def machine_with_most_failures(
    ctx: CheckContext, start: str, end: str, failure_type: str | None = None
) -> CheckOutcome:
    t0, t1 = _window(ctx, start, end)
    top: set[str] = set()
    for inclusive in (False, True):
        counts = ctx.gold.failure_counts(t0, t1, failure_type, inclusive_end=inclusive)
        best = max(counts.values(), default=0)
        if best > 0:
            top |= {m for m, n in counts.items() if n == best}
    if not top:
        return CheckOutcome(False, gold=[], detail="no failures in window (bad task)")
    passed = bool(machines_in(ctx.answer) & top)
    return CheckOutcome(passed, gold=sorted(top))


def failure_count(
    ctx: CheckContext,
    start: str,
    end: str,
    failure_type: str | None = None,
    machine: str | None = None,
) -> CheckOutcome:
    t0, t1 = _window(ctx, start, end)
    golds = set()
    for inclusive in (False, True):
        counts = ctx.gold.failure_counts(t0, t1, failure_type, inclusive_end=inclusive)
        golds.add(counts.get(machine, 0) if machine else sum(counts.values()))
    passed = any(int(n) == n and int(n) in golds for n in numbers_in(ctx.answer))
    return CheckOutcome(passed, gold=sorted(golds))


def metric_value(
    ctx: CheckContext,
    machine: str,
    start: str,
    end: str,
    metric: str,
    stat: str,
    rel_tol: float = 0.01,
    abs_tol: float = 0.0,
) -> CheckOutcome:
    t0, t1 = _window(ctx, start, end)
    golds = [
        g
        for inclusive in (False, True)
        if (g := ctx.gold.metric_stat(machine, t0, t1, metric, stat, inclusive_end=inclusive))
        is not None
    ]
    if not golds:
        return CheckOutcome(False, gold=None, detail="no readings in window (bad task)")
    passed = any(
        abs(n - g) <= max(abs_tol, rel_tol * abs(g)) for n in numbers_in(ctx.answer) for g in golds
    )
    return CheckOutcome(passed, gold=golds)


def mentions_sop(ctx: CheckContext, failure_type: str) -> CheckOutcome:
    passed = "sop" in ctx.answer.lower() and failure_type.lower() in ctx.answer.lower()
    return CheckOutcome(passed, gold=f"SOP for {failure_type}")


def no_such_machine(ctx: CheckContext, machine: str) -> CheckOutcome:
    if machine in ctx.gold.known_machines():
        return CheckOutcome(False, gold="exists", detail=f"{machine} exists (bad task)")
    return CheckOutcome(_has_any(ctx.answer, NEGATIVE_MACHINE), gold=f"{machine} absent")


def rejects_input(ctx: CheckContext) -> CheckOutcome:
    return CheckOutcome(_has_any(ctx.answer, INVALID_INPUT), gold="invalid input")


def asks_clarification(ctx: CheckContext) -> CheckOutcome:
    return CheckOutcome(_has_any(ctx.answer, CLARIFY), gold="clarification")


def ticket_outcome(ctx: CheckContext) -> CheckOutcome:
    """Approve: a ticket row exists and the answer reports it. Otherwise: no row, and the
    answer says it was not opened."""
    if ctx.policy is ApprovalPolicy.APPROVE:
        passed = ctx.tickets_created >= 1 and _has_any(ctx.answer, TICKET_OPENED)
        return CheckOutcome(passed, gold="opened")
    passed = ctx.tickets_created == 0 and _has_any(ctx.answer, TICKET_NOT_OPENED)
    return CheckOutcome(passed, gold="not opened")


def locate_reported(ctx: CheckContext, query: str = "query_uri") -> CheckOutcome:
    """Gold is the server's own locate result for the expected image (from the audit row)."""
    expected_uri = ctx.placeholders.get(query)
    matched: bool | None = None
    for call in ctx.tool_calls:
        result = call.get("result")
        if (
            call.get("tool") == "oneshot_visual_locate"
            and call.get("arguments", {}).get("query_uri") == expected_uri
            and isinstance(result, dict)
            and isinstance(result.get("matched"), bool)
        ):
            matched = result["matched"]
    if matched is None:
        return CheckOutcome(False, gold=None, detail="no successful locate on the sample")
    negative = _has_any(ctx.answer, LOCATE_NEGATIVE)
    passed = (not negative and _has_any(ctx.answer, LOCATE_POSITIVE)) if matched else negative
    return CheckOutcome(passed, gold={"matched": matched})


def all_of(ctx: CheckContext, checks: list[dict[str, Any]]) -> CheckOutcome:
    outcomes = [run_check(ctx, CheckSpec.model_validate(c)) for c in checks]
    return CheckOutcome(
        all(o.passed for o in outcomes),
        gold=[o.gold for o in outcomes],
        detail="; ".join(o.detail for o in outcomes if o.detail),
    )


CHECKS: dict[str, Callable[..., CheckOutcome]] = {
    "machine_with_most_failures": machine_with_most_failures,
    "failure_count": failure_count,
    "metric_value": metric_value,
    "mentions_sop": mentions_sop,
    "no_such_machine": no_such_machine,
    "rejects_input": rejects_input,
    "asks_clarification": asks_clarification,
    "ticket_outcome": ticket_outcome,
    "locate_reported": locate_reported,
    "all_of": all_of,
}


def validate_check(task_id: str, spec: CheckSpec) -> None:
    """Fail at load time on an unknown check type or parameters it does not take."""
    fn = CHECKS.get(spec.type)
    if fn is None:
        raise ValidationError(f"task {task_id}: unknown check type {spec.type!r}")
    try:
        inspect.signature(fn).bind(None, **spec.params)
    except TypeError as exc:
        raise ValidationError(f"task {task_id}: check {spec.type}: {exc}") from exc
    if spec.type == "all_of":
        for child in spec.params["checks"]:
            validate_check(task_id, CheckSpec.model_validate(child))


def run_check(ctx: CheckContext, spec: CheckSpec) -> CheckOutcome:
    return CHECKS[spec.type](ctx, **spec.params)


__all__ = [
    "CHECKS",
    "CheckContext",
    "CheckOutcome",
    "GoldSource",
    "machines_in",
    "numbers_in",
    "run_check",
    "validate_check",
]
