"""Server assembly: build the FastMCP server and register every tool and resource module."""

from __future__ import annotations

import asyncio
from urllib.parse import urlparse

from mcp.server.fastmcp import FastMCP

from src.api.mcp.audit import make_audited_tool_boundary
from src.api.mcp.server import (
    locate,
    machine_failures,
    machine_sensors,
    publish,
    resources,
    sensor_rag,
    sop_search,
    ticket,
)
from src.api.mcp.server.common import ReferenceFinder, ToolDeps
from src.core.config import Settings
from src.core.errors import ValidationError
from src.db.repos import Repositories
from src.services.datasets.catalog import DatasetCatalog
from src.services.datasets.references import OnlineNearestReference
from src.services.embedding.base import Embedder
from src.services.vision.dinov2 import DinoV2Encoder
from src.services.vision.registry import VisionRegistry

# Registration order is the order of ``tools/list``.
_MODULES = (
    locate,
    sensor_rag,
    publish,
    ticket,
    machine_sensors,
    machine_failures,
    sop_search,
    resources,
)


def _parse_mcp_url(mcp_url: str) -> tuple[str, int, str]:
    parsed = urlparse(mcp_url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValidationError(f"Invalid mcp_url: {mcp_url!r}")
    port = parsed.port if parsed.port is not None else (443 if parsed.scheme == "https" else 80)
    path = parsed.path if parsed.path else "/mcp"
    return parsed.hostname, port, path


def build_server(
    settings: Settings,
    repo: Repositories,
    embedder: Embedder,
    vision: VisionRegistry | None = None,
    references: ReferenceFinder | None = None,
) -> FastMCP:
    """Create and configure the EvoSkill FastMCP server with injected dependencies.

    ``references`` defaults to the ``nearest`` lookup over the dataset catalog with DINOv2
    (torch loads on the first lookup of an indexed category, in this process only).
    """
    host, port, streamable_http_path = _parse_mcp_url(settings.mcp_url)
    server = FastMCP(
        name="evoskill",
        host=host,
        port=port,
        log_level=settings.log_level,
        streamable_http_path=streamable_http_path,
    )
    deps = ToolDeps(
        settings=settings,
        repo=repo,
        embedder=embedder,
        vision=vision if vision is not None else VisionRegistry(settings),
        references=(
            references
            if references is not None
            else OnlineNearestReference(
                settings, DatasetCatalog(settings, record_splits=False), repo, DinoV2Encoder()
            )
        ),
        storage_root=settings.storage_dir.resolve(),
        publish_lock=asyncio.Lock(),
        audited=make_audited_tool_boundary(server, repo, settings),
    )
    for module in _MODULES:
        module.register(server, deps)
    return server
