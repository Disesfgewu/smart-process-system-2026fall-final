"""LLM provider registry value objects: provider specs, the current selection, API options."""

from __future__ import annotations

from typing import Literal

from pydantic import ConfigDict, Field, model_validator

from src.schemas.common import _FrozenModel

NAME_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$"
ModelRole = Literal["complex", "simple"]
ReasonerMode = Literal["rule", "llm"]


class _StrictFrozenModel(_FrozenModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class ProviderModel(_StrictFrozenModel):
    """One model a provider offers and the task roles it may serve."""

    name: str = Field(pattern=NAME_PATTERN)
    label: str = Field(min_length=1, max_length=80)
    roles: tuple[ModelRole, ...] = Field(min_length=1)


class LlmSelection(_StrictFrozenModel):
    """The active provider, its complex/simple-task models, and the reasoning effort."""

    provider: str = Field(pattern=NAME_PATTERN)
    complex_model: str = Field(pattern=NAME_PATTERN)
    simple_model: str = Field(pattern=NAME_PATTERN)
    effort: str = Field(pattern=NAME_PATTERN)


class ProviderDefault(_StrictFrozenModel):
    """A provider's default models and effort (the provider name is implied)."""

    complex_model: str = Field(pattern=NAME_PATTERN)
    simple_model: str = Field(pattern=NAME_PATTERN)
    effort: str = Field(pattern=NAME_PATTERN)


class ProviderSpec(_StrictFrozenModel):
    """One registry entry of config/providers.json.

    ``command`` is an argv template (never run through a shell). Allowed placeholders:
    ``{prompt}``, ``{modelName}`` (left for CliLlmRouter), ``{effort}`` and ``{storageDir}``
    (substituted by ProviderRegistry). Tokens may not hold absolute paths.
    """

    name: str = Field(pattern=NAME_PATTERN)
    label: str = Field(min_length=1, max_length=80)
    protocol: Literal["cli"] = "cli"
    command: tuple[str, ...] = Field(min_length=1)
    timeout: float = Field(default=180.0, gt=0.0, allow_inf_nan=False)
    max_input_tokens: int = Field(default=200_000, gt=0)
    max_output_tokens: int = Field(default=16_384, gt=0)
    models: tuple[ProviderModel, ...] = Field(min_length=1)
    efforts: tuple[str, ...] = Field(min_length=1)
    default: ProviderDefault

    @model_validator(mode="after")
    def _check_names(self) -> ProviderSpec:
        names = [m.name for m in self.models]
        if len(set(names)) != len(names):
            raise ValueError(f"provider {self.name!r} lists a model twice")
        if len(set(self.efforts)) != len(self.efforts):
            raise ValueError(f"provider {self.name!r} lists an effort twice")
        return self

    def model(self, name: str) -> ProviderModel | None:
        return next((m for m in self.models if m.name == name), None)

    def default_selection(self) -> LlmSelection:
        return LlmSelection(provider=self.name, **self.default.model_dump())


class ProvidersConfig(_StrictFrozenModel):
    """The whole of config/providers.json."""

    default_provider: str = Field(pattern=NAME_PATTERN)
    providers: tuple[ProviderSpec, ...] = Field(min_length=1)


class ProviderOption(_FrozenModel):
    """Public view of one provider for the settings panel (no command template)."""

    name: str
    label: str
    available: bool
    models: tuple[ProviderModel, ...]
    efforts: tuple[str, ...]
    default: LlmSelection


class LlmOptions(_FrozenModel):
    """GET /api/llm: every provider (with CLI availability), the selection, and the mode."""

    reasoner_mode: ReasonerMode
    providers: tuple[ProviderOption, ...]
    selection: LlmSelection | None = None


__all__ = [
    "NAME_PATTERN",
    "LlmOptions",
    "LlmSelection",
    "ModelRole",
    "ProviderDefault",
    "ProviderModel",
    "ProviderOption",
    "ProviderSpec",
    "ProvidersConfig",
    "ReasonerMode",
]
