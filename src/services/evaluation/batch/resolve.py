"""Batch spec resolution: samples, PatchCore references, checklists and the decision rule.

Validation only (no torch, no LLM): the result is a ``ResolvedBatch`` that a runner scores.
"""

from __future__ import annotations

import random
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING

from src.core.config import Settings, storage_path
from src.core.errors import NotFoundError, ValidationError
from src.db.models import CalibrationScope
from src.schemas.batch import GENERIC_CHECKLIST_NAME, LOCAL_STRATEGIES, VLM_STRATEGIES, BatchSpec
from src.schemas.common import BatchStrategy, DecisionPolicy, TrainRole
from src.schemas.dataset import SampleRecord
from src.schemas.llm import ModelIdentity
from src.services.datasets import DatasetCatalog
from src.services.datasets.references import REFERENCE_SELECTORS, ReferenceSelector
from src.services.evaluation.benchmarks.base import (
    deterministic_seed,
    select_patchcore_references,
)
from src.services.evaluation.benchmarks.vlm_prompts import (
    PATCHCORE_NUM_REFERENCES,
    PATCHCORE_THRESHOLD,
)
from src.services.llm.decision import (
    DecisionRule,
    VisualInputs,
    calibration_scope,
    image_digest,
    latest_vlm_calibration,
    make_decision_rule,
)
from src.services.skills import audit
from src.services.vision.winclip import WINCLIP_THRESHOLD

if TYPE_CHECKING:
    from src.db.models import ScoreCalibration, Skill
    from src.db.repos import Repositories


@dataclass(frozen=True)
class ChecklistSource:
    """Checklist text plus the skill whose exemplar crop is shown to the VLM.

    The generic checklist has no skill and no exemplar (``exemplar_path`` None).
    """

    skill_name: str
    checklist: str
    exemplar_path: Path | None


@dataclass(frozen=True)
class ResolvedBatch:
    """A validated spec: samples, PatchCore references per category, and what the VLM sees.

    ``vlm_references`` maps each sample to the good image the VLM compares it with (chosen
    by the spec's reference policy); ``decision`` turns the VLM answer into a call.
    ``threshold`` is the local scorer's raw threshold; ``calibration_samples`` is the
    calibration set a local strategy with the calibrated decision scores first.
    ``visual_inputs`` (VLM strategies, per category) is what the VLM is shown besides the
    checklist: with the checklist and the model it is the calibration scope.
    """

    spec: BatchSpec
    samples: tuple[SampleRecord, ...]
    references: Mapping[str, tuple[SampleRecord, ...]]
    checklists: Mapping[str, ChecklistSource]
    threshold: float
    decision: DecisionRule
    vlm_references: Mapping[str, SampleRecord]
    calibration_samples: tuple[SampleRecord, ...] = ()
    visual_inputs: Mapping[str, VisualInputs] = field(default_factory=dict)

    def vlm_scope(self, category: str, identity: ModelIdentity) -> CalibrationScope:
        """The VLM calibration scope of one category: its checklist, the model and inputs."""
        return calibration_scope(
            self.checklists[category].checklist, identity, self.visual_inputs[category]
        )


# One predicate per spec filter: an empty filter list keeps every record.
_SPEC_FILTERS: tuple[Callable[[BatchSpec, SampleRecord], bool], ...] = (
    lambda spec, r: not spec.categories or r.category in spec.categories,
    lambda spec, r: not spec.splits or r.split in spec.splits,
    lambda spec, r: not spec.labels or r.label in spec.labels,
    lambda spec, r: not spec.anomaly_kinds or r.anomaly_kind in spec.anomaly_kinds,
)


def select_samples(records: Sequence[SampleRecord], spec: BatchSpec) -> list[SampleRecord]:
    """Filter catalog records by the spec, then draw ``limit`` of them with ``sample_seed``."""
    available = {r.category for r in records}
    unknown = sorted(set(spec.categories) - available)
    if unknown:
        raise ValidationError(
            f"Unknown categories for {spec.dataset!r}: {unknown}; available: {sorted(available)}"
        )
    matched = [r for r in records if all(keep(spec, r) for keep in _SPEC_FILTERS)]
    if spec.limit is not None and len(matched) > spec.limit:
        rng = random.Random(deterministic_seed(spec.sample_seed, f"batch:{spec.dataset}"))
        matched = sorted(rng.sample(matched, spec.limit), key=lambda r: r.sample_id)
    return matched


# --- checklists -----------------------------------------------------------------------------

Checklists = tuple[dict[str, ChecklistSource], float | None]


def _audited(text: str, message: str) -> str:
    """``text`` when the Skill audit passes; otherwise ``message`` plus the broken rules."""
    findings = audit(text)
    if findings:
        rules = sorted({f.rule for f in findings})
        raise ValidationError(f"{message}: {rules}")
    return text


def _skill_exemplar(skill: Skill, repo: Repositories, settings: Settings) -> Path:
    if skill.spec.exemplar_id is None:
        raise ValidationError(f"Skill {skill.spec.name!r} has no visual exemplar")
    exemplar = repo.get_exemplar(skill.spec.exemplar_id)
    return storage_path(exemplar.crop_uri, settings)


def _checklist_from_skill(
    skill_name: str,
    categories: Sequence[str],
    repo: Repositories,
    settings: Settings,
) -> Checklists:
    """One named skill supplies checklist, exemplar and threshold for every category."""
    try:
        skill = repo.get_skill(skill_name)
    except NotFoundError as exc:
        raise ValidationError(f"Unknown skill: {skill_name!r}") from exc
    source = ChecklistSource(
        skill_name=skill.spec.name,
        checklist=skill.spec.description,
        exemplar_path=_skill_exemplar(skill, repo, settings),
    )
    return {cat: source for cat in categories}, skill.spec.threshold


def _exemplar_owner(skills: Sequence[Skill], process_type: str) -> Skill | None:
    """First (newest) skill of the process that has a visual exemplar."""
    return next(
        (
            s
            for s in skills
            if s.spec.process_type == process_type and s.spec.exemplar_id is not None
        ),
        None,
    )


def _checklist_from_text(
    checklist_text: str | None,
    categories: Sequence[str],
    samples: Sequence[SampleRecord],
    catalog: DatasetCatalog,
    repo: Repositories,
    settings: Settings,
) -> Checklists:
    """Audited free-text checklist; each category borrows its process's newest exemplar."""
    text = _audited(
        (checklist_text or "").strip(), "checklist_text rejected by the Skill audit (L3)"
    )
    skills = sorted(repo.list_skills(), key=lambda s: s.created_at, reverse=True)
    sources: dict[str, ChecklistSource] = {}
    for cat in categories:
        process_type = catalog.process_type(next(r for r in samples if r.category == cat))
        owner = _exemplar_owner(skills, process_type)
        if owner is None:
            raise ValidationError(
                f"checklist_text needs a published visual skill for process {process_type!r} "
                f"(category {cat!r}) to supply the defect exemplar"
            )
        sources[cat] = ChecklistSource(
            skill_name=owner.spec.name,
            checklist=text,
            exemplar_path=_skill_exemplar(owner, repo, settings),
        )
    return sources, None


def load_generic_checklist(settings: Settings) -> str:
    """The built-in generic checklist (config/generic_checklist.txt), audited like any text."""
    path = settings.generic_checklist_file
    try:
        text = path.read_text(encoding="utf-8").strip()
    except OSError as exc:
        raise ValidationError(f"Cannot read the generic checklist {path}: {exc}") from exc
    if not text:
        raise ValidationError(f"The generic checklist {path} is empty")
    return _audited(text, "The generic checklist is rejected by the Skill audit")


def _checklist_generic(categories: Sequence[str], settings: Settings) -> Checklists:
    """The generic checklist for every category: no skill, no exemplar."""
    source = ChecklistSource(
        skill_name=GENERIC_CHECKLIST_NAME,
        checklist=load_generic_checklist(settings),
        exemplar_path=None,
    )
    return {cat: source for cat in categories}, None


def _resolve_checklists(
    spec: BatchSpec,
    samples: Sequence[SampleRecord],
    catalog: DatasetCatalog,
    repo: Repositories,
    settings: Settings,
) -> Checklists:
    categories = sorted({r.category for r in samples})
    if spec.checklist_skill is not None:
        return _checklist_from_skill(spec.checklist_skill, categories, repo, settings)
    if spec.checklist_generic:
        return _checklist_generic(categories, settings)
    return _checklist_from_text(spec.checklist_text, categories, samples, catalog, repo, settings)


# --- decision and references ----------------------------------------------------------------


def _visual_inputs(
    spec: BatchSpec,
    checklists: Mapping[str, ChecklistSource],
    pools: Mapping[str, Sequence[SampleRecord]],
    fixed: Mapping[str, SampleRecord],
    selector: ReferenceSelector,
) -> dict[str, VisualInputs]:
    """Per category: the exemplar digest and the reference identity the VLM is shown."""
    return {
        cat: VisualInputs(
            exemplar_sha256=image_digest(source.exemplar_path),
            reference_policy=spec.reference_policy,
            reference_id=selector.reference_id(pools[cat], fixed[cat]),
        )
        for cat, source in checklists.items()
    }


@dataclass(frozen=True)
class CalibrationImages:
    """The images a threshold was taken from, by sample id and by image content digest."""

    sample_ids: frozenset[str]
    sha256s: frozenset[str]

    @classmethod
    def of_records(cls, records: Sequence[SampleRecord]) -> CalibrationImages:
        return cls(frozenset(r.sample_id for r in records), frozenset(r.sha256 for r in records))

    @classmethod
    def of_calibration(
        cls, calibration: ScoreCalibration, catalog: DatasetCatalog
    ) -> CalibrationImages:
        """A stored calibration's samples; their digests come from the catalog (an id the
        catalog no longer lists still matches by id)."""
        try:
            by_id = {r.sample_id: r for r in catalog.records(calibration.dataset)}
        except NotFoundError:
            by_id = {}
        ids = frozenset(calibration.sample_ids)
        return cls(ids, frozenset(by_id[sid].sha256 for sid in ids if sid in by_id))

    def overlap(self, samples: Sequence[SampleRecord]) -> list[str]:
        """Evaluated sample ids that are calibration images (same id or same content)."""
        return [
            r.sample_id
            for r in samples
            if r.sample_id in self.sample_ids or r.sha256 in self.sha256s
        ]

    def reject_overlap(self, samples: Sequence[SampleRecord]) -> None:
        """A calibrated batch may not evaluate the images its threshold was taken from."""
        overlap = self.overlap(samples)
        if overlap:
            shown = ", ".join(overlap[:5]) + (" ..." if len(overlap) > 5 else "")
            raise ValidationError(
                f"decision 'calibrated': {len(overlap)} of the {len(samples)} evaluated "
                f"samples overlap the calibration set (same sample id or image content): "
                f"{shown}; evaluate other splits (dev/test) or calibrate on other images"
            )


def _resolve_decision(
    resolved: ResolvedBatch,
    catalog: DatasetCatalog,
    repo: Repositories,
    settings: Settings,
    identity: ModelIdentity | None,
) -> DecisionRule:
    """The VLM decision rule; ``calibrated`` needs the newest calibration of its scope made
    on the batch's (single) category, whose stored samples are none of the batch's. A local
    strategy has no VLM answer: raw here."""
    spec = resolved.spec
    if spec.decision is DecisionPolicy.RAW or spec.strategy not in VLM_STRATEGIES:
        return make_decision_rule(DecisionPolicy.RAW, settings, None)
    if identity is None:
        raise ValidationError("decision 'calibrated' needs the LLM provider, model and effort")
    checklists = resolved.checklists
    if len(checklists) != 1 or len({s.checklist for s in checklists.values()}) != 1:
        raise ValidationError(
            "decision 'calibrated' needs a single category and checklist for the batch"
        )
    (category,) = checklists
    calibration = latest_vlm_calibration(
        repo,
        checklists[category].checklist,
        identity,
        resolved.visual_inputs[category],
        category,
    )
    if calibration is not None:
        CalibrationImages.of_calibration(calibration, catalog).reject_overlap(resolved.samples)
    return make_decision_rule(spec.decision, settings, calibration)


def _calibration_set(
    spec: BatchSpec, chosen: Sequence[SampleRecord], catalog: DatasetCatalog
) -> tuple[SampleRecord, ...]:
    """The category's calibration set under the calibrated decision (one category only, none
    of the batch's samples in it); a local strategy scores it first, so it must exist."""
    if spec.decision is not DecisionPolicy.CALIBRATED:
        return ()
    categories = sorted({r.category for r in chosen})
    if len(categories) != 1:
        raise ValidationError("decision 'calibrated' needs a single category for the batch")
    calibration = catalog.train_good(spec.dataset, categories[0], TrainRole.CALIBRATION)
    if not calibration and spec.strategy in LOCAL_STRATEGIES:
        raise ValidationError(
            f"Category {categories[0]!r} of {spec.dataset!r} has no calibration set "
            "(it needs more than 40 train/good images)"
        )
    CalibrationImages.of_records(calibration).reject_overlap(chosen)
    return calibration


def _reference_pools(
    spec: BatchSpec, chosen: Sequence[SampleRecord], catalog: DatasetCatalog
) -> tuple[dict[str, tuple[SampleRecord, ...]], dict[str, tuple[SampleRecord, ...]]]:
    """Per category: the reference pool outside the batch, and the PatchCore references."""
    sample_ids = {r.sample_id for r in chosen}
    pools: dict[str, tuple[SampleRecord, ...]] = {}
    references: dict[str, tuple[SampleRecord, ...]] = {}
    for cat in sorted({r.category for r in chosen}):
        pools[cat] = tuple(
            r
            for r in catalog.train_good(spec.dataset, cat, TrainRole.REFERENCE)
            if r.sample_id not in sample_ids
        )
        refs = select_patchcore_references(
            pools[cat], cat, seed=spec.sample_seed, n_refs=PATCHCORE_NUM_REFERENCES
        )
        if len(refs) < 2:
            raise ValidationError(
                f"Category {cat!r} needs at least 2 reference-pool images outside the batch"
            )
        references[cat] = refs
    return pools, references


# Raw threshold of each strategy's local score (PatchCore's is overridden by a skill's).
LOCAL_THRESHOLDS: dict[BatchStrategy, float] = {
    BatchStrategy.PATCHCORE: PATCHCORE_THRESHOLD,
    BatchStrategy.PATCHCORE_VLM: PATCHCORE_THRESHOLD,
    BatchStrategy.WINCLIP: WINCLIP_THRESHOLD,
}


def resolve_batch(
    spec: BatchSpec,
    catalog: DatasetCatalog,
    repo: Repositories,
    settings: Settings,
    identity: ModelIdentity | None = None,
    *,
    samples: Sequence[SampleRecord] | None = None,
) -> ResolvedBatch:
    """Validate a spec against the catalog and registry (no torch, no LLM).

    ``samples`` replaces the spec's filters (the calibration run scores its calibration set);
    ``identity`` is the model that will answer, needed only by the calibrated decision.
    """
    try:
        records = catalog.records(spec.dataset)
    except NotFoundError as exc:
        raise ValidationError(str(exc)) from exc
    chosen = list(samples) if samples is not None else select_samples(records, spec)
    if not chosen:
        raise ValidationError("No samples match the batch filters")

    calibration_set = _calibration_set(spec, chosen, catalog)
    pools, references = _reference_pools(spec, chosen, catalog)
    checklists: dict[str, ChecklistSource] = {}
    threshold: float | None = LOCAL_THRESHOLDS.get(spec.strategy)
    vlm_references: dict[str, SampleRecord] = {}
    visual_inputs: dict[str, VisualInputs] = {}
    if spec.strategy in VLM_STRATEGIES:
        checklists, threshold = _resolve_checklists(spec, chosen, catalog, repo, settings)
        selector = REFERENCE_SELECTORS[spec.reference_policy](repo)
        fixed = {cat: refs[0] for cat, refs in references.items()}
        vlm_references = selector.select(chosen, pools, fixed)
        visual_inputs = _visual_inputs(spec, checklists, pools, fixed, selector)
    resolved = ResolvedBatch(
        spec=spec,
        samples=tuple(chosen),
        references=references,
        checklists=checklists,
        threshold=threshold if threshold is not None else PATCHCORE_THRESHOLD,
        decision=make_decision_rule(DecisionPolicy.RAW, settings, None),
        vlm_references=vlm_references,
        calibration_samples=calibration_set if spec.strategy in LOCAL_STRATEGIES else (),
        visual_inputs=visual_inputs,
    )
    return replace(
        resolved, decision=_resolve_decision(resolved, catalog, repo, settings, identity)
    )


__all__ = [
    "LOCAL_THRESHOLDS",
    "CalibrationImages",
    "ChecklistSource",
    "ResolvedBatch",
    "load_generic_checklist",
    "resolve_batch",
    "select_samples",
]
