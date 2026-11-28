"""Embedding protocol, offline/API implementations, and factory."""

from __future__ import annotations

import hashlib
import logging
import re
import time
from collections.abc import Callable
from pathlib import Path
from typing import Literal, Protocol

import httpx
import numpy as np
from PIL import Image, UnidentifiedImageError

from evoskill.config import Settings, get_settings
from evoskill.errors import BackendError, NotFoundError, ValidationError

logger = logging.getLogger(__name__)

TEXT_DIM = 1536
IMAGE_DIM = 768
RETRYABLE_HTTP_STATUS_CODES: frozenset[int] = frozenset({429, 500, 502, 503, 504})
DEFAULT_EMBEDDING_MAX_ATTEMPTS = 4
DEFAULT_EMBEDDING_BACKOFF_BASE_S = 0.5

EmbedRole = Literal["query", "document"]

_ASCII_WORD_RE = re.compile(r"[a-z0-9]+")
_CJK_CHAR_RE = re.compile(r"[\u4e00-\u9fff]")


def _validate_role(role: str) -> EmbedRole:
    if role == "query":
        return "query"
    if role == "document":
        return "document"
    raise ValidationError(
        f"Invalid embedding role {role!r}; expected 'query' or 'document'"
    )


def _normalize_input_type(value: str | None) -> str | None:
    if value is None:
        return None
    stripped = value.strip()
    return stripped or None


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


def _hash_bucket(feature: str, dim: int) -> tuple[int, float]:
    digest = hashlib.blake2b(feature.encode("utf-8"), digest_size=8).digest()
    raw = int.from_bytes(digest, "little")
    idx = (raw >> 1) % dim
    sign = 1.0 if (raw & 1) else -1.0
    return idx, sign


class Embedder(Protocol):
    """Strategy interface for text (1536-d) and image (768-d) embeddings."""

    def embed_text(self, text: str, role: EmbedRole = "query") -> list[float]:
        """Return an L2-normalized vector of length TEXT_DIM."""
        ...

    def embed_image(self, path: Path) -> list[float]:
        """Return an L2-normalized vector of length IMAGE_DIM."""
        ...


class HashEmbedder:
    """Deterministic, offline embedder using signed feature hashing and 16x16 RGB thumbnails."""

    def embed_text(self, text: str, role: EmbedRole = "query") -> list[float]:
        _validate_role(role)
        normalized = " ".join(text.lower().split())
        vec = np.zeros(TEXT_DIM, dtype=np.float64)

        for token in _ASCII_WORD_RE.findall(normalized):
            idx, sign = _hash_bucket(f"w:{token}", TEXT_DIM)
            vec[idx] += sign * 2.0

        cjk_chars = _CJK_CHAR_RE.findall(normalized)
        for ch in cjk_chars:
            idx, sign = _hash_bucket(f"c1:{ch}", TEXT_DIM)
            vec[idx] += sign * 2.0
        for i in range(len(cjk_chars) - 1):
            idx, sign = _hash_bucket(f"c2:{cjk_chars[i]}{cjk_chars[i + 1]}", TEXT_DIM)
            vec[idx] += sign * 2.0

        if len(normalized) >= 3:
            for i in range(len(normalized) - 2):
                gram = normalized[i : i + 3]
                idx, sign = _hash_bucket(f"g3:{gram}", TEXT_DIM)
                vec[idx] += sign * 1.0
        elif normalized:
            idx, sign = _hash_bucket(f"raw:{normalized}", TEXT_DIM)
            vec[idx] += sign * 1.0

        return _l2_normalize(vec)

    def embed_image(self, path: Path) -> list[float]:
        image_path = Path(path)
        if not image_path.exists():
            raise NotFoundError(f"Image file not found: {image_path}")
        try:
            with Image.open(image_path) as img:
                thumb = img.convert("RGB").resize((16, 16), Image.Resampling.BILINEAR)
                arr = np.asarray(thumb, dtype=np.float64).reshape(-1) / 255.0
        except (OSError, UnidentifiedImageError, ValueError) as exc:
            raise ValidationError(f"Failed to read image {image_path}: {exc}") from exc

        if arr.shape[0] != IMAGE_DIM:
            raise BackendError(f"Unexpected image embedding dimension: {arr.shape[0]}")
        return _l2_normalize(arr)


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
