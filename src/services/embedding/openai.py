"""OpenAI-compatible /embeddings API Embedder implementation."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from pathlib import Path

import httpx
import numpy as np

from src.core.errors import BackendError, ValidationError
from src.services.embedding.base import (
    TEXT_DIM,
    EmbedRole,
    _l2_normalize,
    _validate_role,
)
from src.services.embedding.hash import HashEmbedder

logger = logging.getLogger(__name__)

RETRYABLE_HTTP_STATUS_CODES: frozenset[int] = frozenset({429, 500, 502, 503, 504})
DEFAULT_EMBEDDING_MAX_ATTEMPTS = 4
DEFAULT_EMBEDDING_BACKOFF_BASE_S = 0.5


def _normalize_input_type(value: str | None) -> str | None:
    if value is None:
        return None
    stripped = value.strip()
    return stripped or None


def _is_retryable_http_error(exc: httpx.HTTPError) -> bool:
    return isinstance(exc, httpx.TransportError) and not isinstance(
        exc, httpx.UnsupportedProtocol
    )


class OpenAIEmbedder:
    """OpenAI-compatible /embeddings text embedder with HashEmbedder fallback for images."""

    def __init__(
        self,
        api_key: str,
        base_url: str = "https://api.openai.com/v1",
        model: str = "text-embedding-3-small",
        client: httpx.Client | None = None,
        timeout: float = 30.0,
        query_type: str | None = None,
        document_type: str | None = None,
        max_attempts: int = DEFAULT_EMBEDDING_MAX_ATTEMPTS,
        backoff_base_s: float = DEFAULT_EMBEDDING_BACKOFF_BASE_S,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if not api_key:
            raise ValidationError("OpenAIEmbedder requires a non-empty api_key")
        if max_attempts < 1:
            raise ValidationError(f"max_attempts must be >= 1, got {max_attempts}")
        if backoff_base_s < 0:
            raise ValidationError(f"backoff_base_s must be >= 0, got {backoff_base_s}")
        base = base_url.rstrip("/")
        self._endpoint = base if base.endswith("/embeddings") else f"{base}/embeddings"
        self._api_key = api_key
        self._model = model
        self._client = client
        self._timeout = timeout
        self._max_attempts = max_attempts
        self._backoff_base_s = backoff_base_s
        self._sleep = sleep
        self._input_types: dict[EmbedRole, str | None] = {
            "query": _normalize_input_type(query_type),
            "document": _normalize_input_type(document_type),
        }
        self._image_embedder = HashEmbedder()

    def _post_with_retry(
        self,
        headers: dict[str, str],
        payload: dict[str, object],
    ) -> httpx.Response:
        for attempt in range(1, self._max_attempts + 1):
            try:
                if self._client is not None:
                    response = self._client.post(self._endpoint, headers=headers, json=payload)
                else:
                    with httpx.Client(timeout=self._timeout) as client:
                        response = client.post(self._endpoint, headers=headers, json=payload)
            except httpx.HTTPError as exc:
                if _is_retryable_http_error(exc) and attempt < self._max_attempts:
                    delay = self._backoff_base_s * (2 ** (attempt - 1))
                    logger.warning(
                        "Embedding HTTP request failed (attempt %d/%d): %s; retrying in %.2fs",
                        attempt,
                        self._max_attempts,
                        exc,
                        delay,
                    )
                    self._sleep(delay)
                    continue
                logger.error(
                    "Embedding HTTP request failed after %d attempt(s): %s",
                    attempt,
                    exc,
                )
                raise BackendError(f"Embedding API request failed: {exc}") from exc

            if response.status_code in RETRYABLE_HTTP_STATUS_CODES:
                if attempt < self._max_attempts:
                    delay = self._backoff_base_s * (2 ** (attempt - 1))
                    logger.warning(
                        "Embedding API returned HTTP %d (attempt %d/%d); retrying in %.2fs",
                        response.status_code,
                        attempt,
                        self._max_attempts,
                        delay,
                    )
                    self._sleep(delay)
                    continue
                logger.error(
                    "Embedding API returned HTTP %d after %d attempt(s)",
                    response.status_code,
                    attempt,
                )
                raise BackendError(
                    f"Embedding API returned HTTP {response.status_code}: {response.text}"
                )

            if response.status_code < 200 or response.status_code >= 300:
                raise BackendError(
                    f"Embedding API returned HTTP {response.status_code}: {response.text}"
                )

            return response

        raise AssertionError("Unreachable: retry loop must return or raise")

    def embed_text(self, text: str, role: EmbedRole = "query") -> list[float]:
        validated_role = _validate_role(role)
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }
        payload: dict[str, object] = {
            "model": self._model,
            "input": text,
            "dimensions": TEXT_DIM,
        }
        input_type = self._input_types[validated_role]
        if input_type is not None:
            payload["input_type"] = input_type

        response = self._post_with_retry(headers, payload)

        try:
            body = response.json()
            raw = body["data"][0]["embedding"]
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise BackendError(f"Malformed embedding API response: {exc}") from exc

        if not isinstance(raw, list) or len(raw) != TEXT_DIM:
            actual = len(raw) if isinstance(raw, list) else type(raw).__name__
            raise BackendError(
                f"Embedding dimension mismatch: expected {TEXT_DIM}, got {actual}"
            )

        if not all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in raw):
            raise BackendError(
                "Embedding vector must be a 1-D list of numeric values"
            )

        vec = np.asarray(raw, dtype=np.float64)
        if vec.shape != (TEXT_DIM,):
            raise BackendError(
                f"Embedding shape mismatch: expected ({TEXT_DIM},), got {vec.shape}"
            )

        return _l2_normalize(vec)

    def embed_image(self, path: Path) -> list[float]:
        return self._image_embedder.embed_image(path)
