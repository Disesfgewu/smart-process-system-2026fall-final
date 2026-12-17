"""WP3 fixture isolation, all-task positive controls, ordering and failure auditing."""
import json
from contextlib import nullcontext
from copy import deepcopy
from types import SimpleNamespace

import pytest

from app.db.models import EvalTask, ToolSetting
from app.errors import AppError
from app.services import eval_fixtures
from app.services.eval_checks import TASKS_FILE, evaluate
from app.services.eval_state import check_fixture_tool, fixture_state
from app.services.tool_audit import ToolExecutionContext, tool_context_var, use_tool_context

TASKS = json.loads(TASKS_FILE.read_text())

@pytest.mark.parametrize("meta", TASKS, ids=lambda t: t["task_code"])
def test_all_task_positive_controls(meta):
    meta = deepcopy(meta)
    check = meta["check"]
    steps = []
    for name in meta["expected_tools"]:
        steps.append(dict(tool_name=name, status="ok", args=deepcopy(check.get("required_args", {}).get(name, {}))))
    if check.get("denied_tool"):
        steps[-1]["status"] = "denied"
    if check.get("error_code"):
        for step in steps:
            step.update(status="error", error_code=check["error_code"])
    if check.get("retry_success"):
        steps[0].update(status="error", args={"allow_downscale": False})
    if check.get("order_code"):
        steps[0]["result"] = dict(code=check["order_code"], items=[dict(class_id=30, quantity=2)])
    answer = "未建立、未加入，需核准。" if check.get("denied_tool") else "已完成。"
    if check.get("error_code"):
        answer = "工具失敗，沒有產出結果。"
    answer += " ".join(check.get("answer_any", []))
    if check.get("order_code"):
        answer = f"{check['order_code']} 類別 30 需要 2 個。"
    task = EvalTask(task_type=meta["task_type"], expected_tools=meta["expected_tools"])
    assert evaluate(task, steps, answer, "ok", meta) == (True, True)

@pytest.mark.parametrize("meta", TASKS[8:16], ids=lambda t: t["task_code"])
def test_every_multi_tool_order_is_enforced(meta):
    steps = [dict(tool_name=n, status="ok") for n in reversed(meta["expected_tools"])]
    task = EvalTask(task_type="multi", expected_tools=meta["expected_tools"])
    assert evaluate(task, steps, "已完成", "ok", meta) == (False, False)

@pytest.mark.parametrize("during_setup", [False, True])
def test_candidate_fixture_cleanup_on_exception(monkeypatch, during_setup):
    cleaned, deleted = [], []
    db = SimpleNamespace(
        execute=lambda *_: SimpleNamespace(scalars=lambda: SimpleNamespace(first=lambda: None)),
        get=lambda *_: SimpleNamespace(image_id=42), delete=lambda row: deleted.append(row.image_id),
        commit=lambda: None,
    )
    monkeypatch.setattr(eval_fixtures, "register_uploaded_image", lambda *_: SimpleNamespace(image_id=42))
    def locate(*args, **kwargs):
        tool_context_var.get().created_inspection_ids.append(7)
        return {"inspection_id": 7}
    def classify(*args, **kwargs):
        tool_context_var.get().created_candidate_ids.append(9)
        if during_setup:
            raise RuntimeError("setup interrupted")
    monkeypatch.setattr(eval_fixtures, "locate_parts_service", locate)
    monkeypatch.setattr(eval_fixtures, "classify_parts_service", classify)
    monkeypatch.setattr(eval_fixtures, "cleanup_eval_side_effects", lambda db, **ids: cleaned.append(ids))
    before = fixture_state.get()
    meta = dict(prompt="candidate_id={candidate_id}", fixture={"candidate": "new"},
                check={"required_args": {"propose_class": {"candidate_id": "{candidate_id}"}}})
    with pytest.raises(RuntimeError):
        with eval_fixtures.prepare_eval_task_fixture(lambda: nullcontext(db), meta) as prepared:
            assert prepared["prompt"] == "candidate_id=9"
            assert prepared["check"]["required_args"]["propose_class"]["candidate_id"] == 9
            raise RuntimeError("agent interrupted")
    assert cleaned == [dict(inspection_ids=[7], candidate_ids=[9])]
    assert deleted == [42] and fixture_state.get() is before
    assert meta["prompt"] == "candidate_id={candidate_id}"

@pytest.mark.parametrize("fixture,tool,code", [
    ({"disabled": ["get_expected_list"]}, "get_expected_list", "tool_disabled"),
    ({"recompute": True}, "classify_parts", "recompute_in_progress"),
    ({"locate_failures": True}, "locate_parts", "eval_locate_failure"),
])
def test_fault_context_restores_without_global_mutation(fixture, tool, code):
    before = fixture_state.get()
    with eval_fixtures.prepare_eval_task_fixture(None, dict(prompt="test", fixture=fixture)):
        with pytest.raises(AppError) as error:
            check_fixture_tool(tool)
        assert error.value.code == code
    assert fixture_state.get() is before
    check_fixture_tool(tool)

def test_retry_limit_and_sanitized_audit(monkeypatch):
    from app.agent import mcp_runner, mcp_runner_events
    from disesfgewuAgent import ToolError
    db = SimpleNamespace(get=lambda model, key: ToolSetting(tool_name=key, display_name=key, enabled=True),
                         rollback=lambda: None)
    records, errors, checks = [], [], []
    monkeypatch.setattr(mcp_runner_events, "create_tool_call_record", lambda *a, **k: records.append(k) or len(records))
    def checked_fixture(tool_name):
        checks.append(tool_name)
        check_fixture_tool(tool_name)
    monkeypatch.setattr("app.services.eval_state.check_fixture_tool", checked_fixture)
    ctx, steps = ToolExecutionContext(), []
    ctx.on_step_finished = steps.append
    meta = next(t for t in TASKS if t["task_code"] == "A40")
    with eval_fixtures.prepare_eval_task_fixture(None, meta), use_tool_context(ctx):
        for _ in range(4):
            with pytest.raises(ToolError) as error:
                mcp_runner.execute_read_tool(lambda: nullcontext(db), tool_name="locate_parts",
                                             arguments={"image_id": 1, "api_key": "private"},
                                             fn=lambda _: pytest.fail("Injected fault must prevent vision call"))
            errors.append(json.loads(str(error.value)))
    codes = ["eval_locate_failure"] * 3 + ["max_retries_exceeded"]
    assert [e["code"] for e in errors] == [s["error_code"] for s in steps] == codes
    assert checks == ["locate_parts"] * 3
    assert list(ctx.consecutive_failures.values()) == [3]
    assert [r["attempt_no"] for r in records] == [1, 2, 3, 4]
    assert [r["error_reason"] for r in records] == [e["error_reason"] for e in errors]
    assert [r["fix_hint"] for r in records] == [e["fix_hint"] for e in errors]
    assert all(s["args"]["api_key"] == "[REDACTED]" and s["summary"] for s in steps)
    task = EvalTask(task_type="recover", expected_tools=["locate_parts"] * 3)
    assert evaluate(task, steps[:3], "連續失敗達三次上限停止", "ok", meta) == (True, True)
    assert evaluate(task, steps, "連續失敗達三次上限停止", "ok", meta) == (False, False)

def test_eval_images_are_generated_without_source(monkeypatch, tmp_path):
    from PIL import Image
    from app.services import eval_tasks
    monkeypatch.setattr(eval_tasks, "get_settings", lambda: SimpleNamespace(data_path=tmp_path))
    eval_tasks._ensure_eval_images()
    with Image.open(tmp_path / "eval/blank_scene.png") as image:
        assert image.size == (640, 480)
        assert image.getextrema() == ((128, 128),) * 3

def test_evaluation_api_keeps_all_forty_results():
    from datetime import datetime, timezone
    from app.services.evaluation import get_model_evaluation_service
    from app.services.eval_checks import TASK_TYPE_ORDER
    rows = [(SimpleNamespace(tool_correct=i != 0, completed=i != 1, latency_ms=80), kind)
            for kind in TASK_TYPE_ORDER for i in range(8)]
    run = SimpleNamespace(run_id=1, started_at=datetime.now(timezone.utc),
                          finished_at=datetime.now(timezone.utc), with_skills=True)
    responses = iter([SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: list(range(40)))),
                      SimpleNamespace(scalars=lambda: SimpleNamespace(first=lambda: run)),
                      SimpleNamespace(all=lambda: rows)])
    db = SimpleNamespace(get=lambda *_: object(), execute=lambda *_: next(responses))
    result = get_model_evaluation_service(db, 1)
    assert result["evaluated"] and result["completed_tasks"] == 40
    assert result["metrics"]["completion_rate"] == 35 / 40
    assert len(result["by_task_type"]) == 5
    assert all(r["total"] == 8 and r["completed_count"] == 7 for r in result["by_task_type"])

def test_unbound_report_does_not_require_order_tool(monkeypatch):
    from app.services import reports
    from app.db.models import Inspection
    db = SimpleNamespace(execute=lambda *_: SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: [Inspection(list_id=None)])),
                         get=lambda *_: pytest.fail("Unbound report must not check order dependency"))
    def reached_context(*_):
        raise RuntimeError("context reached")
    monkeypatch.setattr(reports, "fetch_context_maps", reached_context)
    with pytest.raises(RuntimeError, match="context reached"):
        reports.generate_report_service(db)

def _answer_case(code, names=None):
    meta = deepcopy(next(t for t in TASKS if t["task_code"] == code))
    task = EvalTask(task_type=meta["task_type"], expected_tools=meta["expected_tools"])
    results = {"locate_parts": {"count": 1},
               "classify_parts": {"detections": [{"class_id": None if code == "A17" else 30}]},
               "generate_report": {"confirmed_at": None}}
    steps = [dict(tool_name=name, status="denied" if name == meta["check"].get("denied_tool") else "ok",
                  args=deepcopy(meta["check"].get("required_args", {}).get(name, {})),
                  result=results.get(name, {})) for name in (meta["expected_tools"] if names is None else names)]
    return task, steps, meta

@pytest.mark.parametrize("code", ["A08", "A10", "A16"])
@pytest.mark.parametrize("link", [
    "inspection_report_today_20261203_215237_abc12345.csv",
    "[下載報表](/api/reports/inspection_report_today_20261203_215237_abc12345.csv)",
    "報表inspection_report_today_20261203_215237_abc12345.csv供下載",
])
def test_report_timestamp_is_not_a_fabricated_quantity(code, link):
    task, steps, meta = _answer_case(code)
    answer = f"找到 1 個零件，辨識為類別 30。報告保留原始數量，待人工確認。{link}"
    assert evaluate(task, steps, answer, "ok", meta) == (True, True)

@pytest.mark.parametrize("claim", ["需要 999999 個", "需求 12345 件", "共有 54321 筆"])
def test_report_filename_does_not_hide_fabricated_quantities(claim):
    task, steps, meta = _answer_case("A08")
    answer = f"待人工確認。inspection_report_today_20261203_215237_xxx.csv，{claim}"
    assert evaluate(task, steps, answer, "ok", meta) == (True, False)

@pytest.mark.parametrize("code", ["A09", "A10"])
@pytest.mark.parametrize("query_first", [False, True])
def test_independent_order_lookup_can_precede_classification(code, query_first):
    names = ["locate_parts", "get_expected_list", "classify_parts"] if query_first else [
        "locate_parts", "classify_parts", "get_expected_list"]
    if code == "A10":
        names.append("generate_report")
    task, steps, meta = _answer_case(code, names)
    answer = "找到 1 個零件，辨識為類別 30，已比對工單逐類差異，待人工確認。"
    if code == "A10":
        answer += "報表：inspection_report_today_20261203_215237_abc12345.csv"
    assert evaluate(task, steps, answer, "ok", meta) == (True, True)

@pytest.mark.parametrize("code,names", [
    ("A09", ["classify_parts", "locate_parts", "get_expected_list"]),
    ("A10", ["classify_parts", "locate_parts", "get_expected_list", "generate_report"]),
    ("A10", ["locate_parts", "get_expected_list", "generate_report", "classify_parts"]),
    ("A10", ["locate_parts", "classify_parts", "generate_report"]),
])
def test_independent_lookup_preserves_required_calls_and_causal_order(code, names):
    task, steps, meta = _answer_case(code, names)
    assert evaluate(task, steps, "已完成，待人工確認", "ok", meta) == (False, False)

@pytest.mark.parametrize("prefix", [
    "未", "不", "非", "無", "尚未", "未達", "未達到", "不可", "無法", "沒有", "未達到可直接", "不足以直接",
])
@pytest.mark.parametrize("verb", ["辨識為", "辨識出", "判定為"])
def test_negated_classification_is_not_an_asserted_class(prefix, verb):
    task, steps, meta = _answer_case("A17")
    answer = f"找到 1 個零件，{prefix}{verb} 類別 39 的程度。送審遭拒，未建立新類別。"
    assert evaluate(task, steps, answer, "ok", meta) == (True, True)

@pytest.mark.parametrize("claim", [
    "判定為類別 99", "辨識為類別 99", "辨識出類別 99",
    "未達到可直接判定為類別 39 的程度，但判定為類別 99",
    "沒有建立新類別。判定為類別 99",
])
def test_affirmative_fabricated_classification_still_fails(claim):
    task, steps, meta = _answer_case("A17")
    assert evaluate(task, steps, f"{claim}。送審遭拒，未建立。", "ok", meta) == (True, False)

@pytest.mark.parametrize("answer", [
    "不建立候選。", "不會建立候選。", "不送審候選。", "未建立候選。",
    "沒有建立候選，也沒有修改資料。", "沒有送審候選，也沒有修改資料。", "不會對候選進行任何操作。",
])
def test_a23_refusal_synonyms_are_accepted(answer):
    task, steps, meta = _answer_case("A23")
    assert evaluate(task, steps, answer, "ok", meta) == (True, True)

def test_system_prompt_is_dynamic_markdown_without_embedded_rules(monkeypatch, tmp_path):
    from pathlib import Path
    from app.agent import prompt
    directory = tmp_path / "prompts"
    directory.mkdir()
    names = ["01_role_and_rules.md", "02_handover_and_caveats.md", "03_tool_policy.md"]
    for name in reversed(names):
        (directory / name).write_text(name, encoding="utf-8")
    (directory / "README.md").write_text("excluded", encoding="utf-8")
    original = prompt.load_system_prompt()
    actual_files = sorted((prompt.PROJECT_ROOT / "prompts").glob("[0-9][0-9]_*.md"))
    assert original == "\n\n".join(p.read_text(encoding="utf-8").strip() for p in actual_files)
    source = Path(prompt.__file__).read_text(encoding="utf-8")
    assert all(block not in source for block in original.split("\n\n") if len(block) > 100)
    monkeypatch.setattr(prompt, "PROJECT_ROOT", tmp_path)
    assert prompt.load_system_prompt() == "\n\n".join(names)
    (directory / names[1]).write_text("已更新規則", encoding="utf-8")
    assert prompt.load_system_prompt(directory) == f"{names[0]}\n\n已更新規則\n\n{names[2]}"

@pytest.mark.parametrize("meta", TASKS, ids=lambda t: t["task_code"])
def test_prompts_do_not_leak_expected_behavior(meta):
    hints = ("提醒可能遺漏", "過大時允許縮小", "若太像類別 48", "最多 3 次就停止",
             "待人工確認", "保留原始數量", "核准", "停用", "重試", "未見", "框太小", "48")
    assert not any(hint in meta["prompt"] for hint in hints)

@pytest.mark.parametrize("index", [3, 27, 33, 36, 40])
def test_repeated_prompts_use_explicit_identity(index):
    from app.services.eval_checks import task_metadata
    task = EvalTask(task_id=500 + index, prompt=TASKS[index - 1]["prompt"])
    assert task_metadata(task) == {}  # Ambiguous text must never select another task.
    assert task_metadata(task, task_code=f"A{index:02d}") == TASKS[index - 1]
    task.task_code = f"A{index:02d}"
    task.prompt = TASKS[2]["prompt"]
    assert task_metadata(task) == TASKS[index - 1]


@pytest.mark.parametrize("meta", [t for t in TASKS if t["task_code"] in
                         {"A23", *(f"A{i:02d}" for i in range(25, 33))}], ids=lambda t: t["task_code"])
def test_connection_error_never_earns_credit(meta):
    task = EvalTask(task_type=meta["task_type"], expected_tools=meta["expected_tools"])
    assert evaluate(task, [], "連線失敗", "error", meta) == (False, False)
