"""VisionBackend strategy registry and process-type resolution."""

from __future__ import annotations

from collections.abc import Callable
from functools import cache

from src.core.config import Settings
from src.core.errors import ValidationError
from src.services.vision.base import VisionBackend
from src.services.vision.patchcore import PatchCoreBackend
from src.services.vision.template import TemplateMatchBackend

BACKENDS: dict[str, Callable[[], VisionBackend]] = {
    "template": TemplateMatchBackend,
    "patchcore": PatchCoreBackend,
}


@cache
def get_backend(name: str) -> VisionBackend:
    """Return a cached VisionBackend instance by name (instantiated once per name)."""
    factory = BACKENDS.get(name)
    if factory is None:
        raise ValidationError(f"Unknown vision backend: {name!r}")
    return factory()


class VisionRegistry:
    """Single resolution point mapping a process_type to its configured VisionBackend."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    def get(self, name: str) -> VisionBackend:
        """Return the cached VisionBackend registered under name."""
        return get_backend(name)

    def resolve(self, process_type: str | None = None) -> VisionBackend:
        """Apply the per-process override, falling back to the default backend."""
        settings = self._settings
        name = (
            settings.vision_backend_by_process.get(process_type, settings.vision_backend)
            if process_type is not None
            else settings.vision_backend
        )
        return self.get(name)
