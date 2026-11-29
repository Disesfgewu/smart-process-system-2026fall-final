"""ProviderRegistry (config/providers.json) and persistence of the active LlmSelection.

The registry is the only place that knows how a provider is invoked. The frontend and the
API can only pick *names* out of it (provider, model, effort); command templates, flags and
paths never come from a request. Commands are argv lists run without a shell.
"""

from __future__ import annotations

import json
import logging
import re
import shutil
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any

import pydantic

from src.core.config import Settings, write_atomic
from src.core.errors import BackendError, ValidationError
from src.schemas.llm import (
    LlmOptions,
    LlmSelection,
    ModelIdentity,
    ModelRole,
    ProviderOption,
    ProvidersConfig,
    ProviderSpec,
    ReasonerMode,
)

logger = logging.getLogger(__name__)

# Placeholders a command template may use; the router fills the first two per call.
ROUTER_PLACEHOLDERS: frozenset[str] = frozenset({"prompt", "modelName"})
REGISTRY_PLACEHOLDERS: frozenset[str] = frozenset({"effort", "storageDir"})
ALLOWED_PLACEHOLDERS: frozenset[str] = ROUTER_PLACEHOLDERS | REGISTRY_PLACEHOLDERS
_PLACEHOLDER_RE = re.compile(r"\{([^{}]*)\}")

# complex-task model -> highest tier (tried first on hard tasks); simple -> lowest tier.
_ROLE_TIER: dict[ModelRole, int] = {"complex": 3, "simple": 1}

# Environment variables carrying the selection into batch/training subprocesses; they are
# exactly the Settings fields llm_provider / llm_complex_model / llm_simple_model / llm_effort.
SELECTION_ENV: dict[str, str] = {
    "provider": "EVOSKILL_LLM_PROVIDER",
    "complex_model": "EVOSKILL_LLM_COMPLEX_MODEL",
    "simple_model": "EVOSKILL_LLM_SIMPLE_MODEL",
    "effort": "EVOSKILL_LLM_EFFORT",
}


class ProviderUnavailableError(BackendError):
    """Raised when the selected provider's CLI executable is not installed."""


@dataclass(frozen=True)
class CommandPolicy:
    """What an executable's command template must and must not contain.

    ``pinned``: each flag must appear, and every occurrence must be followed by that value.
    ``required``: flags that must appear. ``forbidden``: tokens that may not appear at all,
    alone or as the name part of ``--flag=value``.
    """

    pinned: Mapping[str, str]
    required: frozenset[str]
    forbidden: frozenset[str]


# Claude Code may only read files: Read is the sole tool, no MCP, no session, no bypass.
COMMAND_POLICIES: dict[str, CommandPolicy] = {
    "claude": CommandPolicy(
        pinned={"--tools": "Read", "--allowedTools": "Read", "--add-dir": "{storageDir}"},
        required=frozenset({"--safe-mode", "--strict-mcp-config", "--no-session-persistence"}),
        forbidden=frozenset(
            {
                "--allowed-tools",
                "--disallowedTools",
                "--disallowed-tools",
                "--dangerously-skip-permissions",
                "--allow-dangerously-skip-permissions",
                "--permission-mode",
                "--mcp-config",
                "--plugin-dir",
                "--settings",
                "--agents",
                "Bash",
                "Write",
                "Edit",
                "MultiEdit",
                "NotebookEdit",
                "WebFetch",
                "WebSearch",
            }
        ),
    ),
}


def _is_absolute_path(text: str) -> bool:
    return (
        text.startswith("~")
        or PurePosixPath(text).is_absolute()
        or PureWindowsPath(text).is_absolute()
    )


def _check_token(provider: str, token: str) -> None:
    """A token may hold only allowed placeholders and no absolute path (also after ``=``)."""
    for name in _PLACEHOLDER_RE.findall(token):
        if name not in ALLOWED_PLACEHOLDERS:
            raise ValidationError(
                f"Provider {provider!r}: unknown placeholder {{{name}}} in {token!r} "
                f"(allowed: {', '.join(sorted(ALLOWED_PLACEHOLDERS))})"
            )
    for piece in (token, *token.split("=")[1:]):
        if _is_absolute_path(piece):
            raise ValidationError(
                f"Provider {provider!r}: command may not hold an absolute path ({token!r}); "
                "use the {storageDir} placeholder"
            )


def _pinned_broken(command: tuple[str, ...], flag: str, value: str) -> bool:
    """The flag is missing, followed by another value somewhere, or given as ``flag=...``."""
    positions = [i for i, token in enumerate(command) if token == flag]
    return (
        not positions
        or any(command[i + 1 : i + 2] != (value,) for i in positions)
        or any(token.startswith(flag + "=") for token in command)
    )


def _check_policy(
    provider: str, executable: str, command: tuple[str, ...], policy: CommandPolicy
) -> None:
    for flag, value in policy.pinned.items():
        if _pinned_broken(command, flag, value):
            raise ValidationError(
                f"Provider {provider!r}: {executable} command must pass {flag} {value} "
                "(and nothing else for that flag)"
            )
    missing = sorted(policy.required.difference(command))
    if missing:
        raise ValidationError(
            f"Provider {provider!r}: {executable} command must contain {', '.join(missing)}"
        )
    # A forbidden flag is refused both as "--flag value" and as "--flag=value".
    bad = sorted(
        token
        for token in command
        if token in policy.forbidden or token.partition("=")[0] in policy.forbidden
    )
    if bad:
        raise ValidationError(
            f"Provider {provider!r}: {executable} command may not contain {', '.join(bad)}"
        )


def validate_command_template(spec: ProviderSpec) -> None:
    """Reject unknown placeholders, absolute paths, and templates breaking a CommandPolicy."""
    command = spec.command
    executable = command[0]
    if "{" in executable or "/" in executable or "\\" in executable:
        raise ValidationError(
            f"Provider {spec.name!r}: command[0] must be a bare executable name, "
            f"got {executable!r}"
        )
    for token in command:
        _check_token(spec.name, token)
    policy = COMMAND_POLICIES.get(executable)
    if policy is not None:
        _check_policy(spec.name, executable, command, policy)


class ProviderRegistry:
    """Registry + Factory over config/providers.json.

    Validates the file and selections, renders a selection into the CliLlmRouter model
    list (``{effort}`` and ``{storageDir}`` substituted; ``{prompt}``/``{modelName}`` kept for
    the router, whose model names already carry the effort under ``effort_mode`` "model_name"),
    and reports whether each provider's CLI is installed. Selections naming a rendered model
    id (``gemini-4-neon-high``) are mapped to the model name (``gemini-4-neon``).
    """

    def __init__(
        self,
        config: ProvidersConfig,
        *,
        storage_dir: Path,
        which: Callable[[str], str | None] = shutil.which,
    ) -> None:
        names = [spec.name for spec in config.providers]
        if len(set(names)) != len(names):
            raise ValidationError("providers.json lists a provider name twice")
        self._specs: dict[str, ProviderSpec] = {spec.name: spec for spec in config.providers}
        if config.default_provider not in self._specs:
            raise ValidationError(
                f"providers.json default_provider {config.default_provider!r} is not a provider"
            )
        for spec in config.providers:
            validate_command_template(spec)
            self._check_selection(spec.default_selection())
        self._default_provider = config.default_provider
        self._storage_dir = storage_dir
        self._which = which

    @classmethod
    def from_data(
        cls,
        data: Any,
        *,
        storage_dir: Path,
        which: Callable[[str], str | None] = shutil.which,
    ) -> ProviderRegistry:
        try:
            config = ProvidersConfig.model_validate(data)
        except pydantic.ValidationError as exc:
            raise ValidationError(f"Invalid providers config: {exc}") from exc
        return cls(config, storage_dir=storage_dir, which=which)

    @classmethod
    def load(
        cls,
        path: Path,
        *,
        storage_dir: Path,
        which: Callable[[str], str | None] = shutil.which,
    ) -> ProviderRegistry:
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
        except FileNotFoundError as exc:
            raise ValidationError(f"Providers config file not found: {path}") from exc
        except (OSError, ValueError) as exc:
            raise ValidationError(f"Cannot read providers config {path}: {exc}") from exc
        return cls.from_data(data, storage_dir=storage_dir, which=which)

    @classmethod
    def from_settings(cls, settings: Settings) -> ProviderRegistry:
        return cls.load(settings.providers_config, storage_dir=settings.storage_dir)

    @property
    def providers(self) -> tuple[ProviderSpec, ...]:
        return tuple(self._specs.values())

    def get(self, name: str) -> ProviderSpec:
        spec = self._specs.get(name)
        if spec is None:
            raise ValidationError(
                f"Unknown LLM provider {name!r} (known: {', '.join(self._specs)})"
            )
        return spec

    def default_selection(self) -> LlmSelection:
        return self._specs[self._default_provider].default_selection()

    def _check_selection(self, selection: LlmSelection) -> LlmSelection:
        """Validate every name; rendered model ids (legacy selections) map to model names."""
        spec = self.get(selection.provider)
        selection = selection.model_copy(
            update={
                "complex_model": spec.canonical_model_name(selection.complex_model),
                "simple_model": spec.canonical_model_name(selection.simple_model),
            }
        )
        if selection.effort not in spec.efforts:
            raise ValidationError(
                f"Provider {spec.name!r} has no effort {selection.effort!r} "
                f"(allowed: {', '.join(spec.efforts)})"
            )
        for role, model_name in (
            ("complex", selection.complex_model),
            ("simple", selection.simple_model),
        ):
            model = spec.model(model_name)
            if model is None:
                raise ValidationError(
                    f"Provider {spec.name!r} has no model {model_name!r} "
                    f"(known: {', '.join(m.name for m in spec.models)})"
                )
            if role not in model.roles:
                raise ValidationError(
                    f"Model {model_name!r} of provider {spec.name!r} cannot serve {role} tasks"
                )
            efforts = spec.efforts_for(model)
            if selection.effort not in efforts:
                raise ValidationError(
                    f"Model {model_name!r} of provider {spec.name!r} has no effort "
                    f"{selection.effort!r} (allowed: {', '.join(efforts)})"
                )
        return selection

    def validate(self, selection: LlmSelection | Mapping[str, Any]) -> LlmSelection:
        """Return the selection if every name is in the registry; else ValidationError."""
        if not isinstance(selection, LlmSelection):
            try:
                selection = LlmSelection.model_validate(selection)
            except pydantic.ValidationError as exc:
                raise ValidationError(f"Invalid LLM selection: {exc}") from exc
        return self._check_selection(selection)

    def is_available(self, name: str) -> bool:
        """True when the provider's CLI executable is on PATH."""
        return self._which(self.get(name).command[0]) is not None

    def require_available(self, name: str) -> None:
        spec = self.get(name)
        if not self.is_available(name):
            raise ProviderUnavailableError(
                f"LLM provider {name!r} is unavailable: CLI {spec.command[0]!r} is not installed"
            )

    def render_command(self, provider: str, effort: str) -> list[str]:
        """Substitute {effort} (flag effort_mode) and {storageDir}; keep {prompt}/{modelName}."""
        spec = self.get(provider)
        if effort not in spec.efforts:
            raise ValidationError(f"Provider {provider!r} has no effort {effort!r}")
        values = {"effort": effort, "storageDir": str(self._storage_dir.resolve())}
        rendered: list[str] = []
        for token in spec.command:
            for key, value in values.items():
                token = token.replace("{" + key + "}", value)
            rendered.append(token)
        return rendered

    def model_ids(self, selection: LlmSelection) -> dict[ModelRole, str]:
        """The model name the CLI receives for each role (see ProviderSpec.model_id)."""
        selection = self.validate(selection)
        spec = self.get(selection.provider)
        return {
            "complex": spec.model_id(selection.complex_model, selection.effort),
            "simple": spec.model_id(selection.simple_model, selection.effort),
        }

    def identity(self, selection: LlmSelection) -> ModelIdentity:
        """Who answers visual checks under this selection (the complex model's CLI id)."""
        selection = self.validate(selection)
        return ModelIdentity(
            provider=selection.provider,
            model_name=self.model_ids(selection)["complex"],
            effort=selection.effort,
        )

    def router_config(self, selection: LlmSelection) -> list[dict[str, Any]]:
        """CliLlmRouter model list: the complex model at tier 3, the simple one at tier 1."""
        selection = self.validate(selection)
        spec = self.get(selection.provider)
        command = self.render_command(spec.name, selection.effort)
        ids = self.model_ids(selection)
        roles: dict[str, ModelRole] = {ids["complex"]: "complex"}
        roles.setdefault(ids["simple"], "simple")
        return [
            {
                "provider": spec.name,
                "protocol": spec.protocol,
                "modelName": model_name,
                "endpointUrl": "",
                "command": list(command),
                "maxInputToken": spec.max_input_tokens,
                "maxOutputToken": spec.max_output_tokens,
                "timeout": spec.timeout,
                "tier": _ROLE_TIER[role],
            }
            for model_name, role in roles.items()
        ]

    def options(self, mode: ReasonerMode, selection: LlmSelection | None) -> LlmOptions:
        return LlmOptions(
            reasoner_mode=mode,
            selection=selection,
            model_ids=self.model_ids(selection) if selection is not None else None,
            providers=tuple(
                ProviderOption(
                    name=spec.name,
                    label=spec.label,
                    available=self.is_available(spec.name),
                    # Each model with the efforts it actually supports.
                    models=tuple(
                        m.model_copy(update={"efforts": spec.efforts_for(m)})
                        for m in spec.models
                    ),
                    efforts=spec.efforts,
                    default=spec.default_selection(),
                )
                for spec in self._specs.values()
            ),
        )


class LlmSelectionStore:
    """Reads and atomically writes the persisted selection (Settings.llm_selection_file)."""

    def __init__(self, path: Path) -> None:
        self._path = Path(path)

    @property
    def path(self) -> Path:
        return self._path

    def load(self) -> LlmSelection | None:
        """The stored selection, or None when absent or unreadable (logged)."""
        try:
            raw = self._path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return None
        except OSError as exc:
            logger.warning("Cannot read LLM selection file %s: %s", self._path, exc)
            return None
        try:
            return LlmSelection.model_validate_json(raw)
        except pydantic.ValidationError as exc:
            logger.warning("Ignoring invalid LLM selection file %s: %s", self._path, exc)
            return None

    def save(self, selection: LlmSelection) -> None:
        write_atomic(self._path, (selection.model_dump_json(indent=2) + "\n").encode("utf-8"))


def startup_selection(
    settings: Settings,
    registry: ProviderRegistry,
    store: LlmSelectionStore | None = None,
) -> LlmSelection:
    """Selection at process start: stored choice (else registry default) + env overrides.

    ``EVOSKILL_LLM_PROVIDER`` switching to another provider starts from that provider's
    defaults; ``EVOSKILL_LLM_COMPLEX_MODEL`` / ``_SIMPLE_MODEL`` / ``_EFFORT`` then override
    single fields (a rendered model id such as ``gemini-4-neon-high`` maps to its model). A
    stored selection the registry no longer accepts is ignored (logged); invalid overrides
    raise ValidationError.
    """
    store = store if store is not None else LlmSelectionStore(settings.llm_selection_file)
    base = store.load()
    if base is not None:
        try:
            base = registry.validate(base)
        except ValidationError as exc:
            logger.warning("Ignoring stored LLM selection %s: %s", store.path, exc)
            base = None
    if base is None:
        base = registry.default_selection()
    if settings.llm_provider and settings.llm_provider != base.provider:
        base = registry.get(settings.llm_provider).default_selection()
    overrides = {
        field: value
        for field, value in (
            ("complex_model", settings.llm_complex_model),
            ("simple_model", settings.llm_simple_model),
            ("effort", settings.llm_effort),
        )
        if value
    }
    return registry.validate(base.model_copy(update=overrides))


def selection_env(selection: LlmSelection) -> dict[str, str]:
    """Environment variables that make a child process start with this selection."""
    data = selection.model_dump()
    return {env: str(data[field]) for field, env in SELECTION_ENV.items()}


__all__ = [
    "ALLOWED_PLACEHOLDERS",
    "COMMAND_POLICIES",
    "SELECTION_ENV",
    "CommandPolicy",
    "LlmSelectionStore",
    "ProviderRegistry",
    "ProviderUnavailableError",
    "selection_env",
    "startup_selection",
    "validate_command_template",
]
