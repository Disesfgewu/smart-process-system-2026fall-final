"""Job commands (also spawned by the API's JobManager): batch, calibrate, train-prompt.

Each one reads its spec from ``--spec-file`` overridden by explicit flags, appends progress
events to ``--events-file``, and exits 0 when completed, 130 when cancelled, 1 otherwise.
"""

from __future__ import annotations

import argparse
import asyncio
from pathlib import Path
from typing import TYPE_CHECKING

from src.cli.base import (
    Command,
    job_exit_code,
    run_cancellable,
    spec_data,
    vlm_identity,
)

if TYPE_CHECKING:
    from pydantic import BaseModel

    from src.container import Container
    from src.schemas.batch import BatchReport, BatchSpec
    from src.schemas.calibration import CalibrationReport, CalibrationSpec
    from src.schemas.training import TrainingEvent, TrainingReport, TrainingSpec

_BATCH_SPEC_FLAGS: tuple[str, ...] = (
    "dataset",
    "categories",
    "splits",
    "labels",
    "anomaly_kinds",
    "limit",
    "sample_seed",
    "strategy",
    "checklist_skill",
    "checklist_text",
    "checklist_generic",
    "max_vlm_calls",
    "concurrency",
    "reference_policy",
    "decision",
)

_CALIBRATION_SPEC_FLAGS: tuple[str, ...] = (
    "dataset",
    "category",
    "checklist_skill",
    "checklist_text",
    "checklist_generic",
    "reference_policy",
    "sample_seed",
    "max_vlm_calls",
    "concurrency",
)

_TRAINING_SPEC_FLAGS: tuple[str, ...] = (
    "dataset",
    "category",
    "skill",
    "strategy",
    "dev_size",
    "rounds",
    "candidates_per_round",
    "patience",
    "max_vlm_calls",
    "holdout_size",
    "sample_seed",
    "concurrency",
    "reference_policy",
    "decision",
    "max_false_alarm_rate",
)

# --- shared arguments (same flag, same help in every job command) ---------------------------


def _add_dataset(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--dataset", help="Catalog dataset name (default: mvtec-loco).")


def _add_reference_policy(parser: argparse.ArgumentParser) -> None:
    from src.schemas.common import ReferencePolicy

    parser.add_argument(
        "--reference-policy", choices=[v.value for v in ReferencePolicy],
        help="Good image shown to the VLM: fixed or nearest (default: fixed).",
    )


def _add_concurrency(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--concurrency", type=int, help="Parallel VLM calls (default: 1).")


def _add_vlm_budget(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--max-vlm-calls", type=int, help="VLM call budget; the rest stay unscored."
    )
    _add_concurrency(parser)


def _add_generic(group: argparse._MutuallyExclusiveGroup) -> None:
    group.add_argument(
        "--generic", dest="checklist_generic", action="store_const", const=True,
        help="Built-in generic checklist: no skill, no defect exemplar.",
    )


def _add_job_files(parser: argparse.ArgumentParser, spec_help: str) -> None:
    parser.add_argument("--spec-file", type=Path, help=spec_help)
    parser.add_argument("--events-file", type=Path, help="Append progress events as JSONL.")


def _validated[S: BaseModel](
    model: type[S], args: argparse.Namespace, flags: tuple[str, ...], what: str
) -> S:
    """The spec model from --spec-file plus flags; a pydantic error becomes ValidationError."""
    import pydantic

    from src.core.errors import ValidationError

    try:
        return model.model_validate(spec_data(args, flags))
    except pydantic.ValidationError as exc:
        raise ValidationError(f"Invalid {what} spec: {exc}") from exc


# --- commands -------------------------------------------------------------------------------


class BatchCommand(Command):
    name = "batch"
    help = (
        "Batch-test a dataset subset: PatchCore, WinCLIP, VLM + checklist, or PatchCore + VLM."
    )

    def configure(self, parser: argparse.ArgumentParser) -> None:
        from src.schemas.common import (
            AnomalyKind,
            BatchStrategy,
            DecisionPolicy,
            SampleLabel,
            SampleSplit,
        )

        _add_dataset(parser)
        parser.add_argument(
            "--category", "--categories", dest="categories", nargs="+", metavar="CATEGORY",
            help="Categories to include (default: all).",
        )
        parser.add_argument(
            "--split", "--splits", dest="splits", nargs="+",
            choices=[s.value for s in SampleSplit], help="Splits to include (default: dev).",
        )
        parser.add_argument(
            "--label", "--labels", dest="labels", nargs="+",
            choices=[v.value for v in SampleLabel], help="Labels to include (default: all).",
        )
        parser.add_argument(
            "--anomaly-kind", "--anomaly-kinds", dest="anomaly_kinds", nargs="+",
            choices=[v.value for v in AnomalyKind],
            help="Anomaly kinds to include (default: all).",
        )
        parser.add_argument("--limit", type=int, help="Sample at most N images (default: all).")
        parser.add_argument(
            "--sample-seed", type=int, help="Seed for drawing --limit samples (default: 42)."
        )
        parser.add_argument(
            "--strategy", choices=[v.value for v in BatchStrategy],
            help="Scoring strategy (default: patchcore).",
        )
        checklist = parser.add_mutually_exclusive_group()
        checklist.add_argument(
            "--skill", dest="checklist_skill", help="Use this skill's checklist and exemplar."
        )
        checklist.add_argument(
            "--checklist", dest="checklist_text", help="Custom checklist text (audited first)."
        )
        _add_generic(checklist)
        _add_vlm_budget(parser)
        _add_reference_policy(parser)
        parser.add_argument(
            "--decision", choices=[v.value for v in DecisionPolicy],
            help=(
                "Answer -> call: raw or calibrated (default: raw). A calibrated patchcore or "
                "winclip batch first scores the calibration set and stores its threshold."
            ),
        )
        _add_job_files(parser, "BatchSpec JSON; explicit flags override its fields.")
        parser.add_argument("--batch-id", help="Batch id (default: generated).")

    @staticmethod
    def _spec(args: argparse.Namespace) -> BatchSpec:
        from src.schemas.batch import BatchSpec

        return _validated(BatchSpec, args, _BATCH_SPEC_FLAGS, "batch")

    def run(self, args: argparse.Namespace, container: Container) -> int:
        from src.schemas.batch import VLM_STRATEGIES
        from src.schemas.common import DecisionPolicy
        from src.services.datasets import DatasetCatalog
        from src.services.evaluation.batch import (
            BatchRunner,
            JsonlEventWriter,
            format_batch_summary,
            resolve_batch,
        )

        settings = container.settings
        spec = self._spec(args)
        catalog = DatasetCatalog(settings)
        # The VLM phase always uses the LLM reasoner (Reasoner.visual_check, the online path).
        vlm = container.with_llm_reasoner()
        uses_vlm = spec.strategy in VLM_STRATEGIES
        calibrated = spec.decision is DecisionPolicy.CALIBRATED
        if uses_vlm or calibrated:
            container.repo.ensure_schema()
        identity = vlm_identity(vlm) if calibrated and uses_vlm else None
        resolved = resolve_batch(spec, catalog, container.repo, settings, identity)
        runner = BatchRunner(
            settings,
            catalog,
            resolved,
            patchcore_factory=lambda: container.vision_registry.get("patchcore"),
            reasoner_factory=lambda: vlm.reasoner,
            batch_id=args.batch_id,
            emit=JsonlEventWriter(args.events_file) if args.events_file else None,
            observations=container.repo if uses_vlm else None,
            calibrations=container.repo if calibrated else None,
        )
        report: BatchReport = asyncio.run(run_cancellable(runner.run, vlm, container))
        print(format_batch_summary(report, runner.report_path))
        return job_exit_code(report.status)


class CalibrateCommand(Command):
    name = "calibrate"
    help = (
        "Score a category's calibration set (train/good only) with the VLM and store the "
        "good_max threshold for the calibrated decision."
    )

    def configure(self, parser: argparse.ArgumentParser) -> None:
        _add_dataset(parser)
        parser.add_argument("--category", help="Dataset category (required).")
        checklist = parser.add_mutually_exclusive_group()
        checklist.add_argument(
            "--skill", dest="checklist_skill", help="Use this skill's checklist and exemplar."
        )
        checklist.add_argument(
            "--checklist-file", type=Path, help="UTF-8 file holding the checklist text."
        )
        _add_generic(checklist)
        _add_reference_policy(parser)
        parser.add_argument(
            "--sample-seed", type=int, help="Seed for the PatchCore reference draw (default: 42)."
        )
        _add_vlm_budget(parser)
        _add_job_files(parser, "CalibrationSpec JSON; explicit flags override it.")
        parser.add_argument("--job-id", help="Calibration job id (default: generated).")

    @staticmethod
    def _spec(args: argparse.Namespace) -> CalibrationSpec:
        from src.core.errors import ValidationError
        from src.schemas.calibration import CalibrationSpec

        args.checklist_text = None
        if getattr(args, "checklist_file", None) is not None:
            try:
                args.checklist_text = args.checklist_file.read_text(encoding="utf-8").strip()
            except OSError as exc:
                raise ValidationError(f"Cannot read --checklist-file: {exc}") from exc
        return _validated(CalibrationSpec, args, _CALIBRATION_SPEC_FLAGS, "calibration")

    def run(self, args: argparse.Namespace, container: Container) -> int:
        from src.services.datasets import DatasetCatalog
        from src.services.evaluation.batch import JsonlEventWriter
        from src.services.evaluation.calibration import (
            CalibrationRunner,
            format_calibration_summary,
            resolve_calibration,
        )

        settings = container.settings
        spec = self._spec(args)
        catalog = DatasetCatalog(settings)
        container.repo.ensure_schema()
        resolved = resolve_calibration(spec, catalog, container.repo, settings)
        vlm = container.with_llm_reasoner()
        identity = vlm_identity(vlm)
        runner = CalibrationRunner(
            settings,
            catalog,
            container.repo,
            spec,
            resolved,
            identity,
            reasoner_factory=lambda: vlm.reasoner,
            job_id=args.job_id,
            emit=JsonlEventWriter(args.events_file) if args.events_file else None,
        )
        print(
            f"Calibrating {spec.dataset}/{spec.category}: {len(resolved.samples)} good images, "
            f"model {identity.provider}/{identity.model_name} effort {identity.effort}, "
            f"reference {spec.reference_policy.value}",
            flush=True,
        )
        report: CalibrationReport = asyncio.run(run_cancellable(runner.run, vlm, container))
        print(format_calibration_summary(report, runner.report_path))
        return job_exit_code(report.status)


def _print_training_event(event: TrainingEvent) -> None:
    """The terminal line of a CANDIDATE or ROUND training event (others print nothing)."""
    from src.schemas.common import TrainingEventType
    from src.schemas.training import CandidateResult
    from src.services.evaluation.prompt_training import format_candidate_line

    if event.type is TrainingEventType.CANDIDATE:
        candidate = CandidateResult.model_validate(event.payload["candidate"])
        print(format_candidate_line(candidate), flush=True)
    elif event.type is TrainingEventType.ROUND:
        from src.services.evaluation.prompt_training import NO_ELIGIBLE_BEST

        best = event.payload.get("best_reward")
        best_text = (
            f"{best:.4f}"
            if best is not None
            else (NO_ELIGIBLE_BEST if event.payload.get("best_candidate_id") is None else "None")
        )
        print(
            f"Round {event.payload['round']}: best reward {best_text}"
            f" (improved={event.payload['improved']}, "
            f"parent #{event.payload.get('parent_candidate_id')}, "
            f"dev VLM calls {event.payload['vlm_calls']})",
            flush=True,
        )


class TrainPromptCommand(Command):
    name = "train-prompt"
    help = (
        "Prompt training: rewrite a skill's checklist with the dev batch score as the reward, "
        "then compare initial vs best once on holdout (no weight updates; publish needs L2)."
    )

    def configure(self, parser: argparse.ArgumentParser) -> None:
        from src.schemas.batch import VLM_STRATEGIES
        from src.schemas.common import DecisionPolicy

        _add_dataset(parser)
        parser.add_argument("--category", help="Dataset category to train on (required).")
        _add_reference_policy(parser)
        parser.add_argument(
            "--decision", choices=[v.value for v in DecisionPolicy],
            help=(
                "raw, or calibrated: each candidate is first calibrated on the calibration set "
                "and scored with its own threshold (default: raw)."
            ),
        )
        parser.add_argument(
            "--max-false-alarm-rate", type=float,
            help="Candidates whose dev good false-alarm rate exceeds this cannot be best.",
        )
        parser.add_argument(
            "--skill", help="Published visual skill: initial checklist and exemplar (required)."
        )
        parser.add_argument(
            "--strategy", choices=sorted(s.value for s in VLM_STRATEGIES),
            help="Scoring strategy (default: patchcore+vlm).",
        )
        parser.add_argument(
            "--dev-size", type=int,
            help="Dev samples, stratified once and shared by every candidate (default: 16).",
        )
        parser.add_argument("--rounds", type=int, help="Proposal rounds (default: 3).")
        parser.add_argument(
            "--candidates-per-round", type=int, help="Rewrites asked per round (default: 3)."
        )
        parser.add_argument(
            "--patience", type=int, help="Stop after N rounds without improvement (default: 2)."
        )
        parser.add_argument(
            "--max-vlm-calls", type=int,
            help="Total VLM call cap incl. the 2 x holdout-size reserve (default: 240).",
        )
        parser.add_argument(
            "--holdout-size", type=int,
            help="Holdout samples, scored only after training (default: 40).",
        )
        parser.add_argument(
            "--sample-seed", type=int, help="Seed for the stratified draws (default: 42)."
        )
        _add_concurrency(parser)
        _add_job_files(parser, "TrainingSpec JSON; explicit flags override it.")
        parser.add_argument("--training-id", help="Training id (default: generated).")

    @staticmethod
    def _spec(args: argparse.Namespace) -> TrainingSpec:
        from src.schemas.training import TrainingSpec

        return _validated(TrainingSpec, args, _TRAINING_SPEC_FLAGS, "training")

    def run(self, args: argparse.Namespace, container: Container) -> int:
        from src.schemas.common import SampleSplit
        from src.services.datasets import DatasetCatalog
        from src.services.evaluation.batch import JsonlEventWriter
        from src.services.evaluation.prompt_training import (
            PromptTrainer,
            format_training_summary,
            resolve_training_split,
        )

        settings = container.settings
        spec = self._spec(args)
        catalog = DatasetCatalog(settings)
        dev = resolve_training_split(spec, SampleSplit.DEV, catalog, container.repo, settings)
        writer = JsonlEventWriter(args.events_file) if args.events_file else None

        async def _emit(event: TrainingEvent) -> None:
            if writer is not None:
                await writer(event)
            _print_training_event(event)

        # The VLM and the proposer always use the LLM reasoner (the online prompts/parsers).
        container.repo.ensure_schema()
        vlm = container.with_llm_reasoner()
        trainer = PromptTrainer(
            settings,
            catalog,
            container.repo,
            spec,
            patchcore_factory=lambda: container.vision_registry.get("patchcore"),
            reasoner_factory=lambda: vlm.reasoner,
            dev=dev,
            training_id=args.training_id,
            emit=_emit,
        )

        print(
            f"Prompt training {trainer.training_id}: dev {len(dev.samples)} samples, "
            f"skill {spec.skill}, strategy {spec.strategy.value}, "
            f"reference {spec.reference_policy.value}, decision {spec.decision.value}, "
            f"false-alarm cap {spec.max_false_alarm_rate}",
            flush=True,
        )
        report: TrainingReport = asyncio.run(run_cancellable(trainer.run, vlm, container))
        print(format_training_summary(report, trainer.report_path))
        return job_exit_code(report.status)


__all__ = ["BatchCommand", "CalibrateCommand", "TrainPromptCommand"]
