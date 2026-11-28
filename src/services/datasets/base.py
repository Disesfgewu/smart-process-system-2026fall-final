"""DatasetAdapter protocol, the unsplit scan record, and shared file helpers."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Protocol

from src.schemas.dataset import AnomalyKind, SampleLabel
from src.services.vision.base import IMAGE_SUFFIXES

_HASH_CHUNK = 1024 * 1024


class SourceSplit(StrEnum):
    """Split as published by the dataset itself (before dev/holdout assignment)."""

    TRAIN = "train"
    TEST = "test"


class ImageVariant(StrEnum):
    ORIGINAL = "original"
    THUMB = "thumb"


@dataclass(frozen=True, slots=True)
class ScannedSample:
    """One dataset image as found on disk; the catalog turns it into a SampleRecord."""

    sample_id: str
    category: str
    source_split: SourceSplit
    label: SampleLabel
    anomaly_kind: AnomalyKind
    relative_path: str
    sha256: str


class DatasetAdapter(Protocol):
    """Strategy interface: one adapter per on-disk dataset layout."""

    name: str

    @property
    def root(self) -> Path:
        """Dataset root directory; every served file must resolve inside it."""
        ...

    def scan(self) -> list[ScannedSample]:
        """Return every image of the dataset, sorted by sample_id."""
        ...

    def seed_slice_hashes(self) -> frozenset[str]:
        """SHA-256 digests of dataset images already loaded into the seed slice."""
        ...

    def process_type(self, category: str) -> str:
        """Inspection process_type used when a sample of this category is imported."""
        ...

    def image_path(self, relative_path: str, variant: ImageVariant) -> Path:
        """Return the file to serve for a sample (a resized copy for thumbnails if present)."""
        ...


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(_HASH_CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


def list_images(directory: Path) -> list[Path]:
    """Sorted image files directly inside directory (suffix in IMAGE_SUFFIXES, no symlinks)."""
    if not directory.is_dir():
        return []
    return sorted(
        path
        for path in directory.iterdir()
        if path.suffix.lower() in IMAGE_SUFFIXES and path.is_file() and not path.is_symlink()
    )


def resolve_inside(root: Path, relative_path: str) -> Path | None:
    """Resolve relative_path under root; None if it escapes root or is not an image file."""
    if not relative_path or "\x00" in relative_path or "\\" in relative_path:
        return None
    base = root.resolve()
    target = (base / relative_path).resolve()
    if target == base or not target.is_relative_to(base):
        return None
    if target.suffix.lower() not in IMAGE_SUFFIXES or not target.is_file():
        return None
    return target


__all__ = [
    "DatasetAdapter",
    "ImageVariant",
    "ScannedSample",
    "SourceSplit",
    "list_images",
    "resolve_inside",
    "sha256_file",
]
