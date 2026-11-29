"""WinCLIP scorer with a small CLIP double: prompts, windows, aggregation, shape, determinism."""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from src.services.vision.winclip import (
    ANOMALOUS_STATES,
    NORMAL_STATES,
    TEMPLATES,
    WINCLIP_SCORER_ID,
    WinClipScorer,
    anomalous_probability,
    compositional_prompts,
    harmonic_aggregation,
    image_score,
    object_name,
    sliding_windows,
)

DIM = 8
GRID = 4


def _vector(key: str) -> np.ndarray:
    seed = int.from_bytes(hashlib.sha256(key.encode()).digest()[:4], "big")
    return np.random.default_rng(seed).normal(size=DIM)


class TinyClip:
    """Deterministic stand-in: text and image embeddings derived from content hashes."""

    grid_size = GRID

    def __init__(self) -> None:
        self.text_calls: list[int] = []
        self.window_shapes: list[tuple[int, int]] = []

    def encode_text(self, prompts: Sequence[str]) -> np.ndarray:
        self.text_calls.append(len(prompts))
        return np.stack([_vector(p) for p in prompts])

    def encode_image(
        self, path: Path, windows: Sequence[np.ndarray]
    ) -> tuple[np.ndarray, list[np.ndarray]]:
        pixels = Path(path).read_bytes()
        whole = _vector(f"img:{pixels.hex()}")
        per_scale = []
        for idx in windows:
            self.window_shapes.append(idx.shape)
            per_scale.append(
                np.stack([_vector(f"win:{pixels.hex()}:{row.tolist()}") for row in idx])
            )
        return whole, per_scale


def _png(path: Path, color: tuple[int, int, int]) -> Path:
    Image.new("RGB", (12, 8), color).save(path)
    return path


def test_object_name_and_compositional_prompt_ensemble() -> None:
    assert object_name("splicing_connectors") == "splicing connectors"
    assert object_name("screw_bag") == "screw bag"
    normal, anomalous = compositional_prompts("screw bag")
    assert len(normal) == len(NORMAL_STATES) * len(TEMPLATES)
    assert len(anomalous) == len(ANOMALOUS_STATES) * len(TEMPLATES)
    assert "a photo of a flawless screw bag." in normal
    assert "a photo of the screw bag with defect for visual inspection." in anomalous
    assert not set(normal) & set(anomalous)


def test_windows_cover_every_patch_and_harmonic_aggregation() -> None:
    w2, w3 = sliding_windows(GRID, 2), sliding_windows(GRID, 3)
    assert w2.shape == (9, 4) and w3.shape == (4, 9)
    assert set(w2.ravel()) == set(range(GRID * GRID)) == set(w3.ravel())
    # A patch covered by windows scoring 0.5 and 1.0 gets their harmonic mean 2/3.
    windows = np.array([[0, 1], [1, 2]])
    agg = harmonic_aggregation(np.array([0.5, 1.0]), windows, 2)
    assert agg.shape == (2, 2)
    assert agg[0, 0] == pytest.approx(0.5) and agg[0, 1] == pytest.approx(2 / 3)
    assert agg[1, 1] == 0.0  # uncovered patch
    # Image score: mean of the global score and the max of the multi-scale harmonic mean.
    maps = [np.full((2, 2), 0.5), np.full((2, 2), 0.5)]
    assert image_score(0.5, maps) == pytest.approx(0.5)
    assert 0.2 < image_score(0.2, [np.array([[0.9, 0.1], [0.1, 0.1]])]) < 0.9


def test_anomalous_probability_is_a_softmax_over_two_classes() -> None:
    text = np.array([[1.0, 0.0], [0.0, 1.0]])
    probs = anomalous_probability(np.array([[0.0, 2.0], [3.0, 0.0], [1.0, 1.0]]), text)
    assert probs.shape == (3,)
    assert probs[0] > 0.99 and probs[1] < 0.01 and probs[2] == pytest.approx(0.5)


def test_winclip_score_shape_range_determinism_and_no_references(tmp_path: Path) -> None:
    clip = TinyClip()
    scorer = WinClipScorer(clip)
    assert scorer.scorer_id == WINCLIP_SCORER_ID == "winclip:vit-b16"
    a = _png(tmp_path / "a.png", (10, 20, 30))
    b = _png(tmp_path / "b.png", (200, 20, 30))
    first = scorer.score(a, "breakfast_box")
    again = scorer.score(a, "breakfast_box", [b, b])  # references are ignored (zero-shot)
    other = scorer.score(b, "breakfast_box")
    assert isinstance(first, float) and 0.0 <= first <= 1.0
    assert first == again and other != first
    assert WinClipScorer(TinyClip()).score(a, "breakfast_box") == first  # fresh instance
    # Text embeddings are computed once per category (two classes, every prompt each).
    n_prompts = len(TEMPLATES) * len(NORMAL_STATES), len(TEMPLATES) * len(ANOMALOUS_STATES)
    assert clip.text_calls == list(n_prompts)
    assert scorer.text_embeddings("breakfast_box").shape == (2, DIM)
    # Scales 2 and 3 on a 4x4 grid: 9 windows of 4 patches, 4 windows of 9 patches.
    assert clip.window_shapes[:2] == [(9, 4), (4, 9)]
    # Another category means other prompts and so a different score for the same image.
    assert scorer.score(a, "juice_bottle") != first
