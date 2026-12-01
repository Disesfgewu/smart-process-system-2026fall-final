"""L0-L3 risk classification policy for MCP tools.

Policy:
- L0 / L1: auto-execute without asking.
- L2: requires explicit human approval.
- L3: always reject without asking.
"""

from __future__ import annotations

from src.schemas.common import RiskLevel

TOOL_RISK: dict[str, RiskLevel] = {
    "oneshot_visual_locate": RiskLevel.L0,
    "query_sensor_and_rag": RiskLevel.L0,
    "query_machine_sensors": RiskLevel.L0,
    "list_machine_failures": RiskLevel.L0,
    "search_sop": RiskLevel.L0,
    "distill_and_publish_skill": RiskLevel.L2,
    "open_maintenance_ticket": RiskLevel.L2,
}

_RISK_RANK: dict[RiskLevel, int] = {
    RiskLevel.L0: 0,
    RiskLevel.L1: 1,
    RiskLevel.L2: 2,
    RiskLevel.L3: 3,
}


def risk_of(tool: str) -> RiskLevel:
    """Return the configured RiskLevel for a tool, defaulting to L3 if unregistered."""
    return TOOL_RISK.get(tool, RiskLevel.L3)


def requires_approval(level: RiskLevel) -> bool:
    """Return True for L2 and above (L2 requires approval; L3 is rejected)."""
    return _RISK_RANK[level] >= _RISK_RANK[RiskLevel.L2]


def max_risk(a: RiskLevel, b: RiskLevel) -> RiskLevel:
    """Return the higher of two RiskLevels."""
    return a if _RISK_RANK[a] >= _RISK_RANK[b] else b
