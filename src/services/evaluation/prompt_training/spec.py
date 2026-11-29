"""Training spec resolution (dev / holdout / calibration sets) and the VLM call budget.

Dev only: the dev subset is drawn once (stratified) and shared by every candidate; the holdout
subset is resolved only after training has stopped. With the calibrated decision every
candidate is first scored on the category's calibration set, and its VLM calls count toward
the training budget.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from src.core.config import Settings
from src.core.errors import ValidationError
from src.schemas.batch import BatchSpec
from src.schemas.calibration import CalibrationSpec
from src.schemas.common import DecisionPolicy, SampleSplit
from src.schemas.training import TrainingSpec
from src.services.datasets import DatasetCatalog
from src.services.evaluation.batch import ResolvedBatch, resolve_batch
from src.services.evaluation.benchmarks.base import stratified_sample
from src.services.evaluation.calibration import resolve_calibration

if TYPE_CHECKING:
    from src.db.repos import Repositories


def resolve_training_split(
    spec: TrainingSpec,
    split: SampleSplit,
    catalog: DatasetCatalog,
    repo: Repositories,
    settings: Settings,
) -> ResolvedBatch:
    """Resolve one split of the training category, stratified down to its configured size."""
    if split not in (SampleSplit.DEV, SampleSplit.HOLDOUT):
        raise ValidationError(f"Prompt training uses dev/holdout only, not {split.value!r}")
    batch_spec = BatchSpec(
        dataset=spec.dataset,
        categories=[spec.category],
        splits=[split],
        strategy=spec.strategy,
        checklist_skill=spec.skill,
        sample_seed=spec.sample_seed,
        concurrency=spec.concurrency,
        reference_policy=spec.reference_policy,
    )
    resolved = resolve_batch(batch_spec, catalog, repo, settings)
    size = spec.dev_size if split is SampleSplit.DEV else spec.holdout_size
    samples = stratified_sample(
        resolved.samples,
        size,
        seed=spec.sample_seed,
        key=f"train-prompt:{spec.dataset}:{spec.category}:{split.value}",
    )
    return replace(resolved, samples=tuple(samples))


def resolve_training_calibration(
    spec: TrainingSpec,
    catalog: DatasetCatalog,
    repo: Repositories,
    settings: Settings,
) -> ResolvedBatch | None:
    """The calibration set every candidate is calibrated on (None for the raw decision).

    The training budget must cover at least the initial checklist's calibration and dev run.
    """
    if spec.decision is not DecisionPolicy.CALIBRATED:
        return None
    resolved = resolve_calibration(
        CalibrationSpec(
            dataset=spec.dataset,
            category=spec.category,
            checklist_skill=spec.skill,
            reference_policy=spec.reference_policy,
            sample_seed=spec.sample_seed,
            concurrency=spec.concurrency,
        ),
        catalog,
        repo,
        settings,
    )
    floor = len(resolved.samples) + spec.dev_size
    if spec.training_vlm_budget < floor:
        raise ValidationError(
            f"decision 'calibrated' needs max_vlm_calls >= calibration set "
            f"({len(resolved.samples)}) + dev_size + 2 * holdout_size = "
            f"{floor + 2 * spec.holdout_size}"
        )
    return resolved


def with_checklist(resolved: ResolvedBatch, checklist: str) -> ResolvedBatch:
    """The same samples and references scored with another checklist text."""
    return replace(
        resolved,
        checklists={
            cat: replace(source, checklist=checklist)
            for cat, source in resolved.checklists.items()
        },
    )


@dataclass
class TrainingBudget:
    """VLM calls spent on dev (incl. calibrations) and holdout against the spec's caps.

    ``calibration_need`` is what a candidate's calibration needs at least (0 for the raw
    decision); ``dev_need`` is what one dev run needs at least once the dev scores are known.
    """

    spec: TrainingSpec
    calibration_need: int = 0
    dev_need: int = 0
    dev_calls: int = 0
    holdout_calls: int = 0

    @property
    def total_calls(self) -> int:
        return self.dev_calls + self.holdout_calls

    def can_afford(self) -> bool:
        """Room for one more candidate's minimum need (calibration set plus dev; its runners
        are capped at the rest)."""
        need = self.calibration_need + self.dev_need
        return self.dev_calls + need <= self.spec.training_vlm_budget

    def dev_left(self) -> int:
        """Cap of the next dev run: the training budget not spent yet."""
        return self.spec.training_vlm_budget - self.dev_calls

    def calibration_left(self) -> int:
        """Cap of the next calibration run: it may not eat into the dev run's minimum need."""
        return self.spec.training_vlm_budget - self.dev_calls - self.dev_need

    def remaining(self) -> int:
        """Calls left under the total cap (the holdout checks spend these)."""
        return self.spec.max_vlm_calls - self.dev_calls - self.holdout_calls


__all__ = [
    "TrainingBudget",
    "resolve_training_calibration",
    "resolve_training_split",
    "with_checklist",
]
