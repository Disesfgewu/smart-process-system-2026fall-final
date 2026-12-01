"""MCP tool ``query_machine_sensors``: AI4I sensor statistics of one machine in a time window."""

from __future__ import annotations

from typing import Any

from mcp.server.fastmcp import FastMCP

from src.api.mcp.server.common import ToolDeps, _assert_auto_executable
from src.services.machines import machine_sensor_report


def register(server: FastMCP, deps: ToolDeps) -> None:
    """Register ``query_machine_sensors`` on the server."""
    repo = deps.repo

    @server.tool()
    @deps.audited
    async def query_machine_sensors(machine_id: str, start: str, end: str) -> dict[str, Any]:
        """Summarize one machine's sensor readings and failures in a time window.

        Data: AI4I 2020 predictive-maintenance readings, one per machine per hour.
        Args:
            machine_id: machine id "M01".."M10".
            start: window start, ISO date "YYYY-MM-DD" or datetime "YYYY-MM-DDTHH:MM[:SS]"
                (no offset means Asia/Taipei, +08:00). Inclusive.
            end: window end in the same formats. A bare date includes that whole day; a
                datetime is exclusive. Must be after start.
        Returns reading_count; mean/min/max of air_temp_k, process_temp_k,
        rotational_speed_rpm, torque_nm, tool_wear_min; machine_failure_count; failure_counts
        by type (TWF tool wear, HDF heat dissipation, PWF power, OSF overstrain, RNF random);
        and up to 20 failure_events (udi, ts, types), oldest first.
        """
        _assert_auto_executable("query_machine_sensors")
        return machine_sensor_report(repo, machine_id, start, end).model_dump(mode="json")
