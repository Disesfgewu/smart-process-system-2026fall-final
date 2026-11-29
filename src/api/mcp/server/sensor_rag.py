"""MCP tool ``query_sensor_and_rag``: sensor summary plus RAG chunk search for a session."""

from __future__ import annotations

from typing import Any

from mcp.server.fastmcp import FastMCP

from src.api.mcp.server.common import ToolDeps, _assert_auto_executable, _parse_uuid
from src.core.errors import ValidationError
from src.db.models import SensorRagResult
from src.services.sensors import summarize


def register(server: FastMCP, deps: ToolDeps) -> None:
    """Register ``query_sensor_and_rag`` on the server."""
    repo, embedder = deps.repo, deps.embedder

    @server.tool()
    @deps.audited
    async def query_sensor_and_rag(
        session_id: str,
        query_text: str,
        top_k: int = 3,
    ) -> dict[str, Any]:
        """Summarize session sensor telemetry against reference bounds and search RAG chunks."""
        _assert_auto_executable("query_sensor_and_rag")
        if top_k < 0:
            raise ValidationError("top_k must be non-negative")

        sid = _parse_uuid(session_id, "session_id")
        session = repo.get_session(sid)
        readings = repo.list_readings(session.session_id)
        ranges = repo.reference_ranges(session.process_type)
        summary = summarize(session.session_id, readings, ranges)

        if top_k == 0:
            hits = []
        else:
            query_emb = embedder.embed_text(query_text, role="query")
            hits = repo.search_chunks(query_emb, top_k=top_k, query_text=query_text)

        return SensorRagResult(sensor=summary, hits=hits).model_dump(mode="json")
