"""Index catalog images into image_embeddings (DINOv2 CLS vectors) for nearest-reference lookup.

Idempotent: an image already indexed by the same model with the same content hash is skipped;
a changed image is re-embedded and upserted.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol

from src.db.models import ImageEmbedding
from src.services.datasets.base import ImageVariant
from src.services.datasets.catalog import DatasetCatalog

logger = logging.getLogger(__name__)

UPSERT_CHUNK = 32


class ImageEncoder(Protocol):
    model_id: str

    def embed(self, path: Path) -> list[float]: ...


class EmbeddingStore(Protocol):
    def list_image_embeddings(self, dataset: str, model_id: str) -> list[ImageEmbedding]: ...

    def upsert_image_embeddings(
        self, rows: Sequence[tuple[ImageEmbedding, Sequence[float]]]
    ) -> None: ...


@dataclass(frozen=True)
class IndexSummary:
    dataset: str
    category: str | None
    model_id: str
    total: int
    embedded: int
    unchanged: int


def index_images(
    catalog: DatasetCatalog,
    store: EmbeddingStore,
    encoder: ImageEncoder,
    dataset: str,
    category: str | None = None,
    *,
    on_progress: Callable[[int, int], None] | None = None,
) -> IndexSummary:
    """Embed every image of the dataset (or one category) that is not indexed yet."""
    records = [r for r in catalog.records(dataset) if category is None or r.category == category]
    known = {e.sample_id: e.sha256 for e in store.list_image_embeddings(dataset, encoder.model_id)}
    todo = [r for r in records if known.get(r.sample_id) != r.sha256]
    batch: list[tuple[ImageEmbedding, Sequence[float]]] = []
    for done, record in enumerate(todo, start=1):
        path = catalog.image_path(dataset, record.sample_id, ImageVariant.ORIGINAL)
        entity = ImageEmbedding(
            dataset=dataset,
            sample_id=record.sample_id,
            model_id=encoder.model_id,
            sha256=record.sha256,
            created_at=datetime.now(UTC),
        )
        batch.append((entity, encoder.embed(path)))
        if len(batch) >= UPSERT_CHUNK:
            store.upsert_image_embeddings(batch)
            batch = []
        if on_progress is not None:
            on_progress(done, len(todo))
    store.upsert_image_embeddings(batch)
    summary = IndexSummary(
        dataset=dataset,
        category=category,
        model_id=encoder.model_id,
        total=len(records),
        embedded=len(todo),
        unchanged=len(records) - len(todo),
    )
    logger.info("Indexed images: %s", summary)
    return summary


__all__ = ["EmbeddingStore", "ImageEncoder", "IndexSummary", "index_images"]
