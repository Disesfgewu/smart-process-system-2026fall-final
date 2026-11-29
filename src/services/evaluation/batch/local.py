"""Local scorers (Strategy + Adapter + Registry) and the per-sample local score cache.

A local score (PatchCore / WinCLIP, torch) is computed on this machine without the VLM; each
sample is scored at most once so every checklist evaluated on it reuses the score.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from src.core.errors import ValidationError
from src.schemas.dataset import SampleRecord
from src.services.datasets import DatasetCatalog, ImageVariant
from src.services.evaluation.batch.resolve import ResolvedBatch
from src.services.evaluation.batch.scoring import ScoringStrategy
from src.services.evaluation.benchmarks.vlm_patchcore import observe_patchcore
from src.services.vision.base import VisionBackend
from src.services.vision.winclip import WinClipScorer

logger = logging.getLogger(__name__)


class LocalScorer(Protocol):
    """An image anomaly score in [0, 1] computed on this machine (no VLM).

    ``scorer_id`` names the model in a calibration scope, e.g. ``patchcore:wrn50``.
    """

    scorer_id: str

    def score(self, query: Path, category: str, references: Sequence[Path]) -> float: ...


PATCHCORE_SCORER_ID = "patchcore:wrn50"


class PatchCoreScorer:
    """Adapter: a PatchCore VisionBackend scored against the category's good references."""

    scorer_id = PATCHCORE_SCORER_ID

    def __init__(self, backend: VisionBackend) -> None:
        self._backend = backend

    def score(self, query: Path, category: str, references: Sequence[Path]) -> float:
        del category
        refs = list(references)
        _bbox, score, _elapsed = observe_patchcore(self._backend, query, refs[0], refs)
        return score


LocalScorerFactory = Callable[[], LocalScorer]


def local_scorer_factories(
    patchcore_factory: Callable[[], VisionBackend],
    winclip_factory: LocalScorerFactory | None = None,
) -> dict[str, LocalScorerFactory]:
    """Registry: local scorer name (``ScoringStrategy.local_scorer``) -> lazy factory."""
    return {
        "patchcore": lambda: PatchCoreScorer(patchcore_factory()),
        "winclip": winclip_factory if winclip_factory is not None else WinClipScorer,
    }


def no_local_scorer() -> Any:
    """Factory for runs whose strategy never scores locally (VLM only)."""
    raise ValidationError("This strategy has no local scorer")


@dataclass
class Located:
    """A sample's local score thresholded by the run's local rule."""

    score: float
    matched: bool
    elapsed: float


def located_elapsed(obs: Located | None) -> float:
    return obs.elapsed if obs is not None else 0.0


@dataclass(frozen=True)
class LocalObservation:
    """One sample's local score (or failure); independent of checklist and threshold."""

    score: float | None
    elapsed: float
    error: str | None = None


class LocalScoreCache:
    """Scores each sample at most once, so every checklist evaluated on it reuses the score.

    The scorer is created lazily on the first miss (torch is imported only then).
    """

    def __init__(self, catalog: DatasetCatalog, scorer_factory: LocalScorerFactory) -> None:
        self._catalog = catalog
        self._factory = scorer_factory
        self._scorer: LocalScorer | None = None
        self._observations: dict[str, LocalObservation] = {}

    def _image(self, record: SampleRecord) -> Path:
        return self._catalog.image_path(record.dataset, record.sample_id, ImageVariant.THUMB)

    @property
    def scorer(self) -> LocalScorer:
        if self._scorer is None:
            self._scorer = self._factory()
        return self._scorer

    def get(self, sample_id: str) -> LocalObservation | None:
        return self._observations.get(sample_id)

    async def observe(
        self, record: SampleRecord, references: Sequence[SampleRecord]
    ) -> LocalObservation:
        cached = self._observations.get(record.sample_id)
        if cached is not None:
            return cached
        scorer = self.scorer
        refs = [self._image(r) for r in references]
        t0 = time.perf_counter()
        try:
            score = await asyncio.to_thread(
                scorer.score, self._image(record), record.category, refs
            )
        except Exception as exc:
            logger.warning("%s failed on %s: %s", scorer.scorer_id, record.sample_id, exc)
            message = str(exc) or type(exc).__name__
            obs = LocalObservation(score=None, elapsed=time.perf_counter() - t0, error=message)
        else:
            obs = LocalObservation(score=float(score), elapsed=time.perf_counter() - t0)
        self._observations[record.sample_id] = obs
        return obs

    async def observe_all(
        self,
        resolved: ResolvedBatch,
        on_progress: Callable[[int, int], Awaitable[None]] | None = None,
    ) -> None:
        total = len(resolved.samples)
        for done, record in enumerate(resolved.samples, start=1):
            await self.observe(record, resolved.references[record.category])
            if on_progress is not None:
                await on_progress(done, total)


def planned_vlm_calls(
    resolved: ResolvedBatch, strategy: ScoringStrategy, cache: LocalScoreCache
) -> int:
    """Samples a run over ``resolved`` sends to the VLM once ``cache`` holds every sample.

    It is the minimum request count: each such sample sends one request, plus one more when
    the reply needs the format re-ask.
    """
    if strategy.local_scorer is None:
        return len(resolved.samples)
    total = 0
    for record in resolved.samples:
        obs = cache.get(record.sample_id)
        if obs is None:
            raise ValidationError(f"Local score missing for {record.sample_id}")
        if obs.score is not None and strategy.needs_vlm(obs.score >= resolved.threshold):
            total += 1
    return total


__all__ = [
    "PATCHCORE_SCORER_ID",
    "LocalObservation",
    "Located",
    "LocalScoreCache",
    "LocalScorer",
    "LocalScorerFactory",
    "PatchCoreScorer",
    "local_scorer_factories",
    "located_elapsed",
    "no_local_scorer",
    "planned_vlm_calls",
]
