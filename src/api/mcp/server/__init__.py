"""FastMCP streamable-HTTP server exposing EvoSkill tools and skill:// resources.

Modules: ``app`` (``build_server``: server assembly and dependency injection), ``common``
(``ToolDeps`` and helpers shared by the tools: UUID parsing, risk gate, L2 elicitation), one
module per MCP tool (``locate`` = ``oneshot_visual_locate``, ``sensor_rag`` =
``query_sensor_and_rag``, ``publish`` = ``distill_and_publish_skill``, ``ticket`` =
``open_maintenance_ticket``) and ``resources`` (the ``skill://`` resource template). Audit
decorators live in ``src.api.mcp.audit``.
"""

from src.api.mcp.server.app import build_server
from src.api.mcp.server.locate import MAX_VISUAL_REFERENCES
from src.api.mcp.server.resources import SKILL_RESOURCE_TEMPLATE

__all__ = ["MAX_VISUAL_REFERENCES", "SKILL_RESOURCE_TEMPLATE", "build_server"]
