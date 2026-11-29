"""Run-event payload bodies the harness emits (SKILLS_SELECTED, NODE_FINISHED)."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from src.db.models import Skill
from src.schemas.common import Verdict, VisualHitSource
from src.schemas.inspection import LocateResult
from src.schemas.skill import SkillSpec


def _visual_hit_source(detection: LocateResult | None) -> VisualHitSource | None:
    """Which evidence triggered the node's visual hit: 'locate', 'vlm' or None."""
    if detection is None:
        return None
    if detection.matched:
        return "locate"
    if detection.visual_check_hit:
        return "vlm"
    return None


def skills_selected_payload(ordered_skills: Sequence[Skill]) -> dict[str, Any]:
    """SKILLS_SELECTED event body: DAG nodes and their `requires` edges."""
    return {
        "nodes": [
            {
                "name": skill.spec.name,
                "version": skill.spec.version,
                "risk_level": skill.spec.risk_level.value,
                "has_exemplar": skill.spec.exemplar_id is not None,
            }
            for skill in ordered_skills
        ],
        "edges": [
            [skill.spec.name, dep] for skill in ordered_skills for dep in skill.spec.requires
        ],
    }


def node_finished_payload(
    spec: SkillSpec,
    verdict: Verdict | None,
    detection: LocateResult | None,
    *,
    visual_hit: bool,
    has_exemplar: bool,
    n_conditions: int,
    conditions_hold: bool,
) -> dict[str, Any]:
    """NODE_FINISHED event body for one executed skill node."""
    visual_check = detection.visual_check if detection is not None else None
    return {
        "skill": spec.name,
        "verdict": verdict.value if verdict is not None else None,
        "has_exemplar": has_exemplar,
        "visual_hit": visual_hit,
        "visual_hit_by": _visual_hit_source(detection),
        "locate": (
            detection.model_dump(mode="json", exclude={"visual_check"})
            if detection is not None
            else None
        ),
        "visual_check": visual_check.model_dump(mode="json") if visual_check is not None else None,
        "n_conditions": n_conditions,
        "conditions_hold": conditions_hold,
    }
