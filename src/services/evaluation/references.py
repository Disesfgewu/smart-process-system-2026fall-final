"""ReferenceSelector (Strategy + Registry): which good image the VLM compares a sample with.

``fixed`` shows every sample of a category the same image (the first PatchCore reference);
``nearest`` asks pgvector for the reference-pool image whose DINOv2 CLS vector is closest to
the sample's own (never the sample itself, never outside the pool). Both draw only from the
category's reference pool; the calibration set is never a reference.

``reference_id`` names what a policy shows the VLM for a category, for the calibration scope:
``fixed`` the digest of its one image, ``nearest`` a digest of the pool and embedding model.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Mapping, Sequence
from typing import Protocol

from src.core.errors import NotFoundError, ValidationError
from src.schemas.common import ReferencePolicy
from src.schemas.dataset import SampleRecord
from src.services.vision.dinov2 import DINOV2_MODEL_ID


class NeighbourStore(Protocol):
    def nearest_images(
        self,
        dataset: str,
        sample_id: str,
        model_id: str,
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

    def reference_id(self, pool: Sequence[SampleRecord], fixed: SampleRecord) -> str:
        """Digest of the embedding model and the pool's image digests (order-free)."""
        del fixed
        lines = [f"nearest:{self._model_id}", *sorted(r.sha256 for r in pool)]
        return hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()


REFERENCE_SELECTORS: dict[ReferencePolicy, Callable[[NeighbourStore], ReferenceSelector]] = {
    ReferencePolicy.FIXED: lambda _store: FixedReference(),
    ReferencePolicy.NEAREST: NearestReference,
}


__all__ = [
    "REFERENCE_SELECTORS",
    "FixedReference",
    "NearestReference",
    "NeighbourStore",
    "ReferenceSelector",
]
