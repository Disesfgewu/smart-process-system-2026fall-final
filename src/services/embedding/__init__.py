"""Embedding service package: protocol, HashEmbedder, OpenAIEmbedder, and factory."""

from src.services.embedding.base import IMAGE_DIM, TEXT_DIM, Embedder, EmbedRole
from src.services.embedding.factory import get_embedder
from src.services.embedding.hash import HashEmbedder
from src.services.embedding.openai import (
    DEFAULT_EMBEDDING_BACKOFF_BASE_S,
    DEFAULT_EMBEDDING_MAX_ATTEMPTS,
    RETRYABLE_HTTP_STATUS_CODES,
    OpenAIEmbedder,
)

__all__ = [
    "DEFAULT_EMBEDDING_BACKOFF_BASE_S",
    "DEFAULT_EMBEDDING_MAX_ATTEMPTS",
    "IMAGE_DIM",
    "RETRYABLE_HTTP_STATUS_CODES",
    "TEXT_DIM",
    "EmbedRole",
    "Embedder",
    "HashEmbedder",
    "OpenAIEmbedder",
    "get_embedder",
]
