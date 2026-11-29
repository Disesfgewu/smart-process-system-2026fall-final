"""ImageEmbedding entity (`image_embeddings` table); the vector itself stays in the database."""

from __future__ import annotations

from datetime import datetime

from pydantic import Field

from src.schemas.common import _FrozenModel
from src.schemas.dataset import SHA256_PATTERN


class ImageEmbedding(_FrozenModel):
    """One dataset image embedded by one model, unique by (dataset, sample_id, model_id)."""

    dataset: str = Field(min_length=1)
    sample_id: str = Field(min_length=1)
    model_id: str = Field(min_length=1)
    sha256: str = Field(pattern=SHA256_PATTERN)
    created_at: datetime
