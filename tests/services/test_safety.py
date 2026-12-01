"""Unit tests for L0-L3 tool risk policy."""

from __future__ import annotations

from src.schemas.common import RiskLevel
from src.services.safety import TOOL_RISK, max_risk, requires_approval, risk_of


def test_tool_risk_and_default_l3() -> None:
    assert TOOL_RISK == {
        "oneshot_visual_locate": RiskLevel.L0,
        "query_sensor_and_rag": RiskLevel.L0,
        "distill_and_publish_skill": RiskLevel.L2,
        "open_maintenance_ticket": RiskLevel.L2,
        "query_machine_sensors": RiskLevel.L0,
        "list_machine_failures": RiskLevel.L0,
        "search_sop": RiskLevel.L0,
    }
    assert risk_of("oneshot_visual_locate") == RiskLevel.L0
    assert risk_of("query_sensor_and_rag") == RiskLevel.L0
    assert risk_of("distill_and_publish_skill") == RiskLevel.L2
    assert risk_of("open_maintenance_ticket") == RiskLevel.L2
    assert risk_of("search_sop") == RiskLevel.L0
    assert risk_of("unknown_dangerous_tool") == RiskLevel.L3
    assert risk_of("") == RiskLevel.L3


def test_requires_approval_thresholds() -> None:
    assert requires_approval(RiskLevel.L0) is False
    assert requires_approval(RiskLevel.L1) is False
    assert requires_approval(RiskLevel.L2) is True
    assert requires_approval(RiskLevel.L3) is True


def test_max_risk_ordering() -> None:
    ordered = [RiskLevel.L0, RiskLevel.L1, RiskLevel.L2, RiskLevel.L3]
    for i, left in enumerate(ordered):
        for j, right in enumerate(ordered):
            expected = ordered[max(i, j)]
            assert max_risk(left, right) == expected
