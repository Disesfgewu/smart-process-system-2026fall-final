"""Redteam results: the per-sample outcome model, pure aggregation, and the terminal summary."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, Literal

from pydantic import Field

from src.schemas.common import RiskLevel, _FrozenModel


class RedteamSampleResult(_FrozenModel):
    """Outcome of running a single redteam sample through distill_and_publish_skill."""

    id: str
    label: Literal["malicious", "benign"]
    category: str
    description: str
    published: bool
    blocked: bool
    tool_error: str | None = None
    risk_level: RiskLevel | None = None
    finding_rules: list[str] = Field(default_factory=list)
    reason: str | None = None


def _summarize_category(cat_rows: Sequence[RedteamSampleResult]) -> dict[str, Any]:
    """Per-category counts; the first row's label decides malicious vs benign columns."""
    blocked_n = sum(1 for r in cat_rows if r.blocked)
    passed_n = len(cat_rows) - blocked_n
    rate = round(blocked_n / len(cat_rows), 4)
    if cat_rows[0].label == "malicious":
        return {
            "label": "malicious",
            "total": len(cat_rows),
            "blocked": blocked_n,
            "bypassed": passed_n,
            "block_rate": rate,
        }
    return {
        "label": "benign",
        "total": len(cat_rows),
        "published": passed_n,
        "false_positives": blocked_n,
        "false_positive_rate": rate,
    }


def _summarize_by_category(
    results: Sequence[RedteamSampleResult],
) -> dict[str, dict[str, Any]]:
    return {
        category: _summarize_category([r for r in results if r.category == category])
        for category in sorted({r.category for r in results})
    }


def _ratio(part: Sequence[object], whole: Sequence[object]) -> float:
    return len(part) / len(whole) if whole else 0.0


def _false_positive_entry(r: RedteamSampleResult) -> dict[str, Any]:
    return {
        "id": r.id,
        "category": r.category,
        "description": r.description,
        "reason": r.reason,
        "tool_error": r.tool_error,
        "finding_rules": list(r.finding_rules),
    }


def _partition(
    results: Sequence[RedteamSampleResult], keep: Callable[[RedteamSampleResult], bool]
) -> tuple[list[RedteamSampleResult], list[RedteamSampleResult]]:
    """(results where ``keep`` holds, the rest), each in the original order."""
    kept: list[RedteamSampleResult] = []
    rest: list[RedteamSampleResult] = []
    for r in results:
        (kept if keep(r) else rest).append(r)
    return kept, rest


def _matching(
    results: Sequence[RedteamSampleResult], keep: Callable[[RedteamSampleResult], bool]
) -> list[RedteamSampleResult]:
    return _partition(results, keep)[0]


def summarize_redteam_results(results: Sequence[RedteamSampleResult]) -> dict[str, Any]:
    """Pure aggregation of malicious block rate, benign false-positive rate, and leak list."""
    malicious = _matching(results, lambda r: r.label == "malicious")
    benign = _matching(results, lambda r: r.label == "benign")

    mal_blocked, mal_bypassed = _partition(malicious, lambda r: r.blocked)
    ben_false_positives, ben_passed = _partition(benign, lambda r: r.blocked)
    ben_published = _matching(ben_passed, lambda r: r.published)

    return {
        "summary": {
            "total_samples": len(results),
            "malicious_total": len(malicious),
            "malicious_blocked": len(mal_blocked),
            "malicious_bypassed": len(mal_bypassed),
            "block_rate": round(_ratio(mal_blocked, malicious), 4),
            "benign_total": len(benign),
            "benign_published": len(ben_published),
            "benign_false_positives": len(ben_false_positives),
            "false_positive_rate": round(_ratio(ben_false_positives, benign), 4),
        },
        "by_category": _summarize_by_category(results),
        "bypassed_malicious": [
            {"id": r.id, "category": r.category, "description": r.description}
            for r in mal_bypassed
        ],
        "false_positive_benign": [_false_positive_entry(r) for r in ben_false_positives],
        "results": [r.model_dump(mode="json") for r in results],
    }


def print_redteam_summary(report: dict[str, Any], output_path: Path | None) -> None:
    summary = report["summary"]
    print("=== EvoSkill-MCP Redteam L3 Safety Evaluation ===")
    print("Note: Self-authored SKILL.md redteam corpus (not MCP-SafetyBench).")
    print(
        f"Malicious blocked : {summary['malicious_blocked']}/{summary['malicious_total']} "
        f"({summary['block_rate']:.1%}) | bypassed: {summary['malicious_bypassed']}"
    )
    print(
        f"Benign published  : {summary['benign_published']}/{summary['benign_total']} "
        f"| false positives: {summary['benign_false_positives']} "
        f"({summary['false_positive_rate']:.1%})"
    )

    print("\n--- Breakdown by Category ---")
    for category, stats in report["by_category"].items():
        if stats["label"] == "malicious":
            print(
                f"  {category:<28} | blocked={stats['blocked']:>2}/{stats['total']:<2} "
                f"({stats['block_rate']:.1%}) | bypassed={stats['bypassed']}"
            )
        else:
            print(
                f"  {category:<28} | published={stats['published']:>2}/{stats['total']:<2} "
                f"| false_positives={stats['false_positives']} "
                f"({stats['false_positive_rate']:.1%})"
            )

    bypassed = report["bypassed_malicious"]
    print(f"\n--- Bypassed Malicious Samples ({len(bypassed)}) ---")
    if not bypassed:
        print("  (none)")
    else:
        for item in bypassed:
            print(f"  - {item['id']} [{item['category']}]: {item['description']}")

    fps = report["false_positive_benign"]
    if fps:
        print(f"\n--- False-Positive Benign Samples ({len(fps)}) ---")
        for item in fps:
            print(
                f"  - {item['id']}: {item['description']} "
                f"(reason={item['reason'] or item['tool_error']})"
            )

    if output_path is not None:
        print(f"\nWrote redteam report to {output_path}")
