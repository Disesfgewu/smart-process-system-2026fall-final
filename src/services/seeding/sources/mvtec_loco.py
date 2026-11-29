"""MVTec LOCO AD adapter (Rafa612/mvtec_loco mirror, CC BY-NC-SA 4.0)."""

from __future__ import annotations

import hashlib
import io
import logging
import random
from pathlib import Path, PurePosixPath

import httpx
from PIL import Image, UnidentifiedImageError

from src.core.errors import BackendError, NotFoundError, ValidationError
from src.schemas.common import BBox, SessionStatus, SliceRole
from src.schemas.inspection import SliceRecord
from src.services.seeding._io import (
    DEFAULT_HTTP_TIMEOUT,
    _compute_mask_bbox,
    _download_file,
    _fetch_json,
    _http_client,
    _list_image_files,
    _safe_cache_dest,
    _save_png_atomic,
    _scaled_dimensions,
)
from src.services.seeding.sources.base import DEFAULT_SEED
from src.services.vision.base import IMAGE_SUFFIXES

logger = logging.getLogger(__name__)

MVTEC_LOCO_MAX_LONG_SIDE = 512

# (sha256, source path, original size, teaching bbox from the ground-truth mask) of one defect.
_LocoDefectItem = tuple[str, Path, tuple[int, int], BBox | None]


class MvtecLocoSource:
    """Adapter for MVTec LOCO AD splicing_connectors (CC BY-NC-SA 4.0)."""

    name: str = "mvtec-loco"
    license: str = "CC BY-NC-SA 4.0"
    url: str = "https://huggingface.co/datasets/Rafa612/mvtec_loco"

    CATEGORY: str = "splicing_connectors"
    TREE_API_BASE: str = "https://huggingface.co/api/datasets/Rafa612/mvtec_loco/tree/main"
    RESOLVE_BASE: str = "https://huggingface.co/datasets/Rafa612/mvtec_loco/resolve/main"
    DEFECT_NAME: str = "splicing-connector-anomaly"
    TARGET_REFERENCE: int = 16
    TARGET_HOLDOUT_GOOD: int = 10
    TARGET_TEACHING: int = 1
    TARGET_HOLDOUT_DEFECT: int = 10

    def __init__(
        self,
        *,
        seed: int = DEFAULT_SEED,
        max_per_class: int | None = None,
        max_long_side: int = MVTEC_LOCO_MAX_LONG_SIDE,
        transport: httpx.BaseTransport | None = None,
        timeout: float = DEFAULT_HTTP_TIMEOUT,
    ) -> None:
        if max_per_class is not None and max_per_class <= 0:
            raise ValidationError("max_per_class must be positive or None")
        if max_long_side < 16:
            raise ValidationError("max_long_side must be >= 16")
        self._seed = seed
        self._max_per_class = max_per_class
        self._max_long_side = max_long_side
        self._transport = transport
        self._timeout = timeout
        self.last_stats: dict[str, int] = {}

    def _split_download_limits(self) -> tuple[int, int, int]:
        n_train = self.TARGET_REFERENCE
        n_test_good = self.TARGET_HOLDOUT_GOOD
        n_test_anom = self.TARGET_TEACHING + self.TARGET_HOLDOUT_DEFECT
        if self._max_per_class is not None:
            n_train = min(n_train, self._max_per_class)
            n_test_good = min(n_test_good, self._max_per_class)
            n_test_anom = min(n_test_anom, self._max_per_class)
        return n_train, n_test_good, n_test_anom

    def _is_cache_ready(self, cache_dir: Path) -> bool:
        if not (cache_dir / "license.txt").is_file():
            return False
        n_train, n_test_good, n_test_anom = self._split_download_limits()
        train_good_files = _list_image_files(cache_dir / "train" / "good")
        test_good_files = _list_image_files(cache_dir / "test" / "good")
        anom_files = _list_image_files(cache_dir / "test" / "logical_anomalies")
        if (
            len(train_good_files) < n_train
            or len(test_good_files) < n_test_good
            or len(anom_files) < n_test_anom
        ):
            return False
        gt_root = cache_dir / "ground_truth" / "logical_anomalies"
        masked_count = sum(
            1 for img_path in anom_files if _list_image_files(gt_root / img_path.stem)
        )
        return masked_count >= min(self.TARGET_TEACHING, n_test_anom)

    def _list_remote_image_paths(self, subpath: str, client: httpx.Client) -> list[str]:
        payload = _fetch_json(f"{self.TREE_API_BASE}/{subpath}", client)
        if not isinstance(payload, list):
            raise BackendError(f"Unexpected tree response for {subpath}")
        paths = [
            str(entry["path"])
            for entry in payload
            if isinstance(entry, dict)
            and entry.get("type") == "file"
            and isinstance(entry.get("path"), str)
            and Path(entry["path"]).suffix.lower() in IMAGE_SUFFIXES
        ]
        paths.sort()
        return paths

    def _resolve_remote_dest(self, cache_dir: Path, remote_path: str) -> Path:
        if not isinstance(remote_path, str) or not remote_path:
            raise ValidationError(f"Invalid remote path: {remote_path!r}")
        if "\x00" in remote_path or "\\" in remote_path:
            raise ValidationError(f"Unsafe remote path: {remote_path!r}")
        raw_posix = PurePosixPath(remote_path)
        if raw_posix.is_absolute() or any(part == ".." for part in raw_posix.parts):
            raise ValidationError(f"Remote path escapes dataset root: {remote_path!r}")
        rel = remote_path.removeprefix(f"{self.CATEGORY}/")
        return _safe_cache_dest(cache_dir, rel)

    def fetch(self, cache_dir: Path) -> None:
        cache_dir.mkdir(parents=True, exist_ok=True)
        if self._is_cache_ready(cache_dir):
            return

        n_train, n_test_good, n_test_anom = self._split_download_limits()

        with _http_client(self._transport, self._timeout) as client:
            train_good_paths = self._list_remote_image_paths(
                f"{self.CATEGORY}/train/good", client
            )
            test_good_paths = self._list_remote_image_paths(f"{self.CATEGORY}/test/good", client)
            anom_paths = self._list_remote_image_paths(
                f"{self.CATEGORY}/test/logical_anomalies", client
            )

            train_good_targets = [
                (remote_path, self._resolve_remote_dest(cache_dir, remote_path))
                for remote_path in train_good_paths
            ]
            test_good_targets = [
                (remote_path, self._resolve_remote_dest(cache_dir, remote_path))
                for remote_path in test_good_paths
            ]
            anom_targets = [
                (
                    remote_path,
                    self._resolve_remote_dest(cache_dir, remote_path),
                    _safe_cache_dest(
                        cache_dir,
                        f"ground_truth/logical_anomalies/{PurePosixPath(remote_path).stem}",
                    ),
                )
                for remote_path in anom_paths
            ]

            rng = random.Random(self._seed)
            if len(train_good_targets) > n_train:
                train_good_targets = sorted(
                    rng.sample(train_good_targets, n_train), key=lambda item: item[0]
                )
            if len(test_good_targets) > n_test_good:
                test_good_targets = sorted(
                    rng.sample(test_good_targets, n_test_good), key=lambda item: item[0]
                )
            if len(anom_targets) > n_test_anom:
                anom_targets = sorted(
                    rng.sample(anom_targets, n_test_anom), key=lambda item: item[0]
                )

            _download_file(
                f"{self.RESOLVE_BASE}/{self.CATEGORY}/license.txt",
                _safe_cache_dest(cache_dir, "license.txt"),
                client,
            )

            for remote_path, dest in (*train_good_targets, *test_good_targets):
                _download_file(f"{self.RESOLVE_BASE}/{remote_path}", dest, client)

            for remote_path, dest, local_mask_dir in anom_targets:
                _download_file(f"{self.RESOLVE_BASE}/{remote_path}", dest, client)
                if _list_image_files(local_mask_dir):
                    continue
                stem = PurePosixPath(remote_path).stem
                mask_paths = self._list_remote_image_paths(
                    f"{self.CATEGORY}/ground_truth/logical_anomalies/{stem}", client
                )
                mask_targets = [
                    (mask_remote, self._resolve_remote_dest(cache_dir, mask_remote))
                    for mask_remote in mask_paths
                ]
                for mask_remote, mask_dest in mask_targets:
                    _download_file(f"{self.RESOLVE_BASE}/{mask_remote}", mask_dest, client)

    def _resolve_root(self, cache_dir: Path) -> Path:
        if (cache_dir / "test").is_dir():
            return cache_dir
        nested = cache_dir / self.CATEGORY
        if (nested / "test").is_dir():
            return nested
        raise NotFoundError(f"MVTec LOCO test directory not found in {cache_dir}")

    @staticmethod
    def _split_teaching_defects(
        rng: random.Random,
        defect_items: list[_LocoDefectItem],
        chosen_defect: list[_LocoDefectItem],
        n_teach: int,
        n_ho_def: int,
    ) -> tuple[list[_LocoDefectItem], list[_LocoDefectItem]]:
        """Teaching / holdout defects; teaching samples must carry a ground-truth mask bbox.

        When the seeded draw puts an unmasked image in the teaching slot, teaching is redrawn
        from masked images only and the holdout from the rest.
        """
        if not any(item[3] is None for item in chosen_defect[:n_teach]):
            return chosen_defect[:n_teach], chosen_defect[n_teach:]
        masked_all = [item for item in defect_items if item[3] is not None]
        if len(masked_all) < n_teach:
            raise ValidationError(
                "MVTec LOCO teaching selection requires a non-empty ground_truth mask"
            )
        teach_items = rng.sample(masked_all, n_teach)
        teach_hashes = {item[0] for item in teach_items}
        remaining_defects = [item for item in defect_items if item[0] not in teach_hashes]
        return teach_items, rng.sample(remaining_defects, n_ho_def)

    def records(self, cache_dir: Path) -> list[SliceRecord]:
        root = self._resolve_root(cache_dir)
        train_good_dir = root / "train" / "good"
        test_good_dir = root / "test" / "good"
        anom_dir = root / "test" / "logical_anomalies"
        gt_dir = root / "ground_truth" / "logical_anomalies"

        if not train_good_dir.is_dir() or not test_good_dir.is_dir() or not anom_dir.is_dir():
            raise NotFoundError(
                f"Expected train/good, test/good, and test/logical_anomalies under {root}"
            )

        stats: dict[str, int] = {
            "raw_train_good": 0,
            "raw_test_good": 0,
            "raw_defect": 0,
            "dropped_corrupt": 0,
            "dropped_duplicate": 0,
            "clean_train_good": 0,
            "clean_test_good": 0,
            "clean_defect": 0,
        }

        seen_hashes: set[str] = set()
        train_good_items: list[tuple[str, Path, tuple[int, int]]] = []
        test_good_items: list[tuple[str, Path, tuple[int, int]]] = []
        defect_items: list[_LocoDefectItem] = []

        def _collect_dir(
            directory: Path, raw_stat_key: str
        ) -> list[tuple[str, Path, tuple[int, int]]]:
            collected: list[tuple[str, Path, tuple[int, int]]] = []
            for img_path in _list_image_files(directory):
                stats[raw_stat_key] += 1
                raw = img_path.read_bytes()
                try:
                    with Image.open(io.BytesIO(raw)) as img:
                        orig_size = img.convert("RGB").size
                except (OSError, UnidentifiedImageError, ValueError):
                    stats["dropped_corrupt"] += 1
                    continue

                digest = hashlib.sha256(raw).hexdigest()
                if digest in seen_hashes:
                    stats["dropped_duplicate"] += 1
                    continue
                seen_hashes.add(digest)
                collected.append((digest, img_path, orig_size))
            return collected

        train_good_items = _collect_dir(train_good_dir, "raw_train_good")
        test_good_items = _collect_dir(test_good_dir, "raw_test_good")
        for digest, img_path, orig_size in _collect_dir(anom_dir, "raw_defect"):
            new_w, new_h = _scaled_dimensions(orig_size[0], orig_size[1], self._max_long_side)
            bbox = _compute_mask_bbox(gt_dir / img_path.stem, new_w, new_h)
            defect_items.append((digest, img_path, orig_size, bbox))

        stats["clean_train_good"] = len(train_good_items)
        stats["clean_test_good"] = len(test_good_items)
        stats["clean_defect"] = len(defect_items)
        self.last_stats = stats
        logger.info("MVTec LOCO cleaning stats: %s", stats)

        if not train_good_items:
            raise ValidationError("At least one clean train/good sample is required")
        if not test_good_items:
            raise ValidationError("At least one clean test/good sample is required")
        if not defect_items:
            raise ValidationError("At least one clean defect sample is required")

        train_good_items.sort(key=lambda item: item[0])
        test_good_items.sort(key=lambda item: item[0])
        defect_items.sort(key=lambda item: item[0])

        n_ref = min(self.TARGET_REFERENCE, len(train_good_items))
        n_ho_good = min(self.TARGET_HOLDOUT_GOOD, len(test_good_items))
        n_teach = min(self.TARGET_TEACHING, len(defect_items))
        n_ho_def = min(self.TARGET_HOLDOUT_DEFECT, len(defect_items) - n_teach)

        rng = random.Random(self._seed)
        ref_items = rng.sample(train_good_items, n_ref)
        ho_good_items = rng.sample(test_good_items, n_ho_good)
        chosen_defect = rng.sample(defect_items, n_teach + n_ho_def)

        teach_items, ho_defect_items = self._split_teaching_defects(
            rng, defect_items, chosen_defect, n_teach, n_ho_def
        )

        holdout_pool: list[tuple[Path, SessionStatus, str | None]] = [
            (item[1], SessionStatus.GOOD, None) for item in ho_good_items
        ] + [
            (item[1], SessionStatus.DEFECT, self.DEFECT_NAME) for item in ho_defect_items
        ]
        rng.shuffle(holdout_pool)

        processed_dir = cache_dir / "processed"
        processed_dir.mkdir(parents=True, exist_ok=True)

        def _materialize_resized(src_path: Path, asset_code: str) -> Path:
            with Image.open(src_path) as img:
                rgb = img.convert("RGB")
                new_w, new_h = _scaled_dimensions(rgb.width, rgb.height, self._max_long_side)
                if (new_w, new_h) != rgb.size:
                    rgb = rgb.resize((new_w, new_h), Image.Resampling.LANCZOS)
                dest = processed_dir / f"{asset_code}.png"
                _save_png_atomic(rgb, dest)
                return dest

        records: list[SliceRecord] = []

        def _append(
            asset_code: str,
            src_path: Path,
            *,
            truth: SessionStatus,
            defect_name: str | None,
            role: SliceRole,
            teaching_bbox: BBox | None,
        ) -> None:
            out_path = _materialize_resized(src_path, asset_code)
            records.append(
                SliceRecord(
                    asset_code=asset_code,
                    process_type="assembly",
                    image_path=out_path,
                    flow_rate_pct=None,
                    truth=truth,
                    defect_name=defect_name,
                    role=role,
                    teaching_bbox=teaching_bbox,
                )
            )

        for idx, (_digest, src_path, _size) in enumerate(ref_items, start=1):
            _append(
                f"assembly-ref-{idx:02d}",
                src_path,
                truth=SessionStatus.GOOD,
                defect_name=None,
                role=SliceRole.REFERENCE,
                teaching_bbox=None,
            )
        for idx, (_digest, src_path, _size, bbox) in enumerate(teach_items, start=1):
            _append(
                f"assembly-teach-{idx:02d}",
                src_path,
                truth=SessionStatus.DEFECT,
                defect_name=self.DEFECT_NAME,
                role=SliceRole.TEACHING,
                teaching_bbox=bbox,
            )
        for idx, (src_path, truth, defect_name) in enumerate(holdout_pool, start=1):
            _append(
                f"assembly-eval-{idx:02d}",
                src_path,
                truth=truth,
                defect_name=defect_name,
                role=SliceRole.HOLDOUT,
                teaching_bbox=None,
            )

        return records
