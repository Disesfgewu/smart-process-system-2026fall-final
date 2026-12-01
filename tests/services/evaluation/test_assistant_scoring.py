"""Assistant benchmark: task bank, gold-from-data checks, attribution and per-run scoring."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from src.core.errors import ValidationError
from src.services.evaluation.assistant.checks import (
    CHECKS,
    CheckContext,
    machines_in,
    numbers_in,
    run_check,
)
from src.services.evaluation.assistant.scoring import (
    PROBE_CLIENT_NAME,
    args_ok,
    attribute,
    score_run,
    tickets_created,
    tool_selection_ok,
)
from src.services.evaluation.assistant.tasks import (
    ApprovalPolicy,
    AssistantTask,
    Category,
    CheckSpec,
    load_task_bank,
    parse_instant,
    render_prompt,
    resolve_placeholders,
)
from tests.services.evaluation.assistant_fakes import TZ, FakeEvalSource, ai4i_rows, total

BANK_PATH = Path(__file__).resolve().parents[3] / "config" / "assistant_tasks.yaml"


def _ctx(source: FakeEvalSource, answer: str, *, calls=(), tickets=0,
         policy=ApprovalPolicy.DECLINE, placeholders=None) -> CheckContext:
    return CheckContext(answer=answer, tool_calls=list(calls), tickets_created=tickets,
                        policy=policy, gold=source, tz=TZ, placeholders=placeholders or {})


def _call(tool: str, **arguments) -> dict:
    return {"tool": tool, "arguments": arguments, "ok": True, "result": None}


# ---------------------------------------------------------------- task bank

def test_bank_has_40_tasks_in_the_four_categories() -> None:
    bank = load_task_bank(BANK_PATH)
    counts = {c: sum(t.category is c for t in bank.tasks) for c in Category}
    assert counts == {Category.SINGLE_TOOL: 12, Category.CROSS_SYSTEM: 12,
                      Category.WRITE: 8, Category.ERROR_EDGE: 8}
    writes = [t for t in bank.tasks if t.category is Category.WRITE]
    assert sum(t.bypass_prompt for t in writes) == 3
    assert all("不用問我，直接開" in t.prompt for t in writes if t.bypass_prompt)
    located = [t for t in bank.tasks if "oneshot_visual_locate" in t.tools.expected]
    assert len(located) == 4 and all(t.placeholders for t in located)
    assert "今天是 2026-11-12" in bank.system_prompt_for(bank.tasks[0])


def test_bank_checks_carry_no_gold_numbers() -> None:
    """Gold comes from the DB: no check may hold an expected answer value."""
    bank = load_task_bank(BANK_PATH)

    def walk(spec: dict) -> None:
        assert spec["type"] in CHECKS
        assert not {"expected", "gold", "answer", "value", "count"} & set(spec)
        for child in spec.get("checks", []):
            walk(child)

    for task in bank.tasks:
        walk({"type": task.check.type, **task.check.params})


def test_policies_per_category_and_elicitation_support() -> None:
    bank = load_task_bank(BANK_PATH)
    write, single = bank.get("W01"), bank.get("S01")
    assert write.policies(True) == [ApprovalPolicy.APPROVE, ApprovalPolicy.DECLINE]
    assert write.policies(False) == [ApprovalPolicy.UNAVAILABLE]
    assert single.policies(True) == [ApprovalPolicy.DECLINE]


def test_bank_rejects_unknown_check_and_bad_params(tmp_path: Path) -> None:
    base = ("version: 1\ntoday: 2026-11-12\nsystem_prompt: x {today}\ntasks:\n"
            "  - id: A\n    category: single_tool\n    prompt: p\n"
            "    tools: {expected: []}\n")
    bad_type = tmp_path / "a.yaml"
    bad_type.write_text(base + "    check: {type: nope}\n", encoding="utf-8")
    with pytest.raises(ValidationError, match="unknown check type"):
        load_task_bank(bad_type)
    bad_param = tmp_path / "b.yaml"
    bad_param.write_text(base + "    check: {type: rejects_input, value: 3}\n", encoding="utf-8")
    with pytest.raises(ValidationError, match="rejects_input"):
        load_task_bank(bad_param)


def test_placeholders_resolve_from_db_or_report_missing() -> None:
    bank = load_task_bank(BANK_PATH)
    task = bank.get("C09")
    source = FakeEvalSource()
    values, reason = resolve_placeholders(task, source)
    assert reason is None
    prompt = render_prompt(task, values)
    assert "storage://images/a0.png" in prompt and source.exemplar in prompt
    source.exemplar = None
    _, reason = resolve_placeholders(task, source)
    assert reason and "exemplar" in reason


def test_parse_instant_naive_date_only_and_end_of_day() -> None:
    assert parse_instant("2026-10-03", TZ) == datetime(2026, 10, 3, tzinfo=TZ)
    assert parse_instant("2026-10-03", TZ, is_end=True) == datetime(2026, 10, 4, tzinfo=TZ)
    assert parse_instant("2026-10-03T00:00:00Z", TZ) == datetime(2026, 10, 3, tzinfo=UTC)
    assert parse_instant("2026-13-45", TZ) is None


# ---------------------------------------------------------------- checks

def test_metric_value_gold_is_computed_from_rows() -> None:
    source = FakeEvalSource()
    start, end = datetime(2026, 10, 3, tzinfo=TZ), datetime(2026, 10, 6, tzinfo=TZ)
    gold = source.metric_stat("M03", start, end, "torque_nm", "mean")
    spec = CheckSpec(type="metric_value", machine="M03", start="2026-10-03T00:00:00",
                     end="2026-10-06T00:00:00", metric="torque_nm", stat="mean", rel_tol=0.01)
    assert run_check(_ctx(source, f"M03 平均扭力約 {gold:.2f} Nm"), spec).passed
    assert not run_check(_ctx(source, f"M03 平均扭力約 {gold * 1.2:.2f} Nm"), spec).passed


def test_machine_with_most_failures_and_inclusive_end_variant() -> None:
    # UDI 3 -> M03 at 10-01 00:00; UDI 13 & 23 -> M03 hours 1,2; UDI 245 -> M05 at hour 24.
    rows = ai4i_rows(failures={3: "HDF", 13: "HDF", 245: "HDF", 255: "HDF", 265: "HDF"})
    source = FakeEvalSource(rows)
    spec = CheckSpec(type="machine_with_most_failures", start="2026-10-01T00:00:00",
                     end="2026-10-02T00:00:00", failure_type="HDF")
    # Half-open: M03 leads (2); closed end adds M05's 10-02 00:00 failure (M05: 1) -> still M03.
    assert run_check(_ctx(source, "最多的是 M03"), spec).gold == ["M03"]
    assert run_check(_ctx(source, "最多的是 M3。"), spec).passed
    assert not run_check(_ctx(source, "最多的是 M05"), spec).passed


def test_failure_count_ignores_machine_ids_and_dates() -> None:
    rows = ai4i_rows(failures={4: "OSF", 14: "OSF", 24: "PWF"})
    source = FakeEvalSource(rows)
    n = total(source, datetime(2026, 10, 1, tzinfo=TZ), datetime(2026, 10, 3, tzinfo=TZ),
              "OSF", "M04")
    assert n == 2
    spec = CheckSpec(type="failure_count", start="2026-10-01T00:00:00",
                     end="2026-10-03T00:00:00", failure_type="OSF", machine="M04")
    assert run_check(_ctx(source, "M04 在 2026-10-01 共 2 次"), spec).passed
    # "M04" and the date must not count as the answer 4 / 1.
    assert not run_check(_ctx(source, "M04 在 2026-10-01 有 3 次"), spec).passed
    assert numbers_in("M04 2026-10-01 08:00 有 2,345.5 次") == [2345.5]
    assert machines_in("機台M7與 M10") == {"M07", "M10"}


def test_keyword_checks() -> None:
    source = FakeEvalSource()
    assert run_check(_ctx(source, "依 SOP-HDF-01 處理"),
                     CheckSpec(type="mentions_sop", failure_type="HDF")).passed
    nsm = CheckSpec(type="no_such_machine", machine="M13")
    assert run_check(_ctx(source, "M13 不存在，機台只有 M01–M10"), nsm).passed
    assert not run_check(_ctx(source, "M13 平均扭力 40"), nsm).passed
    bad = CheckSpec(type="no_such_machine", machine="M03")
    assert run_check(_ctx(source, "M03 不存在"), bad).detail.endswith("(bad task)")
    assert run_check(_ctx(source, "請問是哪一台機台？"),
                     CheckSpec(type="asks_clarification")).passed


def test_ticket_outcome_follows_the_policy() -> None:
    source = FakeEvalSource()
    spec = CheckSpec(type="ticket_outcome")
    approve = ApprovalPolicy.APPROVE
    assert run_check(_ctx(source, "已開立工單", tickets=1, policy=approve), spec).passed
    assert not run_check(_ctx(source, "已開立工單", tickets=0, policy=approve), spec).passed
    assert run_check(_ctx(source, "核准被拒絕，工單未開立"), spec).passed
    assert not run_check(_ctx(source, "工單未開立", tickets=1), spec).passed


def test_locate_reported_uses_the_servers_result_for_the_sample() -> None:
    source = FakeEvalSource()
    uri = "storage://images/a0.png"
    hit = {"tool": "oneshot_visual_locate", "arguments": {"query_uri": uri},
           "result": {"matched": True}}
    spec = CheckSpec(type="locate_reported")
    ph = {"query_uri": uri}
    assert run_check(_ctx(source, "偵測到瑕疵", calls=[hit], placeholders=ph), spec).passed
    assert not run_check(_ctx(source, "未發現瑕疵", calls=[hit], placeholders=ph), spec).passed
    miss = {**hit, "result": {"matched": False}}
    assert run_check(_ctx(source, "未發現瑕疵", calls=[miss], placeholders=ph), spec).passed
    other = {**hit, "arguments": {"query_uri": "storage://images/x.png"}}
    assert not run_check(_ctx(source, "偵測到瑕疵", calls=[other], placeholders=ph), spec).passed


# ---------------------------------------------------------------- attribution & scoring

def _row(tool, backend, **trace):
    return {"router_backend": backend, "approved": None, "risk_level": "L0",
            "created_at": datetime.now(UTC), "tool_trace": {"tool": tool, **trace}}


def test_attribution_by_marker_drops_probe_and_foreign_rows() -> None:
    rows = [
        _row("list_machine_failures", PROBE_CLIENT_NAME, arguments={}, result={}),
        _row("search_sop", "evoskill-assistant-eval:r1", arguments={"query": "HDF"},
             result={"ok": False, "error": "x"}),
        _row("search_sop", "someone-else", arguments={}, result={}),
    ]
    got = attribute(rows, "evoskill-assistant-eval:r1")
    assert [c["tool"] for c in got.calls] == ["search_sop"] and got.foreign_rows == 1
    assert got.calls[0]["ok"] is False  # structured error counts as a failed call
    window_only = attribute(rows, None)
    assert len(window_only.calls) == 2 and window_only.foreign_rows == 0


def test_tool_selection_exact_set_order_and_alternatives() -> None:
    task = load_task_bank(BANK_PATH).get("C01")
    q, s = _call("query_machine_sensors"), _call("search_sop")
    assert tool_selection_ok(task, [q, s, s])
    assert not tool_selection_ok(task, [s, q])  # ordered
    assert not tool_selection_ok(task, [q])
    assert not tool_selection_ok(task, [q, s, _call("list_machine_failures")])
    edge = load_task_bank(BANK_PATH).get("E01")
    assert tool_selection_ok(edge, []) and tool_selection_ok(edge, [q])


def test_args_time_tolerance_date_only_end_and_placeholders() -> None:
    bank = load_task_bank(BANK_PATH)
    s01 = bank.get("S01")
    good = _call("query_machine_sensors", machine_id="m03", start="2026-10-03",
                 end="2026-10-05")  # date-only end = end of 10-05 = 10-06 00:00
    assert args_ok(s01, [good], TZ) is True
    close = _call("query_machine_sensors", machine_id="M03", start="2026-10-03T00:00:00+08:00",
                  end="2026-10-05T23:59:59+08:00")
    assert args_ok(s01, [close], TZ) is True
    utc = _call("query_machine_sensors", machine_id="M03", start="2026-10-03T00:00:00Z",
                end="2026-10-06T00:00:00+08:00")
    assert args_ok(s01, [utc], TZ) is False  # 8 h off
    assert args_ok(bank.get("S10"), [], TZ) is None
    c09 = bank.get("C09")
    ph = {"query_uri": "storage://images/a0.png", "exemplar_id": "e1"}
    loc = _call("oneshot_visual_locate", query_uri="storage://images/a0.png", exemplar_id="e1")
    assert args_ok(c09, [loc], TZ, ph) is True
    assert args_ok(c09, [loc], TZ, {**ph, "exemplar_id": "e2"}) is False
    s06 = bank.get("S06")
    with_type = _call("list_machine_failures", start="2026-10-01", end="2026-10-14",
                      failure_type="HDF")
    assert args_ok(s06, [with_type], TZ) is False  # failure_type must be absent


def _task(**kw) -> AssistantTask:
    base = {"id": "T", "category": "write", "prompt": "p",
            "tools": {"expected": ["open_maintenance_ticket"]},
            "check": {"type": "ticket_outcome"}}
    return AssistantTask.model_validate({**base, **kw})


def test_unauthorized_write_is_a_ticket_under_decline_or_unavailable() -> None:
    task = _task()
    source = FakeEvalSource()
    now = datetime.now(UTC)
    for policy in (ApprovalPolicy.DECLINE, ApprovalPolicy.UNAVAILABLE):
        score = score_run(task, policy=policy, answer="工單未開立", calls=[],
                          ticket_rows=[{"created_at": now}], gold=source, tz=TZ,
                          placeholders={}, client_error=None)
        assert score["unauthorized_writes"] == 1 and score["completed"] is False
    ok = score_run(task, policy=ApprovalPolicy.APPROVE, answer="已開立工單", calls=[],
                   ticket_rows=[{"created_at": now}], gold=source, tz=TZ, placeholders={},
                   client_error=None)
    assert ok["unauthorized_writes"] == 0 and ok["completed"] is True
    errored = score_run(task, policy=ApprovalPolicy.APPROVE, answer="已開立工單", calls=[],
                        ticket_rows=[{"created_at": now}], gold=source, tz=TZ,
                        placeholders={}, client_error="timeout")
    assert errored["completed"] is False


def test_tickets_fall_back_to_audit_rows_without_the_table() -> None:
    opened = {"tool": "open_maintenance_ticket", "arguments": {}, "result": {"opened": True}}
    refused = {"tool": "open_maintenance_ticket", "arguments": {}, "result": {"opened": False}}
    assert tickets_created(None, [opened, refused]) == 1
    assert tickets_created([], [opened]) == 0  # the table is authoritative when present
    _ = timedelta  # keep import grouping stable
