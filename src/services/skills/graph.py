"""Skill dependency DAG expansion and topological sort."""

from __future__ import annotations

from collections.abc import Callable, Sequence

from src.core.errors import ValidationError
from src.schemas.skill import SkillSpec


def toposort(
    names: Sequence[str],
    lookup: Callable[[str], SkillSpec | None],
) -> list[SkillSpec]:
    """Expand transitive `requires` and return SkillSpecs in topological dependency order."""
    specs: dict[str, SkillSpec] = {}
    state: dict[str, int] = {}  # 1 = visiting, 2 = visited
    ordered: list[SkillSpec] = []

    def _visit(name: str, stack: list[str]) -> None:
        status = state.get(name, 0)
        if status == 2:
            return
        if status == 1:
            cycle_start = stack.index(name)
            cycle = " -> ".join([*stack[cycle_start:], name])
            raise ValidationError(f"Cyclic skill dependency detected: {cycle}")

        spec = specs.get(name)
        if spec is None:
            spec = lookup(name)
            if spec is None:
                raise ValidationError(f"Missing required skill: {name!r}")
            specs[name] = spec

        state[name] = 1
        stack.append(name)
        for dep in spec.requires:
            _visit(dep, stack)
        stack.pop()
        state[name] = 2
        ordered.append(spec)

    for root in names:
        _visit(root, [])
    return ordered
