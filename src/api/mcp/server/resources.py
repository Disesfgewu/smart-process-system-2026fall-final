"""MCP resource ``skill://machining/{name}/SKILL.md``: the latest published SKILL.md."""

from __future__ import annotations

from mcp.server.fastmcp import FastMCP

from src.api.mcp.audit import mcp_resource_boundary
from src.api.mcp.server.common import ToolDeps
from src.services.skills.parser import parse_skill_uri, skill_uri

SKILL_RESOURCE_TEMPLATE = "skill://machining/{name}/SKILL.md"


def register(server: FastMCP, deps: ToolDeps) -> None:
    """Register the machining-skill resource template on the server."""
    repo = deps.repo

    @server.resource(
        SKILL_RESOURCE_TEMPLATE,
        name="machining-skill",
        description="Read the latest published SKILL.md document for a machining skill.",
        mime_type="text/markdown",
    )
    @mcp_resource_boundary
    def read_skill_resource(name: str) -> str:
        canonical_uri = skill_uri(name)
        skill_name = parse_skill_uri(canonical_uri)
        return repo.get_skill(skill_name).body_md
