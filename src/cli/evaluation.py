"""Evaluation commands: demo, ablation, redteam, compare, and the passthrough benchmarks."""

from __future__ import annotations

import argparse
import asyncio
from pathlib import Path
from typing import TYPE_CHECKING, ClassVar

from src.cli.base import Command

if TYPE_CHECKING:
    from src.container import Container


class DemoCommand(Command):
    name = "demo"
    help = "Run the closed-loop evaluation demo against a running MCP server."

    def run(self, args: argparse.Namespace, container: Container) -> int:
        from src.services.evaluation import demo

        return asyncio.run(
            demo.run_demo(
                container.settings, container.repo, container.reasoner, container.embedder
            )
        )


class AblationCommand(Command):
    name = "ablation"
    help = "Run evidence-source ablation (C0-C3) and CP token measurements."

    def configure(self, parser: argparse.ArgumentParser) -> None:
        parser.add_argument(
            "--output",
            type=Path,
            default=Path("results/ablation.json"),
            help="Output JSON path (default: results/ablation.json).",
        )

    def run(self, args: argparse.Namespace, container: Container) -> int:
        from src.services.evaluation import ablation

        asyncio.run(
            ablation.run_ablation(
                container.settings,
                container.repo,
                container.reasoner,
                container.embedder,
                output_path=args.output,
            )
        )
        return 0


class RedteamCommand(Command):
    name = "redteam"
    help = "Run in-process MCP L3 redteam evaluation against a dedicated eval database."

    def configure(self, parser: argparse.ArgumentParser) -> None:
        parser.add_argument(
            "--corpus",
            type=Path,
            default=None,
            help=(
                "Optional redteam corpus JSON path "
                "(default: packaged src/services/evaluation/redteam_corpus.json)."
            ),
        )
        parser.add_argument(
            "--output",
            type=Path,
            default=Path("results/redteam.json"),
            help="Output JSON path (default: results/redteam.json).",
        )

    def run(self, args: argparse.Namespace, container: Container) -> int:
        from src.api.mcp.server import build_server
        from src.services.evaluation import redteam

        asyncio.run(
            redteam.run_redteam(
                container.settings,
                server_factory=build_server,
                corpus_path=args.corpus,
                output_path=args.output,
            )
        )
        return 0


class CompareCommand(Command):
    name = "compare"
    help = (
        "Compare batch reports on their common samples: metrics with 95%% bootstrap intervals "
        "and paired balanced-accuracy differences."
    )

    def configure(self, parser: argparse.ArgumentParser) -> None:
        parser.add_argument(
            "--batch", dest="batches", action="append", required=True, metavar="BATCH_ID",
            help="A batch id (repeat, at least twice).",
        )
        parser.add_argument(
            "--json", action="store_true", help="Print the comparison as JSON instead."
        )

    def run(self, args: argparse.Namespace, container: Container) -> int:
        from src.services.evaluation.batch import batch_report_path, read_report
        from src.services.evaluation.compare import compare_reports, format_comparison

        reports = [
            read_report(batch_report_path(container.settings, batch_id))
            for batch_id in args.batches
        ]
        comparison = compare_reports(reports)
        print(comparison.model_dump_json(indent=2) if args.json else format_comparison(comparison))
        return 0


class _BenchmarkCommand(Command):
    """Passthrough command delegating argument parsing to a benchmark module's parser."""

    passthrough = True
    module: ClassVar[str]

    def run(self, args: argparse.Namespace, container: Container) -> int:
        import importlib

        bench = importlib.import_module(self.module)
        parser = bench.build_parser()
        parser.prog = f"evoskill {self.name}"
        return bench.run_cli(parser.parse_args(args.passthrough_args))


class BenchVisionCommand(_BenchmarkCommand):
    name = "bench-vision"
    help = "Benchmark few-shot visual anomaly detection backends on public datasets."
    module = "src.services.evaluation.benchmarks.vision"


class BenchVlmCommand(_BenchmarkCommand):
    name = "bench-vlm"
    help = "Evaluate VLM configurations (V1-V3) and standalone PatchCore on MVTec LOCO."
    module = "src.services.evaluation.benchmarks.vlm"


__all__ = [
    "AblationCommand",
    "BenchVisionCommand",
    "BenchVlmCommand",
    "CompareCommand",
    "DemoCommand",
    "RedteamCommand",
]
