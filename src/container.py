"""Lazy dependency-injection container assembling repositories and service backends."""

from __future__ import annotations

from functools import cached_property
from typing import TYPE_CHECKING

from src.core.config import Settings

if TYPE_CHECKING:
    from src.db.repos import Repositories
    from src.services.embedding.base import Embedder
    from src.services.llm.providers import ProviderRegistry
    from src.services.llm.reasoner import Reasoner
    from src.services.vision.registry import VisionRegistry


class Container:
    """Lazy assembly container for EvoSkill-MCP runtime dependencies.

    Each cached property performs its module import on first access so lightweight
    commands (such as `mcp` and `seed`) never import `src.services.llm`, `faiss`,
    or `torch` unless explicitly requested.
    """

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    @property
    def settings(self) -> Settings:
        return self._settings

    def with_llm_reasoner(self) -> Container:
        """A fresh container whose reasoner is the LLM one: VLM jobs always use the online path."""
        return Container(self._settings.model_copy(update={"reasoner": "llm"}))

    @cached_property
    def repo(self) -> Repositories:
        from src.db.repos import Repositories

        return Repositories(self._settings.database_url)

    @cached_property
    def embedder(self) -> Embedder:
        from src.services.embedding.factory import get_embedder

        return get_embedder(self._settings)

    @cached_property
    def provider_registry(self) -> ProviderRegistry:
        from src.services.llm.providers import ProviderRegistry

        return ProviderRegistry.from_settings(self._settings)

    @cached_property
    def reasoner(self) -> Reasoner:
        """RuleReasoner, or (reasoner=llm) a SwitchableReasoner over provider_registry."""
        from src.services.llm.reasoner import get_reasoner

        if self._settings.reasoner == "rule":
            return get_reasoner(self._settings)
        return get_reasoner(self._settings, self.provider_registry)

    @cached_property
    def vision_registry(self) -> VisionRegistry:
        from src.services.vision.registry import VisionRegistry

        return VisionRegistry(self._settings)

    async def aclose(self) -> None:
        """Close any already-instantiated async resources without triggering lazy loads."""
        reasoner = self.__dict__.pop("reasoner", None)
        if reasoner is not None:
            await reasoner.aclose()
