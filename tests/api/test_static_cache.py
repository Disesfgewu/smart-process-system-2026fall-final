"""Frontend modules are always revalidated, so an updated view is never run from a stale cache."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from src.api.app import create_app
from src.services.embedding import HashEmbedder
from src.services.inspection import Harness
from src.services.llm import RuleReasoner
from tests.fakes import InMemoryRepository
from tests.helpers import make_settings


@pytest.mark.asyncio
async def test_static_frontend_files_ask_the_browser_to_revalidate(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    repo = InMemoryRepository()
    harness = Harness(settings, repo, RuleReasoner(), HashEmbedder())
    app = create_app(settings, repo, harness)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        first = await client.get("/static/js/views/EvidenceCanvasView.js")
        assert first.status_code == 200
        assert first.headers["cache-control"] == "no-cache"
        again = await client.get(
            "/static/js/views/EvidenceCanvasView.js",
            headers={"If-None-Match": first.headers["etag"]},
        )
        assert again.status_code == 304
