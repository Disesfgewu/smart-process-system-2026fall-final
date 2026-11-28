"""OpenCV multi-scale template-matching VisionBackend implementation."""

from __future__ import annotations

import logging
import math
from collections.abc import Sequence
from pathlib import Path

import cv2

from src.core.errors import BackendError, ValidationError
from src.schemas.common import BBox
from src.services.vision.base import _load_rgb_array

logger = logging.getLogger(__name__)

_DEFAULT_SCALES: tuple[float, ...] = (0.75, 0.85, 0.92, 1.0, 1.08, 1.15, 1.25)


class TemplateMatchBackend:
    """Multi-scale OpenCV normalized cross-correlation (TM_CCOEFF_NORMED) matcher."""

    def __init__(self, scales: Sequence[float] = _DEFAULT_SCALES) -> None:
        parsed = tuple(float(s) for s in scales)
        if not parsed or any(not math.isfinite(s) or s <= 0.0 for s in parsed):
            raise ValidationError("scales must be a non-empty sequence of positive finite floats")
        self._scales = parsed

    def locate(
        self,
        query: Path,
        exemplar: Path,
        threshold: float,
        references: Sequence[Path] = (),
    ) -> tuple[BBox | None, float]:
        del references  # Template matching relies solely on the defect exemplar crop.
        if not math.isfinite(threshold):
            raise ValidationError(f"threshold must be finite, got {threshold!r}")

        query_arr = _load_rgb_array(query)
        exemplar_arr = _load_rgb_array(exemplar)

        qh, qw = query_arr.shape[:2]
        th, tw = exemplar_arr.shape[:2]

        best_score = -math.inf
        best_bbox: BBox | None = None

        for scale in self._scales:
            if math.isclose(scale, 1.0, rel_tol=0.0, abs_tol=1e-9):
                scaled_w, scaled_h = tw, th
                tmpl = exemplar_arr
            else:
                scaled_w = round(tw * scale)
                scaled_h = round(th * scale)
                if scaled_w < 2 or scaled_h < 2:
                    continue
                interp = cv2.INTER_AREA if scale < 1.0 else cv2.INTER_LINEAR
                tmpl = cv2.resize(exemplar_arr, (scaled_w, scaled_h), interpolation=interp)

            if scaled_w > qw or scaled_h > qh:
                continue

            try:
                response = cv2.matchTemplate(query_arr, tmpl, cv2.TM_CCOEFF_NORMED)
                _, max_val, _, max_loc = cv2.minMaxLoc(response)
            except cv2.error as exc:
                logger.error("OpenCV template matching failed: %s", exc)
                raise BackendError(f"Template matching failed: {exc}") from exc

            if not math.isfinite(max_val):
                continue

            if max_val > best_score:
                x1, y1 = int(max_loc[0]), int(max_loc[1])
                x2 = min(qw, x1 + scaled_w)
                y2 = min(qh, y1 + scaled_h)
                if x2 > x1 and y2 > y1:
                    best_score = float(max_val)
                    best_bbox = BBox(x1=x1, y1=y1, x2=x2, y2=y2)

        if best_bbox is None:
            return None, 0.0

        score = float(max(0.0, min(1.0, best_score)))
        if score >= threshold:
            return best_bbox, score
        return None, score
