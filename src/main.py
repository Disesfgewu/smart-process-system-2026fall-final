"""EvoSkill-MCP entry point: Command-pattern subcommand registry.

Every command imports its runtime dependencies inside ``run`` so ``evoskill mcp`` and
``evoskill seed`` never import src.services.llm / src.services.inspection / src.api.app /
src.services.evaluation (which pull in disesfgewuAgent -> faiss). Loading faiss alongside
torch (PatchCoreBackend in ``evoskill mcp``) triggers an OpenMP runtime conflict
(SIGSEGV / exit 139).
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from abc import ABC, abstractmethod
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING, ClassVar

from src.core.config import get_settings
from src.core.container import Container
from src.core.errors import EvoSkillError
from src.core.logging import setup_logging

if TYPE_CHECKING:
    from src.schemas.batch import BatchReport, BatchSpec

logger = logging.getLogger(__name__)


class Command(ABC):
    """One `evoskill` subcommand: its name, help text, arguments, and behaviour."""

    name: ClassVar[str]
    help: ClassVar[str]
    # Passthrough commands own a full argparse parser; main hands them the raw arguments.
    passthrough: ClassVar[bool] = False

    def configure(self, parser: argparse.ArgumentParser) -> None:
        """Attach subcommand-specific arguments (none by default)."""
        return None

    @abstractmethod
    def run(self, args: argparse.Namespace, container: Container) -> int:
        """Execute the subcommand and return its process exit code."""


COMMANDS: dict[str, Command] = {}


def register[C: type[Command]](cls: C) -> C:
    """Class decorator adding a Command to the registry under its name."""
    COMMANDS[cls.name] = cls()
    return cls


@register
class SeedCommand(Command):
    name = "seed"
    help = "Seed PostgreSQL and storage with public datasets, docs, and base skill."

    def configure(self, parser: argparse.ArgumentParser) -> None:
        parser.add_argument(
            "--docs-dir",
            type=Path,
            default=None,
            help="Optional directory of .pdf/.txt documents to ingest instead of storage/docs.",
        )

    def run(self, args: argparse.Namespace, container: Container) -> int:
        from src.services.seeding import seeder

        counts = seeder.seed(
            container.settings, container.repo, container.embedder, docs_dir=args.docs_dir
        )
        print("Seed completed:")
        for table, count in counts.items():
            print(f"  {table}: {count}")
        return 0


@register
class McpCommand(Command):
    name = "mcp"
    help = "Run the EvoSkill FastMCP streamable-HTTP server."

    def run(self, args: argparse.Namespace, container: Container) -> int:
        import uvicorn

        from src.api.mcp.server import build_server

        settings = container.settings
        server = build_server(
            settings, container.repo, container.embedder, vision=container.vision_registry
        )
        logger.info("Starting EvoSkill MCP server at %s", settings.mcp_url)
        uvicorn.run(
            server.streamable_http_app(),
            host=server.settings.host,
            port=server.settings.port,
            log_config=None,
        )
        return 0


@register
class ApiCommand(Command):
    name = "api"
    help = "Run the EvoSkill FastAPI/SSE backend and web UI."

    def configure(self, parser: argparse.ArgumentParser) -> None:
        parser.add_argument(
            "--host",
            type=str,
            default="127.0.0.1",
            help="Bind host address (default: 127.0.0.1).",
        )
        parser.add_argument(
            "--port",
            type=int,
            default=8791,
            help="Bind TCP port (default: 8791).",
        )

    def run(self, args: argparse.Namespace, container: Container) -> int:
        import uvicorn

        from src.api.app import create_app
        from src.services.inspection.harness import Harness

        settings = container.settings
        reasoner = container.reasoner  # one SwitchableReasoner shared by harness and /api/llm
        harness = Harness(settings, container.repo, reasoner, container.embedder)
        app = create_app(
            settings,
            container.repo,
            harness,
            reasoner=reasoner,
            provider_registry=container.provider_registry if settings.reasoner == "llm" else None,
        )
        try:
            uvicorn.run(app, host=args.host, port=args.port, log_config=None)
        finally:
            asyncio.run(container.aclose())
        return 0


@register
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


@register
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


@register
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
    "max_vlm_calls",
    "concurrency",
)


@register
class BatchCommand(Command):
    name = "batch"
    help = "Batch-test a dataset subset: PatchCore, VLM + checklist, or PatchCore + VLM."

    def configure(self, parser: argparse.ArgumentParser) -> None:
        from src.schemas.common import AnomalyKind, BatchStrategy, SampleLabel, SampleSplit

        parser.add_argument("--dataset", help="Catalog dataset name (default: mvtec-loco).")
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
        parser.add_argument(
            "--max-vlm-calls", type=int, help="VLM call budget; the rest stay unscored."
        )
        parser.add_argument("--concurrency", type=int, help="Parallel VLM calls (default: 1).")
        parser.add_argument(
            "--spec-file", type=Path, help="BatchSpec JSON; explicit flags override its fields."
        )
        parser.add_argument("--events-file", type=Path, help="Append progress events as JSONL.")
        parser.add_argument("--batch-id", help="Batch id (default: generated).")

    @staticmethod
    def _spec(args: argparse.Namespace) -> BatchSpec:
        import json

        import pydantic

        from src.core.errors import ValidationError
        from src.schemas.batch import BatchSpec

        data: dict[str, object] = {}
        if args.spec_file is not None:
            try:
                loaded = json.loads(args.spec_file.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                raise ValidationError(f"Cannot read --spec-file {args.spec_file}: {exc}") from exc
            if not isinstance(loaded, dict):
                raise ValidationError("--spec-file must hold a JSON object")
            data.update(loaded)
        for flag in _BATCH_SPEC_FLAGS:
            value = getattr(args, flag)
            if value is not None:
                data[flag] = value
        try:
            return BatchSpec.model_validate(data)
        except pydantic.ValidationError as exc:
            raise ValidationError(f"Invalid batch spec: {exc}") from exc

    def run(self, args: argparse.Namespace, container: Container) -> int:
        import signal

        from src.schemas.common import BatchStatus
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
        resolved = resolve_batch(spec, catalog, container.repo, settings)
        # The VLM phase always uses the LLM reasoner (Reasoner.visual_check, the online path).
        vlm = Container(settings.model_copy(update={"reasoner": "llm"}))
        runner = BatchRunner(
            settings,
            catalog,
            resolved,
            patchcore_factory=lambda: container.vision_registry.get("patchcore"),
            reasoner_factory=lambda: vlm.reasoner,
            batch_id=args.batch_id,
            emit=JsonlEventWriter(args.events_file) if args.events_file else None,
        )

        async def _main() -> BatchReport:
            loop = asyncio.get_running_loop()
            task = asyncio.current_task()
            assert task is not None
            for sig in (signal.SIGTERM, signal.SIGINT):
                loop.add_signal_handler(sig, task.cancel)
            try:
                return await runner.run()
            finally:
                for sig in (signal.SIGTERM, signal.SIGINT):
                    loop.remove_signal_handler(sig)
                await vlm.aclose()
                await container.aclose()

        report = asyncio.run(_main())
        print(format_batch_summary(report, runner.report_path))
        exit_codes = {BatchStatus.COMPLETED: 0, BatchStatus.CANCELLED: 130}
        return exit_codes.get(report.status, 1)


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


@register
class BenchVisionCommand(_BenchmarkCommand):
    name = "bench-vision"
    help = "Benchmark few-shot visual anomaly detection backends on public datasets."
    module = "src.services.evaluation.benchmarks.vision"


@register
class BenchVlmCommand(_BenchmarkCommand):
    name = "bench-vlm"
    help = "Evaluate VLM configurations (V1-V3) and standalone PatchCore on MVTec LOCO."
    module = "src.services.evaluation.benchmarks.vlm"


def build_parser() -> argparse.ArgumentParser:
    """Create the top-level evoskill argument parser from the command registry."""
    parser = argparse.ArgumentParser(
        prog="evoskill",
        description="EvoSkill-MCP command-line interface.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    for command in COMMANDS.values():
        sub = subparsers.add_parser(
            command.name, help=command.help, add_help=not command.passthrough
        )
        command.configure(sub)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Entry point for `evoskill`: parse arguments and dispatch to the selected Command."""
    parser = build_parser()
    args, extras = parser.parse_known_args(list(argv) if argv is not None else None)
    command = COMMANDS[args.command]
    if extras and not command.passthrough:
        parser.error(f"unrecognized arguments: {' '.join(extras)}")
    args.passthrough_args = extras
    try:
        settings = get_settings()
        setup_logging(settings, command.name)
        return command.run(args, Container(settings))
    except EvoSkillError as exc:
        print(f"Error ({type(exc).__name__}): {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
