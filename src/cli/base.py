"""The ``Command`` contract every `evoskill` subcommand implements, plus shared job helpers.

Every command imports its runtime dependencies inside ``run`` (see ``src.main``).
"""

from __future__ import annotations

import argparse
import asyncio
from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable, Sequence
from typing import TYPE_CHECKING, ClassVar

if TYPE_CHECKING:
    from src.container import Container
    from src.schemas.common import BatchStatus
    from src.schemas.llm import ModelIdentity


class Command(ABC):
    """One `evoskill` subcommand: its name, help text, arguments, and behaviour."""

    name: ClassVar[str]
    help: ClassVar[str]
    # Passthrough commands own a full argparse parser; main hands them the raw arguments.
    passthrough: ClassVar[bool] = False

    def configure(self, parser: argparse.ArgumentParser) -> None:
        """Attach subcommand-specific arguments (none by default)."""
        return None

    @abstractmethod
    def run(self, args: argparse.Namespace, container: Container) -> int:
        """Execute the subcommand and return its process exit code."""


def spec_data(args: argparse.Namespace, flags: Sequence[str]) -> dict[str, object]:
    """--spec-file JSON overridden field by field by the explicit flags."""
    import json

    from src.core.errors import ValidationError

    data: dict[str, object] = {}
    if args.spec_file is not None:
        try:
            loaded = json.loads(args.spec_file.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise ValidationError(f"Cannot read --spec-file {args.spec_file}: {exc}") from exc
        if not isinstance(loaded, dict):
            raise ValidationError("--spec-file must hold a JSON object")
        data.update(loaded)
    for flag in flags:
        value = getattr(args, flag)
        if value is not None:
            data[flag] = value
    return data


def vlm_identity(vlm: Container) -> ModelIdentity:
    """The model a VLM job's reasoner answers as (startup selection, env overrides included)."""
    from src.services.llm.providers import startup_selection

    registry = vlm.provider_registry
    return registry.identity(startup_selection(vlm.settings, registry))


async def run_cancellable[T](job: Callable[[], Awaitable[T]], *closers: Container) -> T:
    """Run a job; SIGTERM/SIGINT cancel it; the containers are closed afterwards."""
    import signal

    loop = asyncio.get_running_loop()
    task = asyncio.current_task()
    assert task is not None
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, task.cancel)
    try:
        return await job()
    finally:
        for sig in (signal.SIGTERM, signal.SIGINT):
            loop.remove_signal_handler(sig)
        for closer in closers:
            await closer.aclose()


def job_exit_code(status: BatchStatus) -> int:
    """Process exit code of a finished job: 0 completed, 130 cancelled, 1 otherwise."""
    from src.schemas.common import BatchStatus

    exit_codes = {BatchStatus.COMPLETED: 0, BatchStatus.CANCELLED: 130}
    return exit_codes.get(status, 1)


__all__ = [
    "Command",
    "job_exit_code",
    "run_cancellable",
    "spec_data",
    "vlm_identity",
]
