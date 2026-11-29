"""ObservationCache: Proxy over ``Reasoner.visual_check`` backed by the vlm_observations table.

The key is the SHA-256 of the query, reference and exemplar files the model reads (the
``none`` sentinel for an image it is not shown, e.g. no exemplar for the generic checklist), the
checklist digest, the prompt version and the answering model (provider, model name, effort).
A hit returns the stored answer without calling the model. Only parsed answers are stored:
a failed call or an unparseable reply (both None) is never cached, so it is retried later.
A reasoner without a model identity (the rule reasoner, test doubles) is never cached.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol
from uuid import uuid4

from src.db.models import NO_REFERENCE, InspectionAnswer, ObservationKey, VlmObservation
from src.schemas.inspection import SensorSummary, VisualCheckRequest, VisualCheckResult
from src.schemas.llm import ModelIdentity
from src.schemas.training import ChecklistProposalRequest
from src.services.datasets.base import sha256_file
from src.services.llm.decision import checklist_sha256
from src.services.llm.reasoner import (
    VISUAL_CHECK_PROMPT_VERSION,
    Reasoner,
    reasoner_identity,
)

logger = logging.getLogger(__name__)


class ObservationStore(Protocol):
    def get_observation(self, key: ObservationKey) -> VlmObservation | None: ...

    def put_observation(self, observation: VlmObservation) -> VlmObservation: ...


class ObservationCache:
    """Reasoner Proxy: ``visual_check`` answers from the store when the key is cached."""

    def __init__(self, inner: Reasoner, store: ObservationStore) -> None:
        self._inner = inner
        self._store = store
        self._digests: dict[tuple[Path, int, int], str] = {}

    @property
    def backend(self) -> str:
        return self._inner.backend

    @property
    def identity(self) -> ModelIdentity | None:
        return reasoner_identity(self._inner)

    def _digest(self, path: Path) -> str:
        stat = path.stat()
        memo = (path.resolve(), stat.st_mtime_ns, stat.st_size)
        digest = self._digests.get(memo)
        if digest is None:
            digest = self._digests[memo] = sha256_file(path)
        return digest

    def _optional_digest(self, path: Path | None) -> str:
        """Digest of an image the VLM is shown, or the sentinel when it is shown none."""
        return self._digest(path) if path is not None else NO_REFERENCE

    def key(self, request: VisualCheckRequest) -> ObservationKey | None:
        """The cache key of a request, or None when the answer must not be cached."""
        identity = self.identity
        if identity is None:
            return None
        try:
            return ObservationKey(
                query_sha256=self._digest(request.query_path),
                reference_sha256=self._optional_digest(request.reference_path),
                exemplar_sha256=self._optional_digest(request.exemplar_path),
                checklist_sha256=checklist_sha256(request.checklist),
                prompt_version=VISUAL_CHECK_PROMPT_VERSION,
                model=identity,
            )
        except OSError as exc:  # unreadable image: no key, the reasoner reports the problem
            logger.warning("VLM observation key unavailable: %s", exc)
            return None

    async def lookup(self, request: VisualCheckRequest) -> VisualCheckResult | None:
        """The cached answer for this request, without calling the model (None: a miss)."""
        key = await asyncio.to_thread(self.key, request)
        if key is None:
            return None
        hit = await asyncio.to_thread(self._store.get_observation, key)
        return hit.result if hit is not None else None

    async def observe(self, request: VisualCheckRequest) -> VisualCheckResult | None:
        """Call the model and cache a parsed answer (failures and unparsed replies are not)."""
        result = await self._inner.visual_check(request)
        if result is None:
            return None
        key = await asyncio.to_thread(self.key, request)
        if key is not None:
            stored = await asyncio.to_thread(
                self._store.put_observation,
                VlmObservation(
                    observation_id=uuid4(),
                    key=key,
                    result=result,
                    created_at=datetime.now(UTC),
                ),
            )
            return stored.result
        return result

    async def visual_check(self, request: VisualCheckRequest) -> VisualCheckResult | None:
        cached = await self.lookup(request)
        return cached if cached is not None else await self.observe(request)

    async def describe_defect(
        self, defect_name: str, description: str, summary: SensorSummary
    ) -> str:
        return await self._inner.describe_defect(defect_name, description, summary)

    async def compose_answer(self, answer: InspectionAnswer) -> str:
        return await self._inner.compose_answer(answer)

    async def propose_checklists(self, request: ChecklistProposalRequest) -> list[str]:
        return await self._inner.propose_checklists(request)

    async def aclose(self) -> None:
        await self._inner.aclose()


__all__ = ["ObservationCache", "ObservationStore"]
