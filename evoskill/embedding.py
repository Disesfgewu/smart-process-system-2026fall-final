"""Embedding protocol, offline/API implementations, and factory."""

from __future__ import annotations

import hashlib
import logging
import re
from collections.abc import Callable
from pathlib import Path
from typing import Protocol

import httpx
import numpy as np
from PIL import Image, UnidentifiedImageError

from evoskill.config import Settings, get_settings
from evoskill.errors import BackendError, NotFoundError, ValidationError

logger = logging.getLogger(__name__)

TEXT_DIM = 1536
IMAGE_DIM = 768

_ASCII_WORD_RE = re.compile(r"[a-z0-9]+")
_CJK_CHAR_RE = re.compile(r"[\u4e00-\u9fff]")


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

    def embed_text(self, text: str) -> list[float]:
        """Return an L2-normalized vector of length TEXT_DIM."""
        ...

    def embed_image(self, path: Path) -> list[float]:
        """Return an L2-normalized vector of length IMAGE_DIM."""
        ...


class HashEmbedder:
    """Deterministic, offline embedder using signed feature hashing and 16x16 RGB thumbnails."""

    def embed_text(self, text: str) -> list[float]:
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


class OpenAIEmbedder:
    """OpenAI-compatible /embeddings text embedder with HashEmbedder fallback for images."""

    def __init__(
        self,
        api_key: str,
        base_url: str = "https://api.openai.com/v1",
        model: str = "text-embedding-3-small",
        client: httpx.Client | None = None,
        timeout: float = 30.0,
    ) -> None:
        if not api_key:
            raise ValidationError("OpenAIEmbedder requires a non-empty api_key")
        base = base_url.rstrip("/")
        self._endpoint = base if base.endswith("/embeddings") else f"{base}/embeddings"
        self._api_key = api_key
        self._model = model
        self._client = client
        self._timeout = timeout
        self._image_embedder = HashEmbedder()

    def embed_text(self, text: str) -> list[float]:
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }
        payload = {"model": self._model, "input": text}

        try:
            if self._client is not None:
                response = self._client.post(self._endpoint, headers=headers, json=payload)
            else:
                with httpx.Client(timeout=self._timeout) as client:
                    response = client.post(self._endpoint, headers=headers, json=payload)
        except httpx.HTTPError as exc:
            logger.error("Embedding HTTP request failed: %s", exc)
            raise BackendError(f"Embedding API request failed: {exc}") from exc

        if response.status_code < 200 or response.status_code >= 300:
            raise BackendError(
                f"Embedding API returned HTTP {response.status_code}: {response.text}"
            )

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
