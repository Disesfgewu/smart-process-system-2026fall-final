"""Reasoner factory registry: ``get_reasoner`` builds the configured strategy."""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from src.core.config import Settings, get_settings
from src.core.errors import ValidationError
from src.services.llm.reasoner.base import Reasoner
from src.services.llm.reasoner.llm import LlmReasoner
from src.services.llm.reasoner.rule import RuleReasoner
from src.services.llm.reasoner.switchable import SwitchableReasoner

if TYPE_CHECKING:
    from src.services.llm.providers import ProviderRegistry


def _build_rule_reasoner(_settings: Settings, _registry: ProviderRegistry | None) -> Reasoner:
    return RuleReasoner()


def _build_llm_reasoner(settings: Settings, registry: ProviderRegistry | None) -> Reasoner:
    from src.services.llm.providers import ProviderRegistry, startup_selection

    providers = registry if registry is not None else ProviderRegistry.from_settings(settings)
    return SwitchableReasoner(
        lambda selection: LlmReasoner.from_selection(providers, selection),
        startup_selection(settings, providers),
    )


_REASONER_FACTORIES: dict[str, Callable[[Settings, ProviderRegistry | None], Reasoner]] = {
    "rule": _build_rule_reasoner,
    "llm": _build_llm_reasoner,
}


def get_reasoner(
    settings: Settings | None = None,
    registry: ProviderRegistry | None = None,
) -> Reasoner:
    """Return the configured Reasoner: RuleReasoner, or a SwitchableReasoner in llm mode."""
    cfg = settings if settings is not None else get_settings()
    factory = _REASONER_FACTORIES.get(cfg.reasoner)
    if factory is None:
        raise ValidationError(f"Unknown reasoner strategy: {cfg.reasoner!r}")
    return factory(cfg, registry)
