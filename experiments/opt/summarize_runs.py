"""Summarize agent eval runs straight from the database (rule-based scores already stored per task).

Usage: python summarize_runs.py <run_id> [<run_id> ...] > out.json
Prints per-run tool/complete counts, mean latency, per-type counts, unfinished task codes,
error-status count and Wilson 95% intervals.
"""
from __future__ import annotations

import json
import math
import subprocess
import sys

TYPES = ["single", "multi", "write", "refuse", "recover"]


def q(sql: str) -> list[list[str]]:
    out = subprocess.run(["docker", "exec", "part-inspector-db", "psql", "-U", "part_inspector", "-d", "part_inspector",
                          "-At", "-F", "\t", "-c", sql], capture_output=True, text=True, check=True).stdout
    return [line.split("\t") for line in out.splitlines() if line]


def wilson(k: int, n: int, z: float = 1.96) -> list[float]:
    if n == 0:
        return [0.0, 0.0]
    p = k / n
    c = (p + z * z / (2 * n)) / (1 + z * z / n)
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return [round(c - h, 4), round(c + h, 4)]


def summarize(run_id: int) -> dict:
    meta = q(f"select r.model_id, m.name, r.with_skills, r.started_at, r.finished_at from eval_run r "
             f"join model m on m.model_id = r.model_id where r.run_id = {run_id}")
    rows = q(f"select r.task_id, t.task_type, r.tool_correct, r.completed, r.latency_ms, r.trace->>'status' "
             f"from eval_result r join eval_task t using(task_id) where r.run_id = {run_id} order by r.task_id")
    n = len(rows)
    tool = sum(r[2] == "t" for r in rows)
    done = sum(r[3] == "t" for r in rows)
    by = {t: [sum(1 for r in rows if r[1] == t and r[2] == "t"), sum(1 for r in rows if r[1] == t and r[3] == "t"),
              sum(1 for r in rows if r[1] == t)] for t in TYPES}
    m = meta[0] if meta else ["", "", "", "", ""]
    return {
        "run_id": run_id, "model_id": int(m[0]) if m[0] else None, "model": m[1], "with_skills": m[2] == "t",
        "started_at": m[3], "finished_at": m[4], "tasks": n,
        "tool_correct": tool, "completed": done,
        "tool_accuracy": round(tool / n, 4) if n else 0, "completion_rate": round(done / n, 4) if n else 0,
        "tool_wilson95": wilson(tool, n), "completion_wilson95": wilson(done, n),
        "mean_latency_s": round(sum(int(r[4]) for r in rows) / n / 1000, 2) if n else 0,
        "by_type_tool_done_total": by,
        "unfinished": [f"A{int(r[0]):02d}" + ("" if r[2] == "t" else "*") for r in rows if r[3] != "t"],
        "error_status_tasks": sum(1 for r in rows if r[5] == "error"),
    }


if __name__ == "__main__":
    print(json.dumps([summarize(int(a)) for a in sys.argv[1:]], ensure_ascii=False, indent=1))
