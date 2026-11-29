"""Job commands (also spawned by the API's JobManager): batch, calibrate, train-prompt.

Each one reads its spec from ``--spec-file`` overridden by explicit flags, appends progress
events to ``--events-file``, and exits 0 when completed, 130 when cancelled, 1 otherwise.
``batch`` and ``calibrate`` live here, ``train-prompt`` in ``src.cli.training``; the shared
arguments are in ``src.cli.job_options``.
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
    vlm_identity,
)
from src.cli.job_options import (
    add_dataset,
    add_generic,
    add_job_files,
    add_reference_policy,
    add_vlm_budget,
    validated,
)

if TYPE_CHECKING:
    from src.container import Container
    from src.schemas.batch import BatchReport, BatchSpec
    from src.schemas.calibration import CalibrationReport, CalibrationSpec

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

        add_dataset(parser)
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
        add_generic(checklist)
        add_vlm_budget(parser)
        add_reference_policy(parser)
        parser.add_argument(
            "--decision", choices=[v.value for v in DecisionPolicy],
            help=(
                "Answer -> call: raw or calibrated (default: raw). A calibrated patchcore or "
                "winclip batch first scores the calibration set and stores its threshold."
            ),
        )
        add_job_files(parser, "BatchSpec JSON; explicit flags override its fields.")
        parser.add_argument("--batch-id", help="Batch id (default: generated).")

    @staticmethod
    def _spec(args: argparse.Namespace) -> BatchSpec:
        from src.schemas.batch import BatchSpec

        return validated(BatchSpec, args, _BATCH_SPEC_FLAGS, "batch")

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
        add_dataset(parser)
        parser.add_argument("--category", help="Dataset category (required).")
        checklist = parser.add_mutually_exclusive_group()
        checklist.add_argument(
            "--skill", dest="checklist_skill", help="Use this skill's checklist and exemplar."
        )
        checklist.add_argument(
            "--checklist-file", type=Path, help="UTF-8 file holding the checklist text."
        )
        add_generic(checklist)
        add_reference_policy(parser)
        parser.add_argument(
            "--sample-seed", type=int, help="Seed for the PatchCore reference draw (default: 42)."
        )
        add_vlm_budget(parser)
        add_job_files(parser, "CalibrationSpec JSON; explicit flags override it.")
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
        return validated(CalibrationSpec, args, _CALIBRATION_SPEC_FLAGS, "calibration")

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


__all__ = ["BatchCommand", "CalibrateCommand"]
