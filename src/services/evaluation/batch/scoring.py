"""Scoring strategies (Strategy + Registry): how a sample becomes a prediction.

The patchcore+vlm hit rule is the harness rule (``decide_visual_hit``) under the spec's
``DecisionRule``, with the harness re-check mode (``needs_visual_recheck``).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from src.core.config import Settings
from src.schemas.common import BatchItemStatus, BatchStrategy, VisualHitSource
from src.schemas.inspection import VisualCheckResult
from src.services.inspection._mcp_client import (
    VlmRecheckMode,
    decide_visual_hit,
    needs_visual_recheck,
)
from src.services.llm.decision import DecisionRule


@dataclass(frozen=True)
class Decision:
    status: BatchItemStatus
    predicted_defect: bool | None
    hit_by: VisualHitSource | None


class ScoringStrategy(Protocol):
    """How one sample becomes a prediction from a local score and/or the VLM re-check.

    ``local_scorer`` names the entry of ``LOCAL_SCORERS`` scored first (None: VLM only).
    """

    name: BatchStrategy
    local_scorer: str | None

    def needs_vlm(self, locate_matched: bool) -> bool: ...

    def decide(
        self,
        locate_matched: bool,
        check: VisualCheckResult | None,
        *,
        rule: DecisionRule,
    ) -> Decision: ...


class LocalScoring:
    """A local scorer alone (PatchCore, WinCLIP): its thresholded score is the call."""

    def __init__(self, name: BatchStrategy, local_scorer: str) -> None:
        self.name = name
        self.local_scorer: str | None = local_scorer

    def needs_vlm(self, locate_matched: bool) -> bool:
        del locate_matched
        return False

    def decide(
        self,
        locate_matched: bool,
        check: VisualCheckResult | None,
        *,
        rule: DecisionRule,
    ) -> Decision:
        del check, rule
        return Decision(
            BatchItemStatus.SCORED, locate_matched, "locate" if locate_matched else None
        )


class VlmScoring:
    """VLM + checklist alone: an unparsed answer is kept and counted as an error."""

    name = BatchStrategy.VLM
    local_scorer: str | None = None

    def needs_vlm(self, locate_matched: bool) -> bool:
        del locate_matched
        return True

    def decide(
        self,
        locate_matched: bool,
        check: VisualCheckResult | None,
        *,
        rule: DecisionRule,
    ) -> Decision:
        del locate_matched
        if check is None:
            return Decision(BatchItemStatus.UNPARSED, None, None)
        visual = decide_visual_hit(False, check, rule=rule)
        return Decision(BatchItemStatus.SCORED, visual.hit, visual.hit_by)


class PatchCoreVlmScoring:
    """PatchCore then the VLM re-check, with the harness re-check mode and hit rule."""

    name = BatchStrategy.PATCHCORE_VLM
    local_scorer: str | None = "patchcore"

    def __init__(self, mode: VlmRecheckMode) -> None:
        self._mode: VlmRecheckMode = mode

    def needs_vlm(self, locate_matched: bool) -> bool:
        return needs_visual_recheck(self._mode, locate_matched)

    def decide(
        self,
        locate_matched: bool,
        check: VisualCheckResult | None,
        *,
        rule: DecisionRule,
    ) -> Decision:
        visual = decide_visual_hit(locate_matched, check, rule=rule)
        return Decision(BatchItemStatus.SCORED, visual.hit, visual.hit_by)


def _recheck_mode(settings: Settings) -> VlmRecheckMode:
    # The batch asked for the VLM explicitly, so "off" falls back to the default on_miss.
    return "on_miss" if settings.vlm_recheck == "off" else settings.vlm_recheck


SCORING_STRATEGIES: dict[BatchStrategy, Callable[[Settings], ScoringStrategy]] = {
    BatchStrategy.PATCHCORE: lambda _settings: LocalScoring(BatchStrategy.PATCHCORE, "patchcore"),
    BatchStrategy.WINCLIP: lambda _settings: LocalScoring(BatchStrategy.WINCLIP, "winclip"),
    BatchStrategy.VLM: lambda _settings: VlmScoring(),
    BatchStrategy.PATCHCORE_VLM: lambda settings: PatchCoreVlmScoring(_recheck_mode(settings)),
}


__all__ = [
    "SCORING_STRATEGIES",
    "Decision",
    "LocalScoring",
    "PatchCoreVlmScoring",
    "ScoringStrategy",
    "VlmScoring",
    "decide_visual_hit",
    "needs_visual_recheck",
]
