"""MCP tool ``search_sop``: hybrid vector + keyword search over the SOP documents only."""

from __future__ import annotations

from typing import Any

from mcp.server.fastmcp import FastMCP

from src.api.mcp.server.common import ToolDeps, _assert_auto_executable
from src.core.errors import ValidationError
from src.schemas.machine import SopHit, SopSearchResult
from src.services.seeding.sop import SOP_TITLE_PREFIX, section_of

MAX_SOP_TOP_K = 10


def register(server: FastMCP, deps: ToolDeps) -> None:
    """Register ``search_sop`` on the server."""
    repo, embedder = deps.repo, deps.embedder

    @server.tool()
    @deps.audited
    async def search_sop(query: str, top_k: int = 3) -> dict[str, Any]:
        """Search the maintenance SOPs (one per AI4I failure mode: TWF, HDF, PWF, OSF, RNF).

        Args:
            query: what to look up, in Chinese or English, e.g. "散熱失效 處置步驟" or
                "HDF inspection steps". Must not be empty.
            top_k: number of passages to return, 1-10 (default 3).
        Returns hits with doc_title, section, page_no (section number), text and similarity
        (cosine, higher is closer), best first.
        """
        _assert_auto_executable("search_sop")
        clean_query = query.strip()
        if not clean_query:
            raise ValidationError("query must not be empty", field="query")
        if not 1 <= top_k <= MAX_SOP_TOP_K:
            raise ValidationError(
                f"top_k must be between 1 and {MAX_SOP_TOP_K}, got {top_k}", field="top_k"
            )
        query_emb = embedder.embed_text(clean_query, role="query")
        hits = repo.search_chunks(
            query_emb, top_k=top_k, query_text=clean_query, title_prefix=SOP_TITLE_PREFIX
        )
        result = SopSearchResult(
            query=clean_query,
            hits=[
                SopHit(
                    doc_title=hit.chunk.doc_title,
                    section=section_of(hit.chunk.content_text),
                    page_no=hit.chunk.page_no,
                    text=hit.chunk.content_text,
                    similarity=round(hit.similarity, 4),
                )
                for hit in hits
            ],
        )
        return result.model_dump(mode="json")
