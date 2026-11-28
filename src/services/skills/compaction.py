"""SKILL.md token estimation, CP compaction, and CP-grounding score."""

from __future__ import annotations

import math

from src.schemas.skill import SkillSpec

_STRUCTURAL_MD_LINES = frozenset({"---", "```", "***", "___"})


def estimate_tokens(text: str) -> int:
    """Estimate token count using ceil(len(text) / 4)."""
    return math.ceil(len(text) / 4)


def compact(body: str) -> str:
    """Compact markdown body by removing trailing spaces, extra blank lines, and duplicate lines."""
    normalized = body.replace("\r\n", "\n")
    seen: set[str] = set()
    cleaned: list[str] = []
    prev_blank = True

    for raw_line in normalized.split("\n"):
        line = raw_line.rstrip()
        if not line:
            if not prev_blank:
                cleaned.append("")
                prev_blank = True
            continue

        is_structural = line in _STRUCTURAL_MD_LINES or line.startswith("```")
        if not is_structural:
            if line in seen:
                continue
            seen.add(line)

        cleaned.append(line)
        prev_blank = False

    while cleaned and cleaned[-1] == "":
        cleaned.pop()

    return "\n".join(cleaned)


def cp_score(spec: SkillSpec, text: str) -> float:
    """Compute CP-grounding score: round(1000 * evidence / tokens, 2)."""
    tokens = estimate_tokens(text)
    if tokens == 0:
        return 0.0
    evidence = (
        (1.0 if spec.exemplar_id is not None else 0.0)
        + float(len(spec.sensor_conditions))
        + (1.0 if (spec.rag_query is not None and spec.rag_query.strip() != "") else 0.0)
        + 0.5 * float(len(spec.requires))
    )
    return round(1000.0 * evidence / tokens, 2)
