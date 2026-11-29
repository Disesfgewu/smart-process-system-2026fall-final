"""WinCLIP-style zero-shot anomaly scorer (CLIP ViT-B/16 via transformers, CPU, lazy torch).

Follows the zero-shot part of WinCLIP (Jeong et al., CVPR 2023): a compositional prompt
ensemble (state words x templates around the object name) gives one "normal" and one
"anomalous" text embedding; an image or window embedding scores ``softmax(cos / T)`` of the
anomalous class. Windows of 2x2 and 3x3 patches (stride 1) are embedded by passing only their
patch tokens (with their position embeddings) and the class token through the vision
transformer; each scale's window scores are spread to patches by harmonic averaging, the scales
and the whole-image score are combined by a harmonic mean per patch, and the image score is the
mean of the whole-image score and the maximum of that multi-scale map. No good references are
used. See the README for the differences from the paper.
"""

from __future__ import annotations

import threading
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Protocol

import numpy as np
from PIL import Image

WINCLIP_MODEL_ID = "openai/clip-vit-base-patch16"
WINCLIP_SCORER_ID = "winclip:vit-b16"
WINCLIP_INPUT_SIZE = 224
WINCLIP_PATCH_SIZE = 16
WINCLIP_SCALES: tuple[int, ...] = (2, 3)
WINCLIP_TEMPERATURE = 0.07
# Raw decision: the anomalous class is the more probable one.
WINCLIP_THRESHOLD = 0.5
CLIP_MEAN = (0.48145466, 0.4578275, 0.40821073)
CLIP_STD = (0.26862954, 0.26130258, 0.27577711)

NORMAL_STATES: tuple[str, ...] = (
    "{}",
    "flawless {}",
    "perfect {}",
    "unblemished {}",
    "{} without flaw",
    "{} without defect",
    "{} without damage",
)
ANOMALOUS_STATES: tuple[str, ...] = (
    "damaged {}",
    "{} with flaw",
    "{} with defect",
    "{} with damage",
)
TEMPLATES: tuple[str, ...] = (
    "a cropped photo of the {}.",
    "a cropped photo of a {}.",
    "a close-up photo of a {}.",
    "a close-up photo of the {}.",
    "a bright photo of a {}.",
    "a bright photo of the {}.",
    "a dark photo of the {}.",
    "a dark photo of a {}.",
    "a jpeg corrupted photo of a {}.",
    "a jpeg corrupted photo of the {}.",
    "a blurry photo of the {}.",
    "a blurry photo of a {}.",
    "a photo of a {}.",
    "a photo of the {}.",
    "a photo of a small {}.",
    "a photo of the small {}.",
    "a photo of a large {}.",
    "a photo of the large {}.",
    "a photo of the {} for visual inspection.",
    "a photo of a {} for visual inspection.",
    "a photo of the {} for anomaly detection.",
    "a photo of a {} for anomaly detection.",
)


def object_name(category: str) -> str:
    """Dataset category -> the object name used in the prompts (``screw_bag`` -> ``screw bag``)."""
    return " ".join(category.replace("_", " ").split())


def compositional_prompts(obj: str) -> tuple[list[str], list[str]]:
    """Every (state word x template) prompt for the normal and the anomalous class."""
    normal = [t.format(s.format(obj)) for s in NORMAL_STATES for t in TEMPLATES]
    anomalous = [t.format(s.format(obj)) for s in ANOMALOUS_STATES for t in TEMPLATES]
    return normal, anomalous


def sliding_windows(grid: int, size: int) -> np.ndarray:
    """(n_windows, size*size) row-major patch indices of every size x size window, stride 1."""
    rows = []
    for top in range(grid - size + 1):
        for left in range(grid - size + 1):
            rows.append(
                [(top + dy) * grid + (left + dx) for dy in range(size) for dx in range(size)]
            )
    return np.asarray(rows, dtype=np.int64)


def _normalize(vectors: np.ndarray) -> np.ndarray:
    norms = np.linalg.norm(vectors, axis=-1, keepdims=True)
    return vectors / np.maximum(norms, 1e-12)


def anomalous_probability(
    embeddings: np.ndarray, text: np.ndarray, temperature: float = WINCLIP_TEMPERATURE
) -> np.ndarray:
    """P(anomalous) of each embedding row against the (normal, anomalous) text embeddings."""
    logits = _normalize(np.atleast_2d(embeddings)) @ _normalize(text).T / temperature
    logits -= logits.max(axis=-1, keepdims=True)
    exp = np.exp(logits)
    return exp[:, 1] / exp.sum(axis=-1)


def harmonic_aggregation(scores: np.ndarray, windows: np.ndarray, grid: int) -> np.ndarray:
    """(grid, grid) map: each patch gets the harmonic mean of the windows covering it."""
    inverse = np.zeros(grid * grid, dtype=np.float64)
    count = np.zeros(grid * grid, dtype=np.float64)
    for score, patches in zip(np.maximum(scores, 1e-12), windows, strict=True):
        inverse[patches] += 1.0 / score
        count[patches] += 1.0
    covered = count > 0
    out = np.zeros(grid * grid, dtype=np.float64)
    out[covered] = count[covered] / inverse[covered]
    return out.reshape(grid, grid)


def image_score(global_score: float, scale_maps: Sequence[np.ndarray]) -> float:
    """Mean of the whole-image score and the max of the per-patch multi-scale harmonic mean."""
    layers = [np.full_like(scale_maps[0], max(global_score, 1e-12)), *scale_maps]
    stacked = np.maximum(np.stack(layers), 1e-12)
    multi_scale = len(layers) / (1.0 / stacked).sum(axis=0)
    return float(0.5 * (global_score + multi_scale.max()))


class ClipEncoder(Protocol):
    """What the scorer needs from CLIP (a small double can stand in for tests)."""

    @property
    def grid_size(self) -> int: ...

    def encode_text(self, prompts: Sequence[str]) -> np.ndarray:
        """(len(prompts), dim) projected text embeddings."""
        ...

    def encode_image(
        self, path: Path, windows: Sequence[np.ndarray]
    ) -> tuple[np.ndarray, list[np.ndarray]]:
        """Projected whole-image embedding (dim,) and, per window set, (n_windows, dim)."""
        ...


class HfClipEncoder:
    """CLIP ViT-B/16 from transformers on CPU; local Hugging Face cache first."""

    def __init__(self, device: str = "cpu", model_id: str = WINCLIP_MODEL_ID) -> None:
        self.model_id = model_id
        self._device_name = device
        self._model: Any = None
        self._tokenizer: Any = None
        self._device: Any = None
        self._lock = threading.Lock()

    @property
    def grid_size(self) -> int:
        return WINCLIP_INPUT_SIZE // WINCLIP_PATCH_SIZE

    def _ensure_model(self) -> None:
        with self._lock:
            if self._model is not None:
                return
            import torch
            from transformers import CLIPModel, CLIPTokenizer

            torch.manual_seed(0)
            self._device = torch.device(self._device_name)
            try:
                model = CLIPModel.from_pretrained(self.model_id, local_files_only=True)
                tokenizer = CLIPTokenizer.from_pretrained(self.model_id, local_files_only=True)
            except OSError:
                model = CLIPModel.from_pretrained(self.model_id)
                tokenizer = CLIPTokenizer.from_pretrained(self.model_id)
            model.eval().to(self._device)
            self._model, self._tokenizer = model, tokenizer

    def encode_text(self, prompts: Sequence[str]) -> np.ndarray:
        import torch

        self._ensure_model()
        inputs = self._tokenizer(list(prompts), padding=True, return_tensors="pt")
        with torch.no_grad():
            pooled = self._model.text_model(
                input_ids=inputs["input_ids"].to(self._device),
                attention_mask=inputs["attention_mask"].to(self._device),
            ).pooler_output
            return self._model.text_projection(pooled).cpu().numpy().astype(np.float64)

    def _pixels(self, path: Path) -> Any:
        import torch

        with Image.open(path) as img:
            rgb = img.convert("RGB").resize(
                (WINCLIP_INPUT_SIZE, WINCLIP_INPUT_SIZE), Image.Resampling.BICUBIC
            )
            arr = np.asarray(rgb, dtype=np.float32) / 255.0
        arr = (arr - np.asarray(CLIP_MEAN, dtype=np.float32)) / np.asarray(
            CLIP_STD, dtype=np.float32
        )
        return torch.from_numpy(arr.transpose(2, 0, 1)).unsqueeze(0).to(self._device)

    def _project(self, tokens: Any) -> np.ndarray:
        vision = self._model.vision_model
        hidden = vision.encoder(inputs_embeds=tokens).last_hidden_state
        pooled = vision.post_layernorm(hidden[:, 0, :])
        return self._model.visual_projection(pooled).cpu().numpy().astype(np.float64)

    def encode_image(
        self, path: Path, windows: Sequence[np.ndarray]
    ) -> tuple[np.ndarray, list[np.ndarray]]:
        import torch

        self._ensure_model()
        vision = self._model.vision_model
        with torch.no_grad():
            tokens = vision.pre_layrnorm(vision.embeddings(pixel_values=self._pixels(path)))
            whole = self._project(tokens)[0]
            per_scale: list[np.ndarray] = []
            for idx in windows:
                patches = tokens[0, 1 + torch.from_numpy(idx), :]  # (n_windows, k*k, dim)
                cls = tokens[:, :1, :].expand(patches.shape[0], -1, -1)
                per_scale.append(self._project(torch.cat([cls, patches], dim=1)))
        return whole, per_scale


class WinClipScorer:
    """Zero-shot image anomaly score in [0, 1]; the class name comes from the category."""

    scorer_id = WINCLIP_SCORER_ID

    def __init__(
        self,
        encoder: ClipEncoder | None = None,
        *,
        scales: Sequence[int] = WINCLIP_SCALES,
        temperature: float = WINCLIP_TEMPERATURE,
    ) -> None:
        self._encoder: ClipEncoder = encoder if encoder is not None else HfClipEncoder()
        self._scales = tuple(scales)
        self._temperature = temperature
        self._text: dict[str, np.ndarray] = {}
        self._windows: list[np.ndarray] | None = None

    def text_embeddings(self, category: str) -> np.ndarray:
        """(2, dim): mean normalized prompt embedding of the normal and the anomalous class."""
        cached = self._text.get(category)
        if cached is None:
            normal, anomalous = compositional_prompts(object_name(category))
            classes = [
                _normalize(_normalize(self._encoder.encode_text(prompts)).mean(axis=0))
                for prompts in (normal, anomalous)
            ]
            cached = self._text[category] = np.stack(classes)
        return cached

    def score(self, query: Path, category: str, references: Sequence[Path] = ()) -> float:
        del references  # zero-shot: no good references
        grid = self._encoder.grid_size
        if self._windows is None:
            self._windows = [sliding_windows(grid, size) for size in self._scales]
        text = self.text_embeddings(category)
        whole, per_scale = self._encoder.encode_image(query, self._windows)
        global_score = float(anomalous_probability(whole, text, self._temperature)[0])
        maps = [
            harmonic_aggregation(
                anomalous_probability(embeddings, text, self._temperature), windows, grid
            )
            for embeddings, windows in zip(per_scale, self._windows, strict=True)
        ]
        return image_score(global_score, maps)


__all__ = [
    "ANOMALOUS_STATES",
    "NORMAL_STATES",
    "TEMPLATES",
    "WINCLIP_MODEL_ID",
    "WINCLIP_SCALES",
    "WINCLIP_SCORER_ID",
    "WINCLIP_THRESHOLD",
    "ClipEncoder",
    "HfClipEncoder",
    "WinClipScorer",
    "anomalous_probability",
    "compositional_prompts",
    "harmonic_aggregation",
    "image_score",
    "object_name",
    "sliding_windows",
]
