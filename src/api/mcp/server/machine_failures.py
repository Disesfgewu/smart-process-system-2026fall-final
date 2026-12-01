"""MCP tool ``list_machine_failures``: per-machine AI4I failure counts in a time window."""

from __future__ import annotations

from typing import Any

from mcp.server.fastmcp import FastMCP

from src.api.mcp.server.common import ToolDeps, _assert_auto_executable
from src.services.machines import machine_failure_report


def register(server: FastMCP, deps: ToolDeps) -> None:
    """Register ``list_machine_failures`` on the server."""
    repo = deps.repo

    @server.tool()
    @deps.audited
    async def list_machine_failures(
        start: str,
        end: str,
        failure_type: str | None = None,
    ) -> dict[str, Any]:
        """Rank machines by failure count in a time window (machines without failures omitted).

        Use it to answer "which machine had <failure type> failures on <day>" in one call.
        Args:
            start: window start, ISO date "YYYY-MM-DD" or datetime "YYYY-MM-DDTHH:MM[:SS]"
                (no offset means Asia/Taipei, +08:00). Inclusive.
            end: window end in the same formats. A bare date includes that whole day; a
                datetime is exclusive. Must be after start.
            failure_type: one of "TWF" (tool wear), "HDF" (heat dissipation), "PWF" (power),
                "OSF" (overstrain), "RNF" (random), or null for any failure.
        Returns machines sorted by failures descending, each with machine_id, failures,
        reading_count and by_type counts, plus total_failures.
        """
        _assert_auto_executable("list_machine_failures")
        report = machine_failure_report(repo, start, end, failure_type)
        return report.model_dump(mode="json")
