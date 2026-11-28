"""CLI/API dual-track LLM router extending disesfgewuAgent.llmRouter."""

from __future__ import annotations

import asyncio
import logging
import os
import signal
from typing import Any

from disesfgewuAgent.llmRouter import llmRouter

from src.core.errors import BackendError, ValidationError

logger = logging.getLogger(__name__)

DEFAULT_CLI_TIMEOUT: float = 120.0
_TERMINATE_DRAIN_TIMEOUT: float = 2.0
_DEFAULT_CLI_MAX_INPUT_TOKENS = 128000
_DEFAULT_CLI_MAX_OUTPUT_TOKENS = 8192


def _render_cli_command(
    raw_command: list[str],
    model_name: str,
    prompt: str,
) -> tuple[list[str], bytes | None]:
    """Substitute placeholders in a CLI argv template without touching a shell.

    `{modelName}` is replaced in all command tokens. If any token contains
    `{prompt}`, the prompt is passed via argv and stdin is closed; otherwise the
    prompt is encoded as UTF-8 and sent via stdin.
    """
    uses_prompt_arg = False
    rendered: list[str] = []
    for token in raw_command:
        if "{prompt}" in token:
            uses_prompt_arg = True
            pieces = token.split("{prompt}")
            rendered.append(prompt.join(p.replace("{modelName}", model_name) for p in pieces))
        else:
            rendered.append(token.replace("{modelName}", model_name))
    stdin_bytes = None if uses_prompt_arg else prompt.encode("utf-8")
    return rendered, stdin_bytes


async def _terminate_process(
    proc: asyncio.subprocess.Process,
    drain_timeout: float = _TERMINATE_DRAIN_TIMEOUT,
) -> None:
    """Force-terminate the subprocess process group and reap/drain with bounded timeout."""
    if proc.pid is not None:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        except (AttributeError, PermissionError, OSError):
            if proc.returncode is None:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
    elif proc.returncode is None:
        try:
            proc.kill()
        except ProcessLookupError:
            pass

    if proc.stdin is not None:
        try:
            proc.stdin.close()
        except Exception:
            pass

    try:
        await asyncio.wait_for(proc.communicate(), timeout=drain_timeout)
    except (TimeoutError, Exception):
        for stream in (proc.stdin, proc.stdout, proc.stderr):
            transport = getattr(stream, "_transport", None)
            if transport is not None:
                transport.close()
        try:
            await asyncio.wait_for(proc.wait(), timeout=drain_timeout)
        except (TimeoutError, Exception):
            pass


class CliLlmRouter(llmRouter):
    """Extension of disesfgewuAgent.llmRouter adding subprocess-based `cli` protocol."""

    def __init__(
        self,
        config: list[dict[str, Any]] | str | os.PathLike[str],
        priority: str = "",
        complexityThreshold: int = 4000,
        default_timeout: float = DEFAULT_CLI_TIMEOUT,
    ) -> None:
        self._default_timeout = float(default_timeout)
        self.last_protocol: str | None = None
        self.last_model: str | None = None
        super().__init__(
            config,
            priority=priority,
            complexityThreshold=complexityThreshold,
        )

    def decompose(self, api: list[dict[str, Any]], priority: str = "") -> dict[str, Any]:
        normalized: list[dict[str, Any]] = []
        for item in api:
            copy = dict(item)
            if copy.get("protocol") == "cli":
                copy.setdefault("endpointUrl", "")
                copy.setdefault("maxInputToken", _DEFAULT_CLI_MAX_INPUT_TOKENS)
                copy.setdefault("maxOutputToken", _DEFAULT_CLI_MAX_OUTPUT_TOKENS)
            normalized.append(copy)

        result = super().decompose(normalized, priority)
        models = result["models"]

        for item in api:
            model_name = item["modelName"]
            entry = models[model_name]
            if "command" in item:
                raw_cmd = item["command"]
                if (
                    not isinstance(raw_cmd, list)
                    or not raw_cmd
                    or not all(isinstance(part, str) and part != "" for part in raw_cmd)
                ):
                    raise ValidationError(
                        f"Model '{model_name}' requires 'command' to be a non-empty list[str]"
                    )
                entry["command"] = list(raw_cmd)
            if "timeout" in item and item["timeout"] is not None:
                try:
                    timeout_val = float(item["timeout"])
                except (TypeError, ValueError) as exc:
                    raise ValidationError(
                        f"Model '{model_name}' has invalid timeout: {item['timeout']!r}"
                    ) from exc
                if timeout_val <= 0:
                    raise ValidationError(
                        f"Model '{model_name}' timeout must be positive, got {timeout_val}"
                    )
                entry["timeout"] = timeout_val

        return result

    @property
    def backend(self) -> str:
        """Return 'cli' or 'api' reflecting the last used (or default primary) protocol."""
        protocol = self.last_protocol
        if protocol is None:
            models = self._api.get("models", {})
            if not models:
                return "api"
            priority_list = self._getPriorityList("", isComplex=True)
            first_name = priority_list[0] if priority_list else next(iter(models))
            protocol = models[first_name].get("protocol", "openai")
        return "cli" if protocol == "cli" else "api"

    async def _callLLM(self, api: dict[str, Any], inputStr: str, jsonMode: bool = False) -> str:
        protocol = api.get("protocol", "openai")
        if protocol == "cli":
            result = await self._callCli(api, inputStr, jsonMode)
        else:
            result = await super()._callLLM(api, inputStr, jsonMode)
        self.last_protocol = protocol
        self.last_model = api.get("modelName")
        return result

    async def _callCli(self, api: dict[str, Any], inputStr: str, jsonMode: bool = False) -> str:
        del jsonMode  # CLI tools do not use HTTP response_format flags; prompt drives structure.
        raw_command = api.get("command")
        if not isinstance(raw_command, list) or not raw_command:
            raise BackendError(
                f"CLI model '{api.get('modelName')}' is missing a valid 'command' list"
            )

        model_name = str(api["modelName"])
        timeout = float(api.get("timeout", self._default_timeout))
        argv, stdin_bytes = _render_cli_command(raw_command, model_name, inputStr)
        stdin_pipe = (
            asyncio.subprocess.DEVNULL if stdin_bytes is None else asyncio.subprocess.PIPE
        )

        try:
            proc = await asyncio.create_subprocess_exec(
                *argv,
                stdin=stdin_pipe,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                start_new_session=True,
            )
        except OSError as exc:
            logger.warning("Failed to start CLI model '%s' (%s): %s", model_name, argv[0], exc)
            raise BackendError(f"CLI command '{argv[0]}' failed to start: {exc}") from exc

        try:
            stdout_bytes, stderr_bytes = await asyncio.wait_for(
                proc.communicate(input=stdin_bytes),
                timeout=timeout,
            )
        except TimeoutError as exc:
            await _terminate_process(proc)
            logger.warning("CLI model '%s' timed out after %.2fs", model_name, timeout)
            raise BackendError(
                f"CLI model '{model_name}' timed out after {timeout:.2f}s"
            ) from exc
        except asyncio.CancelledError:
            await _terminate_process(proc)
            raise

        if proc.returncode != 0:
            stderr_text = stderr_bytes.decode("utf-8", errors="replace").strip()
            logger.warning(
                "CLI model '%s' exited with code %s: %s",
                model_name,
                proc.returncode,
                stderr_text,
            )
            raise BackendError(
                f"CLI model '{model_name}' exited with code {proc.returncode}: {stderr_text}"
            )

        output = stdout_bytes.decode("utf-8", errors="replace").strip()
        if not output:
            raise BackendError(f"CLI model '{model_name}' returned empty output")
        return output
