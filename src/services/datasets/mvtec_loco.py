"""MVTec LOCO AD adapter over storage/datasets/mvtec-loco-full/<category>/{train,test}/<label>/."""

from __future__ import annotations

import json
import logging
from pathlib import Path

from src.core.config import Settings
from src.core.errors import NotFoundError
from src.schemas.common import AnomalyKind, SampleLabel
from src.services.datasets.base import (
    ImageVariant,
    ScannedSample,
    SourceSplit,
    list_images,
    resolve_inside,
    sha256_file,
)
from src.services.seeding import MvtecLocoSource, manifest_path

logger = logging.getLogger(__name__)

MVTEC_LOCO_FULL_DIRNAME = "mvtec-loco-full"
THUMB_DIRNAME = "resized_512"

# LOCO label directory -> (label, anomaly_kind)
LABEL_DIRS: dict[str, tuple[SampleLabel, AnomalyKind]] = {
    "good": (SampleLabel.GOOD, AnomalyKind.NONE),
    "logical_anomalies": (SampleLabel.DEFECT, AnomalyKind.LOGICAL),
    "structural_anomalies": (SampleLabel.DEFECT, AnomalyKind.STRUCTURAL),
}

# The seed slice loads splicing_connectors as process_type "assembly"; keep imports aligned.
PROCESS_TYPE_BY_CATEGORY: dict[str, str] = {MvtecLocoSource.CATEGORY: "assembly"}


class MvtecLocoAdapter:
    """Scans the full local MVTec LOCO copy; seed overlap is read from the seed source cache."""

    name: str = MvtecLocoSource.name

    def __init__(
        self,
        root: Path,
        *,
        seed_cache_dir: Path | None = None,
        seed_manifest: Path | None = None,
    ) -> None:
        self._root = Path(root)
        self._seed_cache_dir = seed_cache_dir
        self._seed_manifest = seed_manifest

    @classmethod
    def from_settings(cls, settings: Settings) -> MvtecLocoAdapter:
        datasets_root = settings.storage_dir / "datasets"
        return cls(
            datasets_root / MVTEC_LOCO_FULL_DIRNAME,
            seed_cache_dir=datasets_root / MvtecLocoSource.name,
            seed_manifest=manifest_path(settings),
        )

    @property
    def root(self) -> Path:
        return self._root

    def _categories(self) -> list[Path]:
        if not self._root.is_dir():
            return []
        return sorted(
            path
            for path in self._root.iterdir()
            if path.is_dir() and not path.is_symlink() and not path.name.startswith(("_", "."))
        )

    def scan(self) -> list[ScannedSample]:
        samples: list[ScannedSample] = []
        for category_dir in self._categories():
            category = category_dir.name
            for source_split in SourceSplit:
                split_dir = category_dir / source_split.value
                if not split_dir.is_dir():
                    continue
                for label_dir in sorted(p for p in split_dir.iterdir() if p.is_dir()):
                    samples.extend(self._scan_label_dir(category, source_split, label_dir))
        samples.sort(key=lambda s: s.sample_id)
        return samples

    def _scan_label_dir(
        self, category: str, source_split: SourceSplit, label_dir: Path
    ) -> list[ScannedSample]:
        """Every image inside the root of one ``<category>/<split>/<label>`` directory."""
        mapped = LABEL_DIRS.get(label_dir.name)
        if mapped is None:
            logger.warning("Skipping unknown MVTec LOCO label dir: %s", label_dir)
            return []
        label, anomaly_kind = mapped
        samples: list[ScannedSample] = []
        for image in list_images(label_dir):
            rel = image.relative_to(self._root).as_posix()
            if resolve_inside(self._root, rel) is None:
                continue
            samples.append(
                ScannedSample(
                    sample_id=f"{category}-{source_split.value}-{label_dir.name}-{image.stem}",
                    category=category,
                    source_split=source_split,
                    label=label,
                    anomaly_kind=anomaly_kind,
                    relative_path=rel,
                    sha256=sha256_file(image),
                )
            )
        return samples

    def _manifest_has_seed_records(self) -> bool:
        if self._seed_manifest is None or not self._seed_manifest.is_file():
            return False
        try:
            data = json.loads(self._seed_manifest.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            logger.warning(
                "Unreadable seed manifest %s; assuming no seed overlap", self._seed_manifest
            )
            return False
        if not isinstance(data, dict):
            return False
        return any(
            isinstance(entry, dict) and entry.get("source") == MvtecLocoSource.name
            for entry in data.values()
        )

    def seed_slice_hashes(self) -> frozenset[str]:
        """Digests of the raw images the seed source sampled from (its download cache).

        The seed cache only holds the files MvtecLocoSource downloaded for the slice, and they are
        byte-identical to the full copy, so matching by SHA-256 finds the overlap.
        """
        if self._seed_cache_dir is None or not self._manifest_has_seed_records():
            return frozenset()
        hashes: set[str] = set()
        for source_split in SourceSplit:
            split_dir = self._seed_cache_dir / source_split.value
            if not split_dir.is_dir():
                continue
            for label_dir in sorted(p for p in split_dir.iterdir() if p.is_dir()):
                hashes.update(sha256_file(image) for image in list_images(label_dir))
        return frozenset(hashes)

    def process_type(self, category: str) -> str:
        return PROCESS_TYPE_BY_CATEGORY.get(category, f"assembly-{category}")

    def image_path(self, relative_path: str, variant: ImageVariant) -> Path:
        if variant is ImageVariant.THUMB:
            category, _, rest = relative_path.partition("/")
            thumb = resolve_inside(self._root, f"{category}/{THUMB_DIRNAME}/{rest}")
            if thumb is not None:
                return thumb
        original = resolve_inside(self._root, relative_path)
        if original is None:
            raise NotFoundError(f"Dataset image not found: {relative_path}")
        return original


__all__ = [
    "LABEL_DIRS",
    "MVTEC_LOCO_FULL_DIRNAME",
    "PROCESS_TYPE_BY_CATEGORY",
    "THUMB_DIRNAME",
    "MvtecLocoAdapter",
]
