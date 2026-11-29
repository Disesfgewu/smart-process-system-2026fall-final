"""ReferenceSelector (Strategy + Registry): which good image the VLM compares a sample with.

``fixed`` shows every sample of a category the same image (the first PatchCore reference);
``nearest`` asks pgvector for the reference-pool image whose DINOv2 CLS vector is closest to
the sample's own (never the sample itself, never outside the pool). Both draw only from the
category's reference pool; the calibration set is never a reference.

``reference_id`` names what a policy shows the VLM for a category, for the calibration scope:
``fixed`` the digest of its one image, ``nearest`` a digest of the pool and embedding model.

``OnlineNearestReference`` is ``nearest`` for an online session: the locate tool (MCP process)
embeds the session image and picks from the reference pool of the category its process maps
to, naming the pool exactly as a batch does, so the re-check finds the batch's calibration.
"""

from __future__ import annotations

import hashlib
import logging
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Protocol

from src.core.config import Settings, storage_uri
from src.core.errors import NotFoundError, ValidationError
from src.schemas.common import ReferencePolicy, TrainRole
from src.schemas.dataset import SampleRecord
from src.schemas.inspection import ReferenceMatch
from src.services.datasets.base import ImageVariant, sha256_file
from src.services.datasets.catalog import DatasetCatalog
from src.services.datasets.embeddings import EmbeddingStore, ImageEncoder
from src.services.datasets.process_map import DatasetCategory
from src.services.vision.dinov2 import DINOV2_MODEL_ID

logger = logging.getLogger(__name__)


class NeighbourStore(Protocol):
    def nearest_images(
        self,
        dataset: str,
        sample_id: str,
        model_id: str,
        candidates: Sequence[str],
        k: int = 1,
    ) -> list[tuple[str, float]]: ...

    def nearest_images_to_vector(
        self,
        dataset: str,
        model_id: str,
        vector: Sequence[float],
        candidates: Sequence[str],
        k: int = 1,
    ) -> list[tuple[str, float]]: ...


class ReferenceSelector(Protocol):
    policy: ReferencePolicy

    def select(
        self,
        samples: Sequence[SampleRecord],
        pools: Mapping[str, Sequence[SampleRecord]],
        fixed: Mapping[str, SampleRecord],
    ) -> dict[str, SampleRecord]:
        """sample_id -> the reference shown to the VLM for that sample."""
        ...

    def reference_id(self, pool: Sequence[SampleRecord], fixed: SampleRecord) -> str:
        """Identity of the reference images one category's samples are shown (scope key)."""
        ...


class FixedReference:
    policy = ReferencePolicy.FIXED

    def select(
        self,
        samples: Sequence[SampleRecord],
        pools: Mapping[str, Sequence[SampleRecord]],
        fixed: Mapping[str, SampleRecord],
    ) -> dict[str, SampleRecord]:
        del pools
        return {s.sample_id: fixed[s.category] for s in samples}

    def reference_id(self, pool: Sequence[SampleRecord], fixed: SampleRecord) -> str:
        del pool
        return fixed.sha256


class NearestReference:
    policy = ReferencePolicy.NEAREST

    def __init__(self, store: NeighbourStore, model_id: str = DINOV2_MODEL_ID) -> None:
        self._store = store
        self._model_id = model_id

    def select(
        self,
        samples: Sequence[SampleRecord],
        pools: Mapping[str, Sequence[SampleRecord]],
        fixed: Mapping[str, SampleRecord],
    ) -> dict[str, SampleRecord]:
        del fixed
        chosen: dict[str, SampleRecord] = {}
        for sample in samples:
            pool = {
                r.sample_id: r for r in pools[sample.category] if r.sample_id != sample.sample_id
            }
            try:
                hits = self._store.nearest_images(
                    sample.dataset, sample.sample_id, self._model_id, sorted(pool), k=1
                )
            except NotFoundError as exc:
                raise ValidationError(str(exc)) from exc
            if not hits or hits[0][0] not in pool:
                raise ValidationError(
                    f"No indexed reference-pool image for {sample.sample_id}; run "
                    f"`evoskill index-images --dataset {sample.dataset} "
                    f"--category {sample.category}`"
                )
            chosen[sample.sample_id] = pool[hits[0][0]]
        return chosen

    def nearest_to_vector(
        self, dataset: str, vector: Sequence[float], pool: Sequence[SampleRecord]
    ) -> tuple[SampleRecord, float] | None:
        """The pool image closest to an image that is not indexed (an online query)."""
        by_id = {r.sample_id: r for r in pool}
        hits = self._store.nearest_images_to_vector(
            dataset, self._model_id, vector, sorted(by_id), k=1
        )
        if not hits or hits[0][0] not in by_id:
            return None
        return by_id[hits[0][0]], hits[0][1]

    def pool_id(self, pool: Sequence[SampleRecord]) -> str:
        """Digest of the embedding model and the pool's image digests (order-free)."""
        lines = [f"nearest:{self._model_id}", *sorted(r.sha256 for r in pool)]
        return hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()

    def reference_id(self, pool: Sequence[SampleRecord], fixed: SampleRecord) -> str:
        del fixed
        return self.pool_id(pool)


class OnlineReferenceStore(NeighbourStore, EmbeddingStore, Protocol):
    """What the online lookup reads: the pool's index state and its nearest neighbours."""


class OnlineNearestReference:
    """The ``nearest`` reference of a session image, or None when its process maps to no
    catalogued category or that category's reference pool is not fully indexed yet."""

    def __init__(
        self,
        settings: Settings,
        catalog: DatasetCatalog,
        store: OnlineReferenceStore,
        encoder: ImageEncoder,
    ) -> None:
        self._storage_root = settings.storage_dir.resolve()
        self._catalog = catalog
        self._store = store
        self._encoder = encoder
        self._nearest = NearestReference(store, encoder.model_id)

    def _indexed_pool(
        self, process_type: str
    ) -> tuple[DatasetCategory, tuple[SampleRecord, ...]] | None:
        """The mapped category and its reference pool, when every pool image is indexed."""
        target = self._catalog.category_of(process_type)
        if target is None:
            return None
        pool = self._catalog.train_good(target.dataset, target.category, TrainRole.REFERENCE)
        if not pool:
            return None
        indexed = {
            e.sample_id: e.sha256
            for e in self._store.list_image_embeddings(target.dataset, self._encoder.model_id)
        }
        if any(indexed.get(r.sample_id) != r.sha256 for r in pool):
            logger.info(
                "Reference pool %s/%s is not fully indexed; run `evoskill index-images`",
                target.dataset,
                target.category,
            )
            return None
        return target, pool

    def find(self, process_type: str, query_path: Path) -> ReferenceMatch | None:
        """The pool image closest to ``query_path`` (never one with the same content)."""
        found = self._indexed_pool(process_type)
        if found is None:
            return None
        target, pool = found
        query_sha = sha256_file(query_path)
        candidates = [r for r in pool if r.sha256 != query_sha]
        hit = self._nearest.nearest_to_vector(
            target.dataset, self._encoder.embed(query_path), candidates
        )
        if hit is None:
            return None
        record, similarity = hit
        path = self._catalog.image_path(target.dataset, record.sample_id, ImageVariant.ORIGINAL)
        return ReferenceMatch(
            dataset=target.dataset,
            category=target.category,
            sample_id=record.sample_id,
            image_uri=storage_uri(path.resolve().relative_to(self._storage_root).as_posix()),
            reference_id=self._nearest.pool_id(pool),
            similarity=similarity,
        )


REFERENCE_SELECTORS: dict[ReferencePolicy, Callable[[NeighbourStore], ReferenceSelector]] = {
    ReferencePolicy.FIXED: lambda _store: FixedReference(),
    ReferencePolicy.NEAREST: NearestReference,
}


__all__ = [
    "REFERENCE_SELECTORS",
    "FixedReference",
    "NearestReference",
    "NeighbourStore",
    "OnlineNearestReference",
    "OnlineReferenceStore",
    "ReferenceSelector",
]
