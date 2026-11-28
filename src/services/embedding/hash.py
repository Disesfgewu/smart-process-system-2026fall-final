"""Deterministic offline feature-hashing Embedder implementation."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

import numpy as np
from PIL import Image, UnidentifiedImageError

from src.core.errors import BackendError, NotFoundError, ValidationError
from src.services.embedding.base import (
    IMAGE_DIM,
    TEXT_DIM,
    EmbedRole,
    _l2_normalize,
    _validate_role,
)

_ASCII_WORD_RE = re.compile(r"[a-z0-9]+")
_CJK_CHAR_RE = re.compile(r"[\u4e00-\u9fff]")


def _hash_bucket(feature: str, dim: int) -> tuple[int, float]:
    digest = hashlib.blake2b(feature.encode("utf-8"), digest_size=8).digest()
    raw = int.from_bytes(digest, "little")
    idx = (raw >> 1) % dim
    sign = 1.0 if (raw & 1) else -1.0
    return idx, sign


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
