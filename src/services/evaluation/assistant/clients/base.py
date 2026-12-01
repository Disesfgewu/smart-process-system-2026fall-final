"""The model-client interface of the assistant benchmark, and the subprocess seam."""

from __future__ import annotations

import asyncio
import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, ClassVar, Protocol

from src.services.evaluation.assistant.tasks import ApprovalPolicy


@dataclass(frozen=True)
class ClientRequest:
    run_key: str
    system_prompt: str
    prompt: str
    policy: ApprovalPolicy


@dataclass(frozen=True)
class ClientResult:
    answer: str
    error: str | None = None
    # What the client itself saw (debugging only; scoring reads the server's audit rows).
    client_tool_calls: list[dict[str, Any]] = field(default_factory=list)
    raw: str = ""


class AssistantClient(Protocol):
    """One model under test. ``supports_elicitation`` decides whether write tasks run under
    approve/decline or once under ``unavailable``; ``marker`` (if any) is the MCP client name
    the server will record as ``router_backend`` for this run."""

    name: ClassVar[str]
    model: str
    supports_elicitation: bool

    def marker(self, run_key: str) -> str | None: ...

    async def run(self, request: ClientRequest) -> ClientResult: ...


@dataclass(frozen=True)
class ProcessOutput:
    returncode: int | None
    stdout: str
    stderr: str
    timed_out: bool = False


class SubprocessRunner(Protocol):
    async def __call__(
        self,
        argv: Sequence[str],
        *,
        cwd: Path,
        timeout_s: float,
        env: Mapping[str, str] | None = None,
    ) -> ProcessOutput: ...


async def run_subprocess(
    argv: Sequence[str],
    *,
    cwd: Path,
    timeout_s: float,
    env: Mapping[str, str] | None = None,
) -> ProcessOutput:
    """argv without a shell; stdin closed; killed on timeout."""
    proc = await asyncio.create_subprocess_exec(
        *argv,
        cwd=str(cwd),
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env=dict(env) if env is not None else dict(os.environ),
    )
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout=timeout_s)
    except TimeoutError:
        proc.kill()
        out, err = await proc.communicate()
        return ProcessOutput(None, out.decode(errors="replace"), err.decode(errors="replace"),
                             timed_out=True)
    return ProcessOutput(proc.returncode, out.decode(errors="replace"),
                         err.decode(errors="replace"))


__all__ = [
    "AssistantClient",
    "ClientRequest",
    "ClientResult",
    "ProcessOutput",
    "SubprocessRunner",
    "run_subprocess",
]
