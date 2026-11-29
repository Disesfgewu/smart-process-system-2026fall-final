"""LLM provider registry value objects: provider specs, the current selection, API options."""

from __future__ import annotations

from collections.abc import Callable
from typing import Literal

from pydantic import ConfigDict, Field, model_validator

from src.schemas.common import _FrozenModel

NAME_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$"
ModelRole = Literal["complex", "simple"]
ReasonerMode = Literal["rule", "llm"]
# How a provider receives the reasoning effort: as the ``{effort}`` command placeholder
# ("flag"), or folded into the model id as ``<model>-<effort>`` ("model_name").
EffortMode = Literal["flag", "model_name"]
_MODEL_ID_BY_EFFORT_MODE: dict[EffortMode, Callable[[str, str], str]] = {
    "flag": lambda model, _effort: model,
    "model_name": lambda model, effort: f"{model}-{effort}",
}


class _StrictFrozenModel(_FrozenModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class ProviderModel(_StrictFrozenModel):
    """One model a provider offers, the task roles it may serve, and its efforts.

    ``efforts`` narrows the provider's efforts for this model (None: all of them).
    """

    name: str = Field(pattern=NAME_PATTERN)
    label: str = Field(min_length=1, max_length=80)
    roles: tuple[ModelRole, ...] = Field(min_length=1)
    efforts: tuple[str, ...] | None = Field(default=None, min_length=1)


class LlmSelection(_StrictFrozenModel):
    """The active provider, its complex/simple-task models, and the reasoning effort."""

    provider: str = Field(pattern=NAME_PATTERN)
    complex_model: str = Field(pattern=NAME_PATTERN)
    simple_model: str = Field(pattern=NAME_PATTERN)
    effort: str = Field(pattern=NAME_PATTERN)


class ModelIdentity(_StrictFrozenModel):
    """Who answers a VLM check: provider, the model name the CLI actually receives, effort."""

    provider: str = Field(pattern=NAME_PATTERN)
    model_name: str = Field(min_length=1, max_length=128)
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

    ``effort_mode`` "flag" requires the ``{effort}`` placeholder; "model_name" forbids it and
    sends ``<model>-<effort>`` as ``{modelName}`` instead (see :meth:`model_id`).
    """

    name: str = Field(pattern=NAME_PATTERN)
    label: str = Field(min_length=1, max_length=80)
    protocol: Literal["cli"] = "cli"
    command: tuple[str, ...] = Field(min_length=1)
    effort_mode: EffortMode = "flag"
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
        for m in self.models:
            efforts = m.efforts or ()
            if len(set(efforts)) != len(efforts) or not set(efforts) <= set(self.efforts):
                raise ValueError(
                    f"provider {self.name!r} model {m.name!r} efforts must be distinct "
                    f"and among {', '.join(self.efforts)}"
                )
        has_flag = any("{effort}" in token for token in self.command)
        if has_flag != (self.effort_mode == "flag"):
            raise ValueError(
                f"provider {self.name!r}: effort_mode {self.effort_mode!r} disagrees with the "
                "command ('flag' needs the {effort} placeholder, 'model_name' forbids it)"
            )
        return self

    def model(self, name: str) -> ProviderModel | None:
        return next((m for m in self.models if m.name == name), None)

    def efforts_for(self, model: ProviderModel) -> tuple[str, ...]:
        """The efforts ``model`` supports (its own list, else the provider's)."""
        return model.efforts or self.efforts

    def model_id(self, name: str, effort: str) -> str:
        """The model name the CLI receives as ``{modelName}`` for this effort."""
        return _MODEL_ID_BY_EFFORT_MODE[self.effort_mode](name, effort)

    def canonical_model_name(self, name: str) -> str:
        """Map a rendered model id (e.g. a legacy ``gemini-4-neon-high``) to its model name.

        Names the provider lists, and names that are no model's id, are returned unchanged.
        """
        if self.model(name) is not None:
            return name
        return next(
            (
                m.name
                for m in self.models
                for effort in self.efforts_for(m)
                if self.model_id(m.name, effort) == name
            ),
            name,
        )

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
    """GET /api/llm: every provider (with CLI availability), the selection, and the mode.

    ``model_ids``: the model name the CLI actually receives for each role of the selection.
    """

    reasoner_mode: ReasonerMode
    providers: tuple[ProviderOption, ...]
    selection: LlmSelection | None = None
    model_ids: dict[ModelRole, str] | None = None


__all__ = [
    "NAME_PATTERN",
    "EffortMode",
    "LlmOptions",
    "LlmSelection",
    "ModelIdentity",
    "ModelRole",
    "ProviderDefault",
    "ProviderModel",
    "ProviderOption",
    "ProviderSpec",
    "ProvidersConfig",
    "ReasonerMode",
]
