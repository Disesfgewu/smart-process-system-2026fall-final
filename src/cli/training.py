"""Prompt-training command (``evoskill train-prompt``, also spawned by the JobManager)."""

from __future__ import annotations

import argparse
import asyncio
from typing import TYPE_CHECKING

from src.cli.base import Command, job_exit_code, run_cancellable
from src.cli.job_options import (
    add_concurrency,
    add_dataset,
    add_job_files,
    add_reference_policy,
    validated,
)

if TYPE_CHECKING:
    from src.container import Container
    from src.schemas.training import TrainingEvent, TrainingReport, TrainingSpec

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

        add_dataset(parser)
        parser.add_argument("--category", help="Dataset category to train on (required).")
        add_reference_policy(parser)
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
        add_concurrency(parser)
        add_job_files(parser, "TrainingSpec JSON; explicit flags override it.")
        parser.add_argument("--training-id", help="Training id (default: generated).")

    @staticmethod
    def _spec(args: argparse.Namespace) -> TrainingSpec:
        from src.schemas.training import TrainingSpec

        return validated(TrainingSpec, args, _TRAINING_SPEC_FLAGS, "training")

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


__all__ = ["TrainPromptCommand"]
