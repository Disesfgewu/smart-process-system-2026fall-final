"""Vision service package: protocol, backends, registry, and image helpers."""

from src.services.vision.base import VisionBackend, crop, draw_overlay
from src.services.vision.patchcore import PatchCoreBackend, PatchExtractor
from src.services.vision.registry import BACKENDS, VisionRegistry, get_backend
from src.services.vision.template import TemplateMatchBackend

__all__ = [
    "BACKENDS",
    "PatchCoreBackend",
    "PatchExtractor",
    "TemplateMatchBackend",
    "VisionBackend",
    "VisionRegistry",
    "crop",
    "draw_overlay",
    "get_backend",
]
