"""Setup and long-running server commands: seed, mcp, api."""

from __future__ import annotations

import argparse
import asyncio
import logging
from pathlib import Path
from typing import TYPE_CHECKING

from src.cli.base import Command

if TYPE_CHECKING:
    from src.container import Container

logger = logging.getLogger(__name__)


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

        container.repo.ensure_schema()
        counts = seeder.seed(
            container.settings, container.repo, container.embedder, docs_dir=args.docs_dir
        )
        print("Seed completed:")
        for table, count in counts.items():
            print(f"  {table}: {count}")
        return 0


class McpCommand(Command):
    name = "mcp"
    help = "Run the EvoSkill FastMCP streamable-HTTP server."

    def run(self, args: argparse.Namespace, container: Container) -> int:
        import uvicorn

        from src.api.mcp.server import build_server

        settings = container.settings
        container.repo.ensure_schema()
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
        container.repo.ensure_schema()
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


__all__ = ["ApiCommand", "McpCommand", "SeedCommand"]
