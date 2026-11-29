"""DINOv2-base encoder shared by image indexing and the vision benchmarks (lazy torch import).

The model is loaded from the local Hugging Face cache first (``local_files_only``) and only
downloaded when it is missing. Images are resized to 224x224 (bicubic) and ImageNet-normalized.
"""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

DINOV2_MODEL_ID = "facebook/dinov2-base"
DINOV2_INPUT_SIZE = 224
DINOV2_PATCH_SIZE = 14
IMAGENET_MEAN = (0.485, 0.456, 0.406)
IMAGENET_STD = (0.229, 0.224, 0.225)


class DinoV2Encoder:
    """Loads DINOv2 once and returns its tokens: L2-normalized CLS vector or patch features."""

    def __init__(self, device: str = "cpu", model_id: str = DINOV2_MODEL_ID) -> None:
        self.model_id = model_id
        self._device_name = device
        self._model: Any = None
        self._device: Any = None
        self._lock = threading.Lock()

    @property
    def grid_size(self) -> int:
        return DINOV2_INPUT_SIZE // DINOV2_PATCH_SIZE

    def _ensure_model(self) -> None:
        with self._lock:
            if self._model is not None:
                return
            import torch
            from transformers import AutoModel

            torch.manual_seed(0)
            self._device = torch.device(self._device_name)
            try:
                model = AutoModel.from_pretrained(self.model_id, local_files_only=True)
            except OSError:
                model = AutoModel.from_pretrained(self.model_id)
            model.eval().to(self._device)
            dummy = torch.zeros(
                (1, 3, DINOV2_INPUT_SIZE, DINOV2_INPUT_SIZE), device=self._device
            )
            with torch.no_grad():
                _ = model(pixel_values=dummy)
            self._model = model

    def _hidden_states(self, path: Path) -> tuple[Any, tuple[int, int]]:
        """Last hidden state (1, 1 + patches, dim) of one image and its original size."""
        import torch

        self._ensure_model()
        with Image.open(path) as img:
            orig_size = img.size
            rgb = img.convert("RGB").resize(
                (DINOV2_INPUT_SIZE, DINOV2_INPUT_SIZE), Image.Resampling.BICUBIC
            )
            arr = np.asarray(rgb, dtype=np.float32) / 255.0
        arr = (arr - np.asarray(IMAGENET_MEAN, dtype=np.float32)) / np.asarray(
            IMAGENET_STD, dtype=np.float32
        )
        tensor = torch.from_numpy(arr.transpose(2, 0, 1)).unsqueeze(0).to(self._device)
        with torch.no_grad():
            return self._model(pixel_values=tensor).last_hidden_state, orig_size

    def patch_features(self, path: Path) -> tuple[np.ndarray, tuple[int, int]]:
        """L2-normalized patch tokens (grid_size**2, dim) and the image's original size."""
        import torch.nn.functional as F

        hidden, orig_size = self._hidden_states(path)
        patches = F.normalize(hidden[0, 1:, :], p=2, dim=-1)
        return patches.cpu().numpy().astype(np.float32), orig_size

    def embed(self, path: Path) -> list[float]:
        """L2-normalized CLS vector (768 dims for dinov2-base)."""
        import torch.nn.functional as F

        hidden, _orig_size = self._hidden_states(path)
        cls = F.normalize(hidden[0, 0, :], p=2, dim=-1)
        return [float(v) for v in cls.cpu().numpy().astype(np.float64)]


__all__ = [
    "DINOV2_INPUT_SIZE",
    "DINOV2_MODEL_ID",
    "IMAGENET_MEAN",
    "IMAGENET_STD",
    "DinoV2Encoder",
]
