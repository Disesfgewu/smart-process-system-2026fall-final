"""Candidate checklists: vetting an untrusted proposal, the reward key, and dev mistakes.

Reward = balanced accuracy; ties go to the lower good false-alarm rate. A false-alarm cap keeps
a candidate whose dev good false-alarm rate exceeds it from becoming the best: the best is only
ever an eligible candidate, and there is none when every scored one exceeds the cap.
"""

from __future__ import annotations

import unicodedata
from collections.abc import Iterable
from typing import Any

from src.schemas.batch import BatchItemResult, BatchMetrics
from src.schemas.common import BatchItemStatus, SampleLabel
from src.schemas.training import (
    MAX_PROPOSAL_MISTAKES,
    TRAINING_CHECKLIST_MAX_CHARS,
    CandidateResult,
    ChecklistMistake,
)
from src.services.skills import audit

REJECT_EMPTY = "空白"
REJECT_DUPLICATE = "與先前的清單重複"
REJECT_BUDGET = "VLM 呼叫預算不足，未評分"
REJECT_CALIBRATION = "校正失敗，未評分"
NO_ELIGIBLE_BEST = "無符合上限的候選"


def reward_key(metrics: BatchMetrics | None) -> tuple[float, float]:
    """Higher is better: balanced accuracy, then a lower good false-alarm rate."""
    if metrics is None or metrics.balanced_accuracy is None:
        return (-1.0, -1.0)
    false_alarm = metrics.good_false_alarm_rate
    return (metrics.balanced_accuracy, -(false_alarm if false_alarm is not None else 1.0))


def false_alarm_excess(metrics: BatchMetrics | None, cap: float | None) -> str | None:
    """Why a scored candidate may not become the best (its dev false alarms exceed the cap)."""
    if cap is None or metrics is None or metrics.good_false_alarm_rate is None:
        return None
    rate = metrics.good_false_alarm_rate
    if rate <= cap:
        return None
    return f"dev 良品誤報率 {rate:.3f} 超過上限 {cap:.3f}，不能成為最佳"


def beats(candidate: CandidateResult, best: CandidateResult | None) -> bool:
    """An eligible scored candidate becomes the best when there is none yet or its reward key
    is higher; a candidate over the cap (``excluded_reason``) never does."""
    if candidate.excluded_reason is not None or candidate.metrics is None:
        return False
    return best is None or reward_key(candidate.metrics) > reward_key(best.metrics)


def no_best_reason(cap: float | None) -> str:
    """Why a finished training has no best: every scored candidate exceeded the cap."""
    if cap is None:
        return NO_ELIGIBLE_BEST
    return f"{NO_ELIGIBLE_BEST}（dev 良品誤報率上限 {cap:.3f}）"


def round_payload(
    round_no: int,
    proposals: int,
    improved: bool,
    best: CandidateResult | None,
    parent: CandidateResult | None,
    vlm_calls: int,
) -> dict[str, Any]:
    """The ROUND event: the best within the cap (None while there is none) and the parent."""
    assert parent is not None
    return {
        "round": round_no,
        "proposals": proposals,
        "improved": improved,
        "best_candidate_id": best.candidate_id if best is not None else None,
        "best_reward": best.reward if best is not None else None,
        "parent_candidate_id": parent.candidate_id,
        "vlm_calls": vlm_calls,
    }


def _clean_text(text: str) -> str:
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    kept = "".join(
        ch for ch in normalized if ch == "\n" or unicodedata.category(ch) not in ("Cc", "Cf")
    )
    return kept.strip()


def vet_checklist(text: str, seen: Iterable[str]) -> tuple[str, str | None]:
    """Normalize an untrusted proposal; return (text, rejection reason or None)."""
    cleaned = _clean_text(text)
    if not cleaned:
        return cleaned, REJECT_EMPTY
    if len(cleaned) > TRAINING_CHECKLIST_MAX_CHARS:
        return cleaned, f"超過長度上限（{len(cleaned)}＞{TRAINING_CHECKLIST_MAX_CHARS} 字元）"
    if cleaned in set(seen):
        return cleaned, REJECT_DUPLICATE
    findings = audit(cleaned)
    if findings:
        rules = ", ".join(sorted({f.rule for f in findings}))
        return cleaned, f"未通過技能稽核（L3）：{rules}"
    return cleaned, None


def is_wrong(item: BatchItemResult) -> bool:
    if item.status is BatchItemStatus.UNPARSED:
        return True
    return item.status is BatchItemStatus.SCORED and item.predicted_defect != (
        item.label is SampleLabel.DEFECT
    )


def collect_mistakes(items: Iterable[BatchItemResult]) -> list[ChecklistMistake]:
    """Wrong dev items, misses and false alarms interleaved, capped for the prompt."""
    wrong = sorted((i for i in items if is_wrong(i)), key=lambda i: i.sample_id)
    misses = [i for i in wrong if i.label is SampleLabel.DEFECT]
    alarms = [i for i in wrong if i.label is not SampleLabel.DEFECT]
    ordered: list[BatchItemResult] = []
    for pair in zip(misses, alarms, strict=False):
        ordered.extend(pair)
    rest = misses[len(alarms) :] if len(misses) > len(alarms) else alarms[len(misses) :]
    ordered.extend(rest)
    return [
        ChecklistMistake(
            label=item.label,
            anomaly_kind=item.anomaly_kind,
            predicted_defect=(
                item.predicted_defect if item.status is BatchItemStatus.SCORED else None
            ),
            vlm_defect=item.vlm.defect if item.vlm else None,
            vlm_confidence=item.vlm.confidence if item.vlm else None,
            vlm_reason=item.vlm.reason if item.vlm else None,
        )
        for item in ordered[:MAX_PROPOSAL_MISTAKES]
    ]


__all__ = [
    "REJECT_BUDGET",
    "REJECT_CALIBRATION",
    "REJECT_DUPLICATE",
    "REJECT_EMPTY",
    "NO_ELIGIBLE_BEST",
    "beats",
    "collect_mistakes",
    "false_alarm_excess",
    "is_wrong",
    "no_best_reason",
    "reward_key",
    "vet_checklist",
]
