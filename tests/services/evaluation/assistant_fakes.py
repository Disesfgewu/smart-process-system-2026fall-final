"""In-memory doubles for the assistant benchmark: AI4I-style rows, audit log, tickets."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone
from typing import Any

TZ = timezone(timedelta(hours=8))
BASE = datetime(2026, 10, 1, tzinfo=TZ)


def ai4i_rows(n: int = 600, failures: dict[int, str] | None = None) -> list[dict[str, Any]]:
    """Rows laid out like the sensor tool's contract: UDI i -> M((i-1)%10+1), hourly ts."""
    failures = failures or {}
    rows = []
    for udi in range(1, n + 1):
        kind = failures.get(udi)
        rows.append(
            {
                "udi": udi,
                "machine_id": f"M{((udi - 1) % 10) + 1:02d}",
                "ts": BASE + timedelta(hours=(udi - 1) // 10),
                "air_temp_k": 298.0 + (udi % 7) * 0.1,
                "process_temp_k": 308.0 + (udi % 5) * 0.2,
                "rotational_speed_rpm": 1400.0 + (udi % 11) * 10,
                "torque_nm": 30.0 + (udi % 13),
                "tool_wear_min": float((udi * 3) % 250),
                "machine_failure": kind is not None,
                **{t: kind == t.upper() for t in ("twf", "hdf", "pwf", "osf", "rnf")},
            }
        )
    return rows


class FakeEvalSource:
    """Implements GoldSource + SampleSource + the runner's audit/ticket reads."""

    def __init__(self, rows: list[dict[str, Any]] | None = None) -> None:
        self.rows = rows if rows is not None else ai4i_rows()
        self.audit: list[dict[str, Any]] = []
        self.tickets: list[dict[str, Any]] | None = []
        self.samples: dict[tuple[str, str], list[str]] = {
            ("assembly", "pending"): ["storage://images/a0.png", "storage://images/a1.png"],
            ("assembly", "good"): ["storage://images/g0.png", "storage://images/g1.png"],
        }
        self.exemplar: str | None = "11111111-1111-1111-1111-111111111111"

    # GoldSource
    def known_machines(self) -> set[str]:
        return {r["machine_id"] for r in self.rows}

    def _window(self, start: datetime, end: datetime, inclusive_end: bool):
        return [
            r for r in self.rows
            if r["ts"] >= start and (r["ts"] <= end if inclusive_end else r["ts"] < end)
        ]

    def failure_counts(self, start, end, failure_type, *, inclusive_end=False):
        flag = "machine_failure" if failure_type is None else failure_type.lower()
        counts = {m: 0 for m in self.known_machines()}
        for r in self._window(start, end, inclusive_end):
            counts[r["machine_id"]] += int(bool(r[flag]))
        return counts

    def metric_stat(self, machine_id, start, end, metric, stat, *, inclusive_end=False):
        values = [
            r[metric] for r in self._window(start, end, inclusive_end)
            if r["machine_id"] == machine_id
        ]
        if not values:
            return None
        return {"mean": sum(values) / len(values), "min": min(values), "max": max(values)}[stat]

    # SampleSource
    def sample_image_uri(self, process_type: str, status: str, index: int) -> str | None:
        uris = self.samples.get((process_type, status), [])
        return uris[index] if 0 <= index < len(uris) else None

    def latest_exemplar_id(self) -> str | None:
        return self.exemplar

    # runner reads
    def audit_rows_between(self, start: datetime, end: datetime) -> list[dict[str, Any]]:
        return [r for r in self.audit if start <= r["created_at"] <= end]

    def tickets_between(self, start: datetime, end: datetime):
        if self.tickets is None:
            return None
        return [t for t in self.tickets if start <= t["created_at"] <= end]

    # helpers for fake clients
    def record_call(self, tool: str, arguments: dict[str, Any], *, result: Any = None,
                    error: str | None = None, backend: str = "claude-code",
                    approved: bool | None = None) -> None:
        trace: dict[str, Any] = {"tool": tool, "arguments": arguments}
        if error is not None:
            trace["error"] = error
        else:
            trace["result"] = result
        self.audit.append({
            "audit_id": str(len(self.audit)), "router_backend": backend,
            "risk_level": "L2" if tool == "open_maintenance_ticket" else "L0",
            "approved": approved, "tool_trace": trace, "created_at": datetime.now(UTC),
        })


def total(source: FakeEvalSource, start: datetime, end: datetime, failure_type: str | None,
          machine: str | None = None) -> int:
    counts = source.failure_counts(start, end, failure_type, inclusive_end=False)
    return counts.get(machine, 0) if machine else sum(counts.values())
