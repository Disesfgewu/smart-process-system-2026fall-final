"""Plain-text normalization and size-bounded chunking shared by document and SOP ingestion."""

from __future__ import annotations

import re

from src.core.errors import ValidationError

DEFAULT_CHUNK_SIZE = 800
_MULTI_SPACE_RE = re.compile(r"[ \t]+")
_MULTI_NEWLINE_RE = re.compile(r"\n{3,}")


def _normalize_text(text: str) -> str:
    cleaned = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = [_MULTI_SPACE_RE.sub(" ", line).strip() for line in cleaned.split("\n")]
    joined = "\n".join(lines).strip()
    return _MULTI_NEWLINE_RE.sub("\n\n", joined)


def split_text_chunks(text: str, chunk_size: int = DEFAULT_CHUNK_SIZE) -> list[str]:
    """Split normalized text into chunks of roughly chunk_size characters."""
    if chunk_size <= 0:
        raise ValidationError("chunk_size must be positive")
    normalized = _normalize_text(text)
    if not normalized:
        return []

    chunks: list[str] = []
    start = 0
    total = len(normalized)
    min_cut_offset = max(1, int(chunk_size * 0.6))

    while start < total:
        end = min(total, start + chunk_size)
        if end < total:
            window = normalized[start:end]
            cut: int | None = None
            for sep in ("\n\n", "\n", ". ", " "):
                pos = window.rfind(sep)
                if pos >= min_cut_offset:
                    cut = start + pos + len(sep)
                    break
            if cut is not None and cut > start:
                end = cut

        piece = normalized[start:end].strip()
        if piece:
            chunks.append(piece)
        start = end

    return chunks
