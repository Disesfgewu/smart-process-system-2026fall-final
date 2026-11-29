"""TL-Caxton adapter (cemag/tl-caxton, MIT, additive manufacturing extrusion dataset)."""

from __future__ import annotations

import hashlib
import io
import logging
import math
import random
from pathlib import Path
from typing import Any

import httpx
import numpy as np
import pyarrow.parquet as pq
from PIL import Image, UnidentifiedImageError

from src.core.config import write_atomic
from src.core.errors import NotFoundError, ValidationError
from src.schemas.common import BBox, SessionStatus, SliceRole
from src.schemas.inspection import SliceRecord
from src.services.seeding._io import DEFAULT_HTTP_TIMEOUT, _download_file, _http_client
from src.services.seeding.sources.base import DEFAULT_SEED, allocate_slice_counts

logger = logging.getLogger(__name__)

TL_CAXTON_EXPECTED_SIZE: tuple[int, int] = (350, 350)
TL_CAXTON_MIN_BRIGHTNESS = 20.0
TL_CAXTON_GOOD_FLOW_MIN = 90.0
TL_CAXTON_GOOD_FLOW_MAX = 110.0
TL_CAXTON_TEACHING_BBOX = BBox(x1=110, y1=175, x2=240, y2=295)

# (sha256, image bytes, file extension, flow rate %) of one cleaned TL-Caxton row.
_CaxtonItem = tuple[str, bytes, str, float]


class TlCaxtonSource:
    """Adapter for cemag/tl-caxton (MIT, additive manufacturing extrusion dataset)."""

    name: str = "tl-caxton"
    license: str = "MIT"
    url: str = "https://huggingface.co/datasets/cemag/tl-caxton"

    PARQUET_FILES: tuple[str, ...] = (
        "train-00000-of-00001.parquet",
        "validation-00000-of-00001.parquet",
    )
    RESOLVE_BASE: str = "https://huggingface.co/datasets/cemag/tl-caxton/resolve/main/data"
    TARGET_REFERENCE: int = 8
    TARGET_HOLDOUT_GOOD: int = 6
    TARGET_TEACHING: int = 1
    TARGET_HOLDOUT_DEFECT: int = 6

    def __init__(
        self,
        *,
        seed: int = DEFAULT_SEED,
        min_brightness: float = TL_CAXTON_MIN_BRIGHTNESS,
        transport: httpx.BaseTransport | None = None,
        timeout: float = DEFAULT_HTTP_TIMEOUT,
    ) -> None:
        self._seed = seed
        self._min_brightness = min_brightness
        self._transport = transport
        self._timeout = timeout
        self.last_stats: dict[str, int] = {}

    def fetch(self, cache_dir: Path) -> None:
        cache_dir.mkdir(parents=True, exist_ok=True)
        present_standard = [
            fname
            for fname in self.PARQUET_FILES
            if (cache_dir / fname).is_file() and (cache_dir / fname).stat().st_size > 0
        ]
        if not present_standard and any(
            p.is_file() and p.stat().st_size > 0 for p in cache_dir.glob("*.parquet")
        ):
            return
        missing = [fname for fname in self.PARQUET_FILES if fname not in present_standard]
        if not missing:
            return
        with _http_client(self._transport, self._timeout) as client:
            for fname in missing:
                _download_file(f"{self.RESOLVE_BASE}/{fname}", cache_dir / fname, client)

    @staticmethod
    def _read_parquet_columns(parquet_path: Path) -> tuple[list[Any], list[Any]]:
        """Read the `image` and `flow_rate` columns of one parquet shard."""
        try:
            table = pq.read_table(parquet_path)
        except Exception as exc:
            raise ValidationError(f"Failed to read parquet {parquet_path}: {exc}") from exc

        col_names = set(table.column_names)
        if "image" not in col_names or "flow_rate" not in col_names:
            raise ValidationError(
                f"Parquet {parquet_path} must contain 'image' and 'flow_rate' columns"
            )
        return table["image"].to_pylist(), table["flow_rate"].to_pylist()

    @staticmethod
    def _parse_flow(raw_flow: Any) -> float | None:
        """Finite float flow rate, or None when missing / non-numeric / non-finite."""
        if raw_flow is None:
            return None
        try:
            flow = float(raw_flow)
        except (TypeError, ValueError):
            return None
        return flow if math.isfinite(flow) else None

    def _clean_row(
        self,
        img_entry: Any,
        raw_flow: Any,
        seen_hashes: set[str],
    ) -> tuple[str, _CaxtonItem | None]:
        """Classify one row as a stats drop key, or as ("good" | "over", item)."""
        raw_bytes = img_entry.get("bytes") if isinstance(img_entry, dict) else img_entry
        if not isinstance(raw_bytes, (bytes, bytearray)) or not raw_bytes:
            return "dropped_corrupt", None
        payload = bytes(raw_bytes)

        try:
            with Image.open(io.BytesIO(payload)) as img:
                img_format = (img.format or "").upper()
                rgb = img.convert("RGB")
        except (OSError, UnidentifiedImageError, ValueError):
            return "dropped_corrupt", None

        if rgb.size != TL_CAXTON_EXPECTED_SIZE:
            return "dropped_size", None
        if float(np.asarray(rgb, dtype=np.float32).mean()) < self._min_brightness:
            return "dropped_dark", None

        digest = hashlib.sha256(payload).hexdigest()
        if digest in seen_hashes:
            return "dropped_duplicate", None
        seen_hashes.add(digest)

        flow = self._parse_flow(raw_flow)
        if flow is None:
            return "dropped_invalid_flow", None
        if flow < TL_CAXTON_GOOD_FLOW_MIN:
            return "dropped_under", None

        ext = "jpg" if img_format == "JPEG" else "png"
        bucket = "good" if flow <= TL_CAXTON_GOOD_FLOW_MAX else "over"
        return bucket, (digest, payload, ext, flow)

    def _clean_items(
        self, parquet_files: list[Path]
    ) -> tuple[list[_CaxtonItem], list[_CaxtonItem], dict[str, int]]:
        """Clean and dedupe every shard row into good / over-extrusion items plus stats."""
        stats: dict[str, int] = {
            "raw_rows": 0,
            "dropped_corrupt": 0,
            "dropped_size": 0,
            "dropped_dark": 0,
            "dropped_duplicate": 0,
            "dropped_invalid_flow": 0,
            "dropped_under": 0,
            "clean_good": 0,
            "clean_over": 0,
        }
        seen_hashes: set[str] = set()
        buckets: dict[str, list[_CaxtonItem]] = {"good": [], "over": []}

        for parquet_path in parquet_files:
            image_col, flow_col = self._read_parquet_columns(parquet_path)
            for img_entry, raw_flow in zip(image_col, flow_col, strict=True):
                stats["raw_rows"] += 1
                key, item = self._clean_row(img_entry, raw_flow, seen_hashes)
                if item is None:
                    stats[key] += 1
                else:
                    buckets[key].append(item)

        stats["clean_good"] = len(buckets["good"])
        stats["clean_over"] = len(buckets["over"])
        return buckets["good"], buckets["over"], stats

    def records(self, cache_dir: Path) -> list[SliceRecord]:
        parquet_files = sorted(cache_dir.glob("*.parquet"))
        if not parquet_files:
            raise NotFoundError(f"No parquet files found in {cache_dir}")

        good_items, over_items, stats = self._clean_items(parquet_files)
        self.last_stats = stats
        logger.info("TL-Caxton cleaning stats: %s", stats)

        good_items.sort(key=lambda item: item[0])
        over_items.sort(key=lambda item: item[0])

        n_ref, n_ho_good, n_teach, n_ho_def = allocate_slice_counts(
            len(good_items),
            len(over_items),
            target_reference=self.TARGET_REFERENCE,
            target_holdout_good=self.TARGET_HOLDOUT_GOOD,
            target_teaching=self.TARGET_TEACHING,
            target_holdout_defect=self.TARGET_HOLDOUT_DEFECT,
        )

        rng = random.Random(self._seed)
        chosen_good = rng.sample(good_items, n_ref + n_ho_good)
        chosen_over = rng.sample(over_items, n_teach + n_ho_def)

        ref_items = chosen_good[:n_ref]
        ho_good_items = chosen_good[n_ref:]
        teach_items = chosen_over[:n_teach]
        ho_defect_items = chosen_over[n_teach:]

        holdout_pool: list[tuple[_CaxtonItem, SessionStatus, str | None]] = [
            (item, SessionStatus.GOOD, None) for item in ho_good_items
        ] + [
            (item, SessionStatus.DEFECT, "over-extrusion") for item in ho_defect_items
        ]
        rng.shuffle(holdout_pool)

        extracted_dir = cache_dir / "extracted"
        extracted_dir.mkdir(parents=True, exist_ok=True)

        records: list[SliceRecord] = []

        def _append_record(
            asset_code: str,
            payload: bytes,
            ext: str,
            flow: float,
            *,
            truth: SessionStatus,
            defect_name: str | None,
            role: SliceRole,
            teaching_bbox: BBox | None,
        ) -> None:
            img_path = extracted_dir / f"{asset_code}.{ext}"
            write_atomic(img_path, payload)
            records.append(
                SliceRecord(
                    asset_code=asset_code,
                    process_type="am",
                    image_path=img_path,
                    flow_rate_pct=flow,
                    truth=truth,
                    defect_name=defect_name,
                    role=role,
                    teaching_bbox=teaching_bbox,
                )
            )

        for idx, (_digest, payload, ext, flow) in enumerate(ref_items, start=1):
            _append_record(
                f"am-ref-{idx:02d}",
                payload,
                ext,
                flow,
                truth=SessionStatus.GOOD,
                defect_name=None,
                role=SliceRole.REFERENCE,
                teaching_bbox=None,
            )
        for idx, (_digest, payload, ext, flow) in enumerate(teach_items, start=1):
            _append_record(
                f"am-teach-{idx:02d}",
                payload,
                ext,
                flow,
                truth=SessionStatus.DEFECT,
                defect_name="over-extrusion",
                role=SliceRole.TEACHING,
                teaching_bbox=TL_CAXTON_TEACHING_BBOX,
            )
        for idx, ((_digest, payload, ext, flow), truth, defect_name) in enumerate(
            holdout_pool, start=1
        ):
            _append_record(
                f"am-eval-{idx:02d}",
                payload,
                ext,
                flow,
                truth=truth,
                defect_name=defect_name,
                role=SliceRole.HOLDOUT,
                teaching_bbox=None,
            )

        return records
