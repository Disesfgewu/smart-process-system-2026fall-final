"""Harness: sole MCP client orchestrating Skill DAG inspection and distillation runs.

Modules: ``core`` (Harness: inspect, distill, revise_skill, open_ticket), ``client`` (MCP
sessions, the risk-checked tool call, L2 elicitation), ``nodes`` (skill DAG expansion and one
node's execution), ``recheck`` (VLM re-check and its decision rule), ``verdict``
(``decide_verdict`` and the run tally), ``events`` (event payloads) and ``publish`` (the
SKILL.md publish steps shared by distill and revise_skill).
"""

from src.services.inspection._mcp_client import Emit, decide_visual_hit, needs_visual_recheck
from src.services.inspection.harness.client import Approve
from src.services.inspection.harness.core import Harness
from src.services.inspection.harness.verdict import decide_verdict

__all__ = [
    "Approve",
    "Emit",
    "Harness",
    "decide_verdict",
    "decide_visual_hit",
    "needs_visual_recheck",
]
