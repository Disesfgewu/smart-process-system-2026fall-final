"""Factory registry resolving the configured Embedder strategy."""

from __future__ import annotations

from collections.abc import Callable

from src.core.config import Settings, get_settings
from src.core.errors import ValidationError
from src.services.embedding.base import Embedder
from src.services.embedding.hash import HashEmbedder
from src.services.embedding.openai import OpenAIEmbedder


def _build_hash_embedder(_settings: Settings) -> Embedder:
    return HashEmbedder()


def _build_openai_embedder(settings: Settings) -> Embedder:
    if not settings.embedding_api_key:
        raise ValidationError(
            "EVOSKILL_EMBEDDING_API_KEY is required when EVOSKILL_EMBEDDER=openai"
        )
    return OpenAIEmbedder(
        api_key=settings.embedding_api_key,
        base_url=settings.embedding_url,
        model=settings.embedding_model,
        query_type=settings.embedding_query_type,
        document_type=settings.embedding_document_type,
    )


_EMBEDDER_FACTORIES: dict[str, Callable[[Settings], Embedder]] = {
    "hash": _build_hash_embedder,
    "openai": _build_openai_embedder,
}


def get_embedder(settings: Settings | None = None) -> Embedder:
    """Return an Embedder implementation configured by Settings."""
    cfg = settings if settings is not None else get_settings()
    factory = _EMBEDDER_FACTORIES.get(cfg.embedder)
    if factory is None:
        raise ValidationError(f"Unknown embedder strategy: {cfg.embedder!r}")
    return factory(cfg)
