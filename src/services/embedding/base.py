"""Embedder strategy protocol and shared vector normalization helpers."""

from __future__ import annotations

from pathlib import Path
from typing import Literal, Protocol

import numpy as np

from src.core.errors import BackendError, ValidationError
from src.schemas.common import IMAGE_DIM, TEXT_DIM

EmbedRole = Literal["query", "document"]


def _validate_role(role: str) -> EmbedRole:
    if role == "query":
        return "query"
    if role == "document":
        return "document"
    raise ValidationError(
        f"Invalid embedding role {role!r}; expected 'query' or 'document'"
    )


def _l2_normalize(vec: np.ndarray) -> list[float]:
    arr = np.asarray(vec, dtype=np.float64)
    if not np.all(np.isfinite(arr)):
        raise BackendError("Embedding vector contains non-finite values")
    norm = float(np.linalg.norm(arr))
    if norm == 0.0:
        fallback = np.zeros_like(arr)
        fallback[0] = 1.0
        return fallback.tolist()
    return (arr / norm).tolist()


class Embedder(Protocol):
    """Strategy interface for text (1536-d) and image (768-d) embeddings."""

    def embed_text(self, text: str, role: EmbedRole = "query") -> list[float]:
        """Return an L2-normalized vector of length TEXT_DIM."""
        ...

    def embed_image(self, path: Path) -> list[float]:
        """Return an L2-normalized vector of length IMAGE_DIM."""
        ...


__all__ = ["IMAGE_DIM", "TEXT_DIM", "EmbedRole", "Embedder", "_l2_normalize", "_validate_role"]
