"""EvoSkill-MCP entry point: Command-pattern subcommand registry.

The commands live in ``src/cli/`` (one module per group); this module only registers them and
dispatches. Every command imports its runtime dependencies inside ``run`` so ``evoskill mcp``
and ``evoskill seed`` never import src.services.llm / src.services.inspection / src.api.app /
src.services.evaluation (which pull in disesfgewuAgent -> faiss). Loading faiss alongside
torch (PatchCoreBackend in ``evoskill mcp``) triggers an OpenMP runtime conflict
(SIGSEGV / exit 139).
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence

from src.cli.assistant_eval import AssistantEvalCommand
from src.cli.base import Command
from src.cli.datasets import FetchDatasetCommand, IndexImagesCommand
from src.cli.evaluation import (
    AblationCommand,
    BenchVisionCommand,
    BenchVlmCommand,
    CompareCommand,
    DemoCommand,
    RedteamCommand,
)
from src.cli.jobs import BatchCommand, CalibrateCommand
from src.cli.servers import ApiCommand, McpCommand, SeedCommand
from src.cli.training import TrainPromptCommand
from src.container import Container
from src.core.config import get_settings
from src.core.errors import EvoSkillError
from src.core.logging import setup_logging

# The registry, in `evoskill --help` order.
COMMANDS: dict[str, Command] = {
    command.name: command
    for command in (
        SeedCommand(),
        McpCommand(),
        ApiCommand(),
        DemoCommand(),
        AblationCommand(),
        RedteamCommand(),
        FetchDatasetCommand(),
        IndexImagesCommand(),
        BatchCommand(),
        CalibrateCommand(),
        TrainPromptCommand(),
        CompareCommand(),
        BenchVisionCommand(),
        BenchVlmCommand(),
        AssistantEvalCommand(),
    )
}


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


__all__ = [
    "COMMANDS",
    "BatchCommand",
    "CalibrateCommand",
    "Command",
    "TrainPromptCommand",
    "build_parser",
    "main",
]


if __name__ == "__main__":
    raise SystemExit(main())
