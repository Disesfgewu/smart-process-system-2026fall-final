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
from typing import ClassVar

from src.core.config import get_settings
from src.core.container import Container
from src.core.errors import EvoSkillError
from src.core.logging import setup_logging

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

        harness = Harness(
            container.settings, container.repo, container.reasoner, container.embedder
        )
        app = create_app(container.settings, container.repo, harness)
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
