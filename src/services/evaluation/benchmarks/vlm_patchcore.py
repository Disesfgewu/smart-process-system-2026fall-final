"""PatchCore for the VLM benchmark: train/good-referenced scoring, V3 crops, baseline rows."""

from __future__ import annotations

import io
import logging
import time
from collections.abc import Sequence
from pathlib import Path

from PIL import Image

from src.core.config import write_atomic
from src.schemas.common import BBox, SampleLabel
from src.services.evaluation.benchmarks.vlm_prompts import (
    PATCHCORE_THRESHOLD,
    V3_CROP_MAX_SCALE,
    V3_CROP_TARGET_LONG_SIDE,
    CategorySplit,
    PatchCoreObservation,
    SampleEvalRecord,
    _crop_filename,
)
from src.services.vision.base import VisionBackend, crop

logger = logging.getLogger(__name__)


def prepare_v3_crop(
    query_path: Path,
    bbox: BBox,
    out_path: Path,
    *,
    target_long_side: int = V3_CROP_TARGET_LONG_SIDE,
    max_scale: float = V3_CROP_MAX_SCALE,
) -> Path:
    """Crop bbox via src.services.vision.base.crop and enlarge for close-up VLM inspection."""
    crop(query_path, bbox, out_path)
    with Image.open(out_path) as cropped_img:
        rgb = cropped_img.convert("RGB")
        long_side = max(rgb.width, rgb.height)
        if long_side < target_long_side and long_side > 0:
            scale = min(max_scale, target_long_side / float(long_side))
            if scale > 1.0:
                new_w = max(1, round(rgb.width * scale))
                new_h = max(1, round(rgb.height * scale))
                enlarged = rgb.resize((new_w, new_h), Image.Resampling.LANCZOS)
                buf = io.BytesIO()
                enlarged.save(buf, format="PNG")
                write_atomic(out_path, buf.getvalue())
    return out_path.resolve()


def observe_patchcore(
    backend: VisionBackend,
    query: Path,
    exemplar: Path,
    references: Sequence[Path],
) -> tuple[BBox | None, float, float]:
    """Score one image against train/good references at threshold 0: (bbox, score, seconds)."""
    if len(references) < 2:
        raise ValueError(f"PatchCore requires at least 2 good references, got {len(references)}")
    t0 = time.perf_counter()
    bbox, score = backend.locate(query, exemplar, threshold=0.0, references=list(references))
    return bbox, float(score), time.perf_counter() - t0


def run_patchcore_for_split(
    split: CategorySplit,
    backend: VisionBackend,
    *,
    tmp_dir: Path,
    save_crops: bool,
) -> dict[str, PatchCoreObservation]:
    """Run PatchCore (with train/good references) on every test image in a category split."""
    if len(split.patchcore_references) < 2:
        raise ValueError(
            f"PatchCore requires at least 2 train/good references for {split.category}, "
            f"got {len(split.patchcore_references)}"
        )

    ref_paths = [split.image_path(ref) for ref in split.patchcore_references]
    exemplar_path = split.image_path(split.good_exemplar)
    observations: dict[str, PatchCoreObservation] = {}
    cat_crop_dir = Path(tmp_dir) / split.category

    for item, _ in split.test_samples:
        item_path = split.image_path(item)
        bbox, score, elapsed = observe_patchcore(backend, item_path, exemplar_path, ref_paths)

        crop_path: Path | None = None
        if save_crops and bbox is not None:
            dest = cat_crop_dir / _crop_filename(item.sample_id)
            crop_path = prepare_v3_crop(item_path, bbox, dest)

        observations[item.sample_id] = PatchCoreObservation(
            bbox=bbox,
            score=float(score),
            elapsed_sec=float(elapsed),
            crop_path=crop_path,
        )
    return observations


def build_patchcore_baseline_records(
    split: CategorySplit,
    observations: dict[str, PatchCoreObservation],
    *,
    threshold: float = PATCHCORE_THRESHOLD,
) -> list[SampleEvalRecord]:
    """Convert PatchCore observations into unified SampleEvalRecord rows at threshold."""
    records: list[SampleEvalRecord] = []
    for item, kind in split.test_samples:
        obs = observations[item.sample_id]
        predicted = obs.score >= threshold
        records.append(
            SampleEvalRecord(
                sample_id=item.sample_id,
                image_path=str(split.image_path(item).resolve()),
                category=split.category,
                anomaly_kind=kind,
                is_anomalous=item.label is SampleLabel.DEFECT,
                predicted_defect=predicted,
                confidence=obs.score if predicted else (1.0 - obs.score),
                anomaly_score=obs.score,
                unparsed=False,
                retries=0,
                call_durations_sec=(round(obs.elapsed_sec, 6),),
                reason=f"patchcore_score={obs.score:.4f} (threshold={threshold:.2f})",
                raw_response=None,
                raw_responses=(),
                parse_error=None,
                patchcore_score=round(obs.score, 6),
                patchcore_bbox=obs.bbox.model_dump(mode="json") if obs.bbox is not None else None,
                crop_path=str(obs.crop_path) if obs.crop_path is not None else None,
            )
        )
    return records
