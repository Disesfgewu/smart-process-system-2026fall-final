"""MCP tool ``oneshot_visual_locate``: few-shot exemplar localisation in a query image."""

from __future__ import annotations

import math
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from mcp.server.fastmcp import FastMCP

from src.api.mcp.server.common import ToolDeps, _assert_auto_executable, _parse_uuid, logger
from src.core.config import Settings, storage_path, storage_uri
from src.core.errors import ValidationError
from src.db.models.detection import Detection
from src.db.repos import Repositories
from src.schemas.common import SessionStatus
from src.schemas.inspection import LocateResult
from src.services.vision.base import draw_overlay

MAX_VISUAL_REFERENCES = 16


def _collect_reference_images(
    repo: Repositories,
    settings: Settings,
    process_type: str,
    *,
    limit: int = MAX_VISUAL_REFERENCES,
) -> tuple[Path, ...]:
    good_sessions = [
        sess
        for sess in repo.list_sessions()
        if sess.process_type == process_type and sess.status == SessionStatus.GOOD
    ]
    good_sessions.sort(key=lambda sess: (sess.created_at, str(sess.session_id)))
    return tuple(storage_path(sess.image_uri, settings) for sess in good_sessions[:limit])


def register(server: FastMCP, deps: ToolDeps) -> None:
    """Register ``oneshot_visual_locate`` on the server."""
    settings, repo, embedder = deps.settings, deps.repo, deps.embedder
    storage_root, vision_registry = deps.storage_root, deps.vision

    @server.tool()
    @deps.audited
    async def oneshot_visual_locate(
        query_uri: str,
        exemplar_id: str,
        threshold: float = 0.6,
    ) -> dict[str, Any]:
        """Locate a few-shot defect exemplar inside a query image."""
        _assert_auto_executable("oneshot_visual_locate")
        if not math.isfinite(threshold):
            raise ValidationError(f"threshold must be finite, got {threshold!r}")

        ex_uuid = _parse_uuid(exemplar_id, "exemplar_id")
        query_path = storage_path(query_uri, settings)
        exemplar = repo.get_exemplar(ex_uuid)
        exemplar_path = storage_path(exemplar.crop_uri, settings)

        canonical_query_uri = storage_uri(query_path.relative_to(storage_root).as_posix())
        session = repo.find_session_by_image_uri(canonical_query_uri)
        if session is not None:
            process_type: str | None = session.process_type
            references = _collect_reference_images(repo, settings, session.process_type)
        else:
            process_type = None
            references = ()

        backend = vision_registry.resolve(process_type)
        t0 = time.perf_counter()
        bbox, score = backend.locate(
            query_path,
            exemplar_path,
            threshold,
            references=references,
        )
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        logger.info(
            "oneshot_visual_locate asset=%s process=%s backend=%s n_refs=%d score=%.4f "
            "matched=%s elapsed_ms=%.1f",
            session.asset_code if session is not None else "untracked",
            process_type or "default",
            type(backend).__name__,
            len(references),
            score,
            bbox is not None,
            elapsed_ms,
        )
        if bbox is None:
            return LocateResult(
                bbox=None,
                score=score,
                overlay_uri=None,
                matched=False,
            ).model_dump(mode="json")

        overlay_uri: str | None = None

        if session is not None:
            det_id = uuid4()
            overlay_uri = storage_uri(f"overlays/{det_id}.png")
            overlay_path = storage_path(overlay_uri, settings)
            draw_overlay(query_path, bbox, score, overlay_path)
            try:
                visual_emb = embedder.embed_image(query_path)
                detection = Detection(
                    det_id=det_id,
                    session_id=session.session_id,
                    exemplar_id=exemplar.exemplar_id,
                    bbox=bbox,
                    score=score,
                    overlay_uri=overlay_uri,
                    created_at=datetime.now(UTC),
                )
                repo.add_detection(detection, visual_emb)
            except Exception:
                overlay_path.unlink(missing_ok=True)
                raise

        return LocateResult(
            bbox=bbox,
            score=score,
            overlay_uri=overlay_uri,
            matched=True,
        ).model_dump(mode="json")
