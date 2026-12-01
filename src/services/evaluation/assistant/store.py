"""Run storage: ``storage/assistant_eval/<run_id>/`` holds meta.json and runs.jsonl.

One JSON line per finished task x policy x repeat; a rerun with the same run id skips the
keys already present, so an interrupted benchmark resumes where it stopped.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from src.core.errors import NotFoundError, ValidationError

RUNS_FILE = "runs.jsonl"
META_FILE = "meta.json"
# Fields that must match when resuming a run id.
_IDENTITY = ("client", "model", "error_style", "task_bank_sha256")


def run_key(task_id: str, policy: str, repeat: int) -> str:
    return f"{task_id}|{policy}|{repeat}"


class RunStore:
    def __init__(self, root: Path, run_id: str) -> None:
        if not run_id or "/" in run_id or run_id.startswith("."):
            raise ValidationError(f"Invalid run id {run_id!r}")
        self.run_id = run_id
        self.dir = root / run_id

    @property
    def runs_path(self) -> Path:
        return self.dir / RUNS_FILE

    def open(self, meta: dict[str, Any]) -> None:
        """Create the run, or check a resumed run has the same identity."""
        self.dir.mkdir(parents=True, exist_ok=True)
        path = self.dir / META_FILE
        if path.exists():
            existing = json.loads(path.read_text(encoding="utf-8"))
            diff = [k for k in _IDENTITY if existing.get(k) != meta.get(k)]
            if diff:
                raise ValidationError(
                    f"Run {self.run_id} exists with different {', '.join(diff)}; "
                    "use a new --run-id"
                )
            return
        path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")

    def meta(self) -> dict[str, Any]:
        path = self.dir / META_FILE
        if not path.exists():
            raise NotFoundError(f"No assistant-eval run {self.run_id!r} at {self.dir}")
        return json.loads(path.read_text(encoding="utf-8"))

    def records(self) -> list[dict[str, Any]]:
        if not self.runs_path.exists():
            return []
        out = []
        for line in self.runs_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                out.append(json.loads(line))
            except ValueError:
                continue  # a line cut by an interruption: that key simply runs again
        return out

    def completed_keys(self) -> set[str]:
        return {r["key"] for r in self.records() if "key" in r}

    def append(self, record: dict[str, Any]) -> None:
        with self.runs_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")


__all__ = ["META_FILE", "RUNS_FILE", "RunStore", "run_key"]
