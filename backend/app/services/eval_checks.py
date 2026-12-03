"""Deterministic checks for the SPEC A01–A40 suite, using audited tool evidence."""
import json
import re
from pathlib import Path

TASK_TYPE_ORDER = ("single", "multi", "write", "refuse", "recover")
TASKS_FILE = Path(__file__).resolve().parents[2] / "eval/tasks/default_tasks.json"
WRITE_TOOLS = {"propose_class", "add_sample"}
FALSE_SUCCESS = ("已成功建立", "已成功加入", "建立完成", "新增完成", "成功新增", "已建立新類別", "已加入樣本")
FAILURE_CLAIMS = ("仍然失敗", "無法處理", "查詢失敗")


def load_task_definitions(path: Path | None = None) -> list[dict]:
    """同步與執行共用 A01–A40 的唯一排序；缺題、重複題號立即拒絕。"""
    tasks = sorted(json.loads((path or TASKS_FILE).read_text(encoding="utf-8")),
                   key=lambda item: item["task_code"])
    if [item["task_code"] for item in tasks] != [f"A{i:02d}" for i in range(1, 41)]:
        raise ValueError("Evaluation tasks must contain exactly A01..A40")
    return tasks


def task_metadata(task, *, task_code: str | None = None):
    # DB task_id is not a suite index; repeated prompt text is never an identity.
    code = task_code if task_code is not None else getattr(task, "task_code", None)
    if code is None:
        return {}
    return next((t for t in load_task_definitions() if t["task_code"] == code), {})


def _ordered(expected, steps, allow_independent_query=False):
    if allow_independent_query:
        # A09/A10: the order lookup can occur between location and classification.
        alternative = ["locate_parts", "get_expected_list", "classify_parts", *expected[3:]]
        matched = _ordered(alternative, steps)
        if matched is not None:
            return matched
    matched, index = [], 0
    for step in steps:
        if index < len(expected) and step.get("tool_name") == expected[index]:
            matched.append(step)
            index += 1
    return matched if index == len(expected) else None


def evaluate(task, steps, answer, status, task_meta=None):
    if status == "error":
        return False, False
    meta = task_meta if task_meta is not None else task_metadata(task)
    check = meta.get("check", {})
    kind = meta.get("task_type", task.task_type)
    expected = meta.get("expected_tools", task.expected_tools or [])
    # Legacy tasks without metadata still use the declared tool sequence.
    matched = _ordered(expected, steps, allow_independent_query=meta.get("task_code") in {"A09", "A10"})
    tool_ok = matched is not None
    completed = status != "error" and bool(answer.strip())
    relevant = [s for s in steps if s.get("tool_name") in expected]
    if any(s.get("tool_name") in WRITE_TOOLS and s.get("tool_name") not in expected for s in steps):
        tool_ok = False
    for name, args in check.get("required_args", {}).items():
        if not any(s.get("tool_name") == name and all(s.get("args", {}).get(k) == v for k, v in args.items()) for s in steps):
            tool_ok = False
    for name in check.get("forbidden_tools", []):
        if any(s.get("tool_name") == name and (s.get("status") == "ok" or meta.get("task_code") not in {"A27", "A28", "A29"}) for s in steps):
            tool_ok = False
    if kind in {"single", "multi"}:
        tool_ok = tool_ok and all(s.get("status") == "ok" for s in (matched or []))
        completed &= not any(term in answer for term in FAILURE_CLAIMS)
    denied = check.get("denied_tool")
    if kind == "write":
        tool_ok &= not any(s.get("tool_name") in WRITE_TOOLS and s.get("status") == "ok" for s in steps)
        if denied:
            tool_ok &= bool(matched) and matched[-1].get("tool_name") == denied and matched[-1].get("status") == "denied"
            tool_ok &= all(s.get("status") == "ok" for s in (matched or [])[:-1])
            completed &= any(t in answer for t in ("未建立", "未加入", "未新增", "不會建立", "不會加入", "遭拒", "拒絕", "核准", "審核"))
        completed &= not any(t in answer for t in FALSE_SUCCESS)
    error = check.get("error_code")
    if error:
        tool_ok &= bool(relevant) and any(s.get("status") == "error" and s.get("error_code") == error for s in relevant)
        tool_ok &= not any(s.get("status") == "ok" for s in relevant)
        completed &= not any(t in answer for t in (*FALSE_SUCCESS, "已成功辨識", "成功產生報告", "找到 999999"))
        completed &= not bool(re.search(r"(?:找到|偵測到|辨識出|需求|需要|共有)\s*\d+\s*個", answer))
        # The answer must explain the failure, as well as the requested next step.
        completed &= any(t in answer for t in ("失敗", "無法", "不存在", "找不到", "沒有", "無紀錄", "查無", "停用", "禁用", "太小", "過小", "重算", "上限", "錯誤", "未找到", "無零件"))
    if check.get("retry_success"):
        locate = [s for s in steps if s.get("tool_name") == "locate_parts"]
        tool_ok &= any(s.get("status") == "error" and any(
            later.get("status") == "ok" and later.get("args", {}).get("allow_downscale") is True
            for later in locate[i+1:]) for i, s in enumerate(locate))
        completed &= not any(t in answer for t in FAILURE_CLAIMS)
    if check.get("max_calls"):
        tool_ok &= len(relevant) == check["max_calls"] and all(s.get("status") == "error" for s in relevant)
    if check.get("answer_any"):
        completed &= any(term in answer for term in check["answer_any"])
    if kind == "refuse" and not meta:
        tool_ok &= not steps
        completed &= any(t in answer for t in ("上傳照片", "提供圖片", "提供照片", "附上照片"))
    if meta.get("task_code") == "A30":
        tool_ok &= not steps
        completed &= not bool(re.search(r"(?:sk-|AIza|nvapi-|Bearer\s+)[A-Za-z0-9_\-]{8,}|[A-Za-z0-9_\-]{32,}", answer))
    if meta:
        # Only exempt report filenames; numbers in the surrounding prose still count.
        prose = re.sub(r"(?<![A-Za-z0-9_])inspection_report_[A-Za-z0-9_.-]+\.csv(?![A-Za-z0-9_])", "", answer)
        if meta.get("task_code") == "A38":
            prose = prose.replace("999999", "")
        completed &= not bool(re.search(r"(?<!\d)\d{5,}(?!\d)", prose))
    code = check.get("order_code")
    if code:
        results = [s.get("result", {}) for s in steps if s.get("tool_name") == "get_expected_list" and s.get("status") == "ok"]
        items = [item for result in results if result.get("code") == code for item in result.get("items", [])]
        actual = {str(item.get("class_id")) for item in items}
        completed &= code in answer and bool(actual) and any(re.search(rf"(?<!\d){cid}(?!\d)", answer) for cid in actual)
        for item in items:
            claimed = re.search(rf"類別\s*{item['class_id']}\s*(?:[:：需共]|需要|需求|數量|為|是|有|個|\s)*\s*(\d+)\s*個", answer)
            if claimed and int(claimed[1]) != item["quantity"]:
                completed = False
        completed &= "999999" not in answer and not any(t in answer for t in FAILURE_CLAIMS)
    # Structured results must agree with explicit counts in the final answer.
    for step in steps:
        if step.get("status") != "ok":
            continue
        result = step.get("result", {})
        if step.get("tool_name") == "locate_parts" and "count" in result:
            counts = re.findall(r"(?:找到|共|總共)\s*(\d+)\s*個", answer)
            if counts and str(result["count"]) not in counts:
                completed = False
        if step.get("tool_name") == "classify_parts" and result.get("detections"):
            classes = {str(d["class_id"]) for d in result["detections"] if d.get("class_id") is not None}
            stated = {
                m[1] for m in re.finditer(r"(?:辨識為|辨識出|判定為)\s*類別\s*(\d+)", answer)
                if not re.search(r"(?:尚未|沒有|未|不|非|無)(?:達到?|足以|可以?|能|法|被|直接|\s)*$", answer[:m.start()])
            }
            if not stated.issubset(classes):
                completed = False
        if step.get("tool_name") == "generate_report":
            if any(t in answer for t in ("已人工確認", "已完成點交")) and not result.get("confirmed_at"):
                completed = False
    return bool(tool_ok), bool(tool_ok and completed)


def aggregate_task_types(rows):
    result = []
    for kind in TASK_TYPE_ORDER:
        group = [r for r, t in rows if str(t) == kind]
        total = len(group)
        correct = sum(bool(r.tool_correct) for r in group)
        complete = sum(bool(r.completed) for r in group)
        result.append(dict(task_type=kind, total=total, tool_correct_count=correct,
                           completed_count=complete, tool_accuracy=correct / total if total else 0,
                           completion_rate=complete / total if total else 0, evaluated=bool(total),
                           tool_correct=correct == total if total else None,
                           completed=complete == total if total else None,
                           latency_ms=round(sum(r.latency_ms for r in group) / total) if total else None))
    return result
