"""OpenCV multi-scale template-matching VisionBackend implementation."""

from __future__ import annotations

import logging
import math
from collections.abc import Sequence
from pathlib import Path

import cv2
import numpy as np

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

        best_score = -math.inf
        best_bbox: BBox | None = None
        for scale in self._scales:
            tmpl = _scaled_template(exemplar_arr, scale)
            match = _best_match(query_arr, tmpl) if tmpl is not None else None
            if match is not None and match[0] > best_score:
                best_score, best_bbox = match

        if best_bbox is None:
            return None, 0.0

        score = float(max(0.0, min(1.0, best_score)))
        if score >= threshold:
            return best_bbox, score
        return None, score


def _scaled_template(exemplar: np.ndarray, scale: float) -> np.ndarray | None:
    """The exemplar resized by ``scale`` (None when it would be smaller than 2 px)."""
    if math.isclose(scale, 1.0, rel_tol=0.0, abs_tol=1e-9):
        return exemplar
    th, tw = exemplar.shape[:2]
    scaled_w = round(tw * scale)
    scaled_h = round(th * scale)
    if scaled_w < 2 or scaled_h < 2:
        return None
    interp = cv2.INTER_AREA if scale < 1.0 else cv2.INTER_LINEAR
    return cv2.resize(exemplar, (scaled_w, scaled_h), interpolation=interp)


def _best_match(query: np.ndarray, tmpl: np.ndarray) -> tuple[float, BBox] | None:
    """The best TM_CCOEFF_NORMED score and its box, None when the template does not fit,
    the score is not finite, or the box is empty."""
    qh, qw = query.shape[:2]
    th, tw = tmpl.shape[:2]
    if tw > qw or th > qh:
        return None
    try:
        response = cv2.matchTemplate(query, tmpl, cv2.TM_CCOEFF_NORMED)
        _, max_val, _, max_loc = cv2.minMaxLoc(response)
    except cv2.error as exc:
        logger.error("OpenCV template matching failed: %s", exc)
        raise BackendError(f"Template matching failed: {exc}") from exc
    if not math.isfinite(max_val):
        return None
    x1, y1 = int(max_loc[0]), int(max_loc[1])
    x2 = min(qw, x1 + tw)
    y2 = min(qh, y1 + th)
    if x2 > x1 and y2 > y1:
        return float(max_val), BBox(x1=x1, y1=y1, x2=x2, y2=y2)
    return None
