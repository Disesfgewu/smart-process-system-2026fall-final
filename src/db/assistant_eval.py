"""Read-only SQL for the assistant benchmark: audit rows, tickets, AI4I gold values, samples.

The benchmark never writes here; every gold answer is computed from ``machine_readings`` at
run time, and tool calls / tickets are read back from the server's own tables by time window.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from psycopg import sql

from src.core.errors import ValidationError
from src.db.repos import BaseRepository

FAILURE_TYPES: tuple[str, ...] = ("TWF", "HDF", "PWF", "OSF", "RNF")
METRIC_COLUMNS: tuple[str, ...] = (
    "air_temp_k",
    "process_temp_k",
    "rotational_speed_rpm",
    "torque_nm",
    "tool_wear_min",
)
_STATS = {"mean": "avg", "min": "min", "max": "max"}

_SQL_AUDIT_BETWEEN = """
SELECT audit_id, router_backend, risk_level, approved, tool_trace_jsonb, created_at
FROM action_audit_logs
WHERE created_at >= %s AND created_at <= %s
ORDER BY created_at ASC, audit_id ASC
"""
_SQL_TABLE_EXISTS = "SELECT to_regclass(%s) IS NOT NULL AS present"
_SQL_MACHINES = "SELECT DISTINCT machine_id FROM machine_readings ORDER BY machine_id"
_SQL_SAMPLE_SESSIONS = """
SELECT image_uri, asset_code FROM inspection_sessions
WHERE process_type = %s AND status = %s
ORDER BY asset_code ASC
"""
_SQL_LATEST_EXEMPLAR = """
SELECT exemplar_id::text AS exemplar_id FROM fewshot_exemplars
ORDER BY created_at DESC, exemplar_id ASC LIMIT 1
"""


def _end_clause(inclusive_end: bool) -> sql.Composable:
    return sql.SQL("ts <= %s" if inclusive_end else "ts < %s")


class AssistantEvalRepository(BaseRepository):
    """Queries the benchmark needs; ``machine_readings`` and ``maintenance_tickets`` are owned
    by the sensor/ticket tools (another module), so their presence is checked, not assumed."""

    def table_exists(self, name: str) -> bool:
        with self._cursor() as cur:
            cur.execute(_SQL_TABLE_EXISTS, (name,))
            row = cur.fetchone()
        return bool(row and row["present"])

    def audit_rows_between(self, start: datetime, end: datetime) -> list[dict[str, Any]]:
        with self._cursor() as cur:
            cur.execute(_SQL_AUDIT_BETWEEN, (start, end))
            rows = cur.fetchall()
        return [
            {
                "audit_id": str(r["audit_id"]),
                "router_backend": r["router_backend"],
                "risk_level": r["risk_level"],
                "approved": r["approved"],
                "tool_trace": dict(r["tool_trace_jsonb"]),
                "created_at": r["created_at"],
            }
            for r in rows
        ]

    def tickets_between(self, start: datetime, end: datetime) -> list[dict[str, Any]] | None:
        """Ticket rows created in the window; None when the table does not exist."""
        if not self.table_exists("maintenance_tickets"):
            return None
        query = sql.SQL(
            "SELECT * FROM maintenance_tickets WHERE created_at >= %s AND created_at <= %s "
            "ORDER BY created_at ASC"
        )
        with self._cursor() as cur:
            cur.execute(query, (start, end))
            rows = cur.fetchall()
        plain = (int, float, bool, type(None))
        return [{k: v if isinstance(v, plain) else str(v) for k, v in r.items()} for r in rows]

    def known_machines(self) -> set[str]:
        with self._cursor() as cur:
            cur.execute(_SQL_MACHINES)
            return {r["machine_id"] for r in cur.fetchall()}

    def failure_counts(
        self,
        start: datetime,
        end: datetime,
        failure_type: str | None,
        *,
        inclusive_end: bool = False,
    ) -> dict[str, int]:
        """Failures per machine in the window (every machine listed, zero included)."""
        if failure_type is None:
            flag = sql.Identifier("machine_failure")
        elif failure_type.upper() in FAILURE_TYPES:
            flag = sql.Identifier(failure_type.lower())
        else:
            raise ValidationError(f"Unknown failure type {failure_type!r}")
        query = sql.SQL(
            "SELECT machine_id, COALESCE(SUM({flag}::int), 0) AS n "
            "FROM machine_readings WHERE ts >= %s AND {end} GROUP BY machine_id"
        ).format(flag=flag, end=_end_clause(inclusive_end))
        counts = {m: 0 for m in self.known_machines()}
        with self._cursor() as cur:
            cur.execute(query, (start, end))
            for r in cur.fetchall():
                counts[r["machine_id"]] = int(r["n"])
        return counts

    def metric_stat(
        self,
        machine_id: str,
        start: datetime,
        end: datetime,
        metric: str,
        stat: str,
        *,
        inclusive_end: bool = False,
    ) -> float | None:
        if metric not in METRIC_COLUMNS:
            raise ValidationError(f"Unknown metric {metric!r}")
        if stat not in _STATS:
            raise ValidationError(f"Unknown stat {stat!r}")
        query = sql.SQL(
            "SELECT {fn}({col})::float AS v FROM machine_readings "
            "WHERE machine_id = %s AND ts >= %s AND {end}"
        ).format(
            fn=sql.SQL(_STATS[stat]), col=sql.Identifier(metric), end=_end_clause(inclusive_end)
        )
        with self._cursor() as cur:
            cur.execute(query, (machine_id, start, end))
            row = cur.fetchone()
        return None if row is None or row["v"] is None else float(row["v"])

    def sample_image_uri(self, process_type: str, status: str, index: int) -> str | None:
        with self._cursor() as cur:
            cur.execute(_SQL_SAMPLE_SESSIONS, (process_type, status))
            rows = cur.fetchall()
        return rows[index]["image_uri"] if 0 <= index < len(rows) else None

    def latest_exemplar_id(self) -> str | None:
        with self._cursor() as cur:
            cur.execute(_SQL_LATEST_EXEMPLAR)
            row = cur.fetchone()
        return row["exemplar_id"] if row else None


__all__ = ["FAILURE_TYPES", "METRIC_COLUMNS", "AssistantEvalRepository"]
