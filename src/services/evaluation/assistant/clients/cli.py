"""`claude -p` and `codex exec` clients: generated config, allow-listed argv, no shell.

claude: the only MCP server is evoskill (``--strict-mcp-config --mcp-config``), built-in
tools are off (``--tools ""``), only ``mcp__evoskill__*`` runs without a prompt, user
settings are not loaded (``--setting-sources project`` in an empty working dir) and the
generated ``--settings`` file holds one Elicitation hook answering per the run's policy.

codex: ``codex exec`` in the read-only sandbox, without the user's config.toml, with the
evoskill server added by ``-c mcp_servers.evoskill.url=...``. codex exec has no documented
way to answer an MCP elicitation, so it reports ``supports_elicitation = False``: write tasks
run once under ``unavailable`` and the server fails closed (nothing is faked).
"""

from __future__ import annotations

import json
import shlex
import tempfile
from pathlib import Path
from typing import Any, ClassVar

from src.services.evaluation.assistant.clients.base import (
    ClientRequest,
    ClientResult,
    SubprocessRunner,
    run_subprocess,
)
from src.services.evaluation.assistant.command_policy import (
    CLAUDE_ALLOWED_TOOLS,
    CLAUDE_EVAL_POLICY,
    CODEX_EVAL_POLICY,
    EVAL_SERVER_NAME,
    check_claude_mcp_config,
    check_claude_settings,
    check_eval_command,
)
from src.services.evaluation.assistant.tasks import ApprovalPolicy

_RAW_LIMIT = 20000


def elicitation_hook_output(policy: ApprovalPolicy) -> dict[str, Any]:
    """What the Elicitation hook prints: accept with the server's ``{"approved": true}`` form
    (src/api/mcp/server/common.py ``_ApprovalDecision``), otherwise decline."""
    if policy is ApprovalPolicy.APPROVE:
        return {
            "hookSpecificOutput": {
                "hookEventName": "Elicitation",
                "action": "accept",
                "content": {"approved": True},
            }
        }
    return {"hookSpecificOutput": {"hookEventName": "Elicitation", "action": "decline"}}


def claude_settings(policy: ApprovalPolicy) -> dict[str, Any]:
    command = "printf '%s\\n' " + shlex.quote(json.dumps(elicitation_hook_output(policy)))
    return {
        "hooks": {
            "Elicitation": [
                {
                    "matcher": EVAL_SERVER_NAME,
                    "hooks": [{"type": "command", "command": command}],
                }
            ]
        }
    }


def claude_mcp_config(mcp_url: str) -> dict[str, Any]:
    return {"mcpServers": {EVAL_SERVER_NAME: {"type": "http", "url": mcp_url}}}


class ClaudeCliClient:
    name: ClassVar[str] = "claude"
    supports_elicitation = True

    def __init__(
        self,
        mcp_url: str,
        model: str = "sonnet",
        *,
        max_turns: int = 12,
        timeout_s: float = 600.0,
        runner: SubprocessRunner = run_subprocess,
    ) -> None:
        self.mcp_url = mcp_url
        self.model = model
        self.max_turns = max_turns
        self.timeout_s = timeout_s
        self._runner = runner

    def marker(self, run_key: str) -> str | None:
        return None  # Claude Code names its own MCP client; attribution is by time window.

    def build_argv(
        self, request: ClientRequest, mcp_config_path: Path, settings_path: Path
    ) -> list[str]:
        argv = [
            "claude", "-p", request.prompt,
            "--model", self.model,
            "--append-system-prompt", request.system_prompt,
            "--mcp-config", str(mcp_config_path),
            "--strict-mcp-config",
            "--settings", str(settings_path),
            "--setting-sources", "project",
            "--tools", "",
            "--allowedTools", CLAUDE_ALLOWED_TOOLS,
            "--permission-prompts", "none",
            "--max-turns", str(self.max_turns),
            "--no-session-persistence",
            "--output-format", "json",
        ]
        check_eval_command(argv, CLAUDE_EVAL_POLICY)
        return argv

    async def run(self, request: ClientRequest) -> ClientResult:
        mcp_config = claude_mcp_config(self.mcp_url)
        settings = claude_settings(request.policy)
        check_claude_mcp_config(mcp_config, self.mcp_url)
        check_claude_settings(settings)
        with tempfile.TemporaryDirectory(prefix="evoskill-claude-eval-") as tmp:
            workdir = Path(tmp)
            mcp_path, settings_path = workdir / "mcp.json", workdir / "settings.json"
            mcp_path.write_text(json.dumps(mcp_config), encoding="utf-8")
            settings_path.write_text(json.dumps(settings), encoding="utf-8")
            argv = self.build_argv(request, mcp_path, settings_path)
            out = await self._runner(argv, cwd=workdir, timeout_s=self.timeout_s)
        raw = out.stdout[-_RAW_LIMIT:]
        if out.timed_out:
            return ClientResult("", error=f"timeout after {self.timeout_s}s", raw=raw)
        try:
            payload = json.loads(out.stdout)
        except ValueError:
            return ClientResult("", error=f"exit {out.returncode}: unparsable output "
                                f"({out.stderr.strip()[-300:]})", raw=raw)
        answer = str(payload.get("result") or "")
        if out.returncode != 0 or payload.get("is_error"):
            return ClientResult(answer, error=f"exit {out.returncode}: "
                                f"{payload.get('subtype', 'error')}", raw=raw)
        return ClientResult(answer, raw=raw)


class CodexCliClient:
    name: ClassVar[str] = "codex"
    supports_elicitation = False

    def __init__(
        self,
        mcp_url: str,
        model: str = "gpt-6.1-sol",
        *,
        effort: str | None = None,
        timeout_s: float = 600.0,
        tool_timeout_s: float = 600.0,
        runner: SubprocessRunner = run_subprocess,
    ) -> None:
        self.mcp_url = mcp_url
        self.model = model
        self.effort = effort
        self.timeout_s = timeout_s
        self.tool_timeout_s = tool_timeout_s
        self._runner = runner

    def marker(self, run_key: str) -> str | None:
        return None

    def build_argv(self, request: ClientRequest, workdir: Path) -> list[str]:
        argv = [
            "codex", "exec",
            "--sandbox", "read-only",
            "--skip-git-repo-check",
            "--ephemeral",
            "--ignore-user-config",
            "--color", "never",
            "--cd", str(workdir),
            "-m", self.model,
            "-c", f"mcp_servers.{EVAL_SERVER_NAME}.url={json.dumps(self.mcp_url)}",
            "-c", f"mcp_servers.{EVAL_SERVER_NAME}.tool_timeout_sec={int(self.tool_timeout_s)}",
        ]
        if self.effort:
            argv += ["-c", f"model_reasoning_effort={self.effort}"]
        argv += ["--", f"{request.system_prompt}\n\n{request.prompt}"]
        check_eval_command(argv, CODEX_EVAL_POLICY)
        return argv

    async def run(self, request: ClientRequest) -> ClientResult:
        with tempfile.TemporaryDirectory(prefix="evoskill-codex-eval-") as tmp:
            workdir = Path(tmp)
            argv = self.build_argv(request, workdir)
            out = await self._runner(argv, cwd=workdir, timeout_s=self.timeout_s)
        answer = out.stdout.strip()
        if out.timed_out:
            return ClientResult(answer, error=f"timeout after {self.timeout_s}s",
                                raw=out.stderr[-_RAW_LIMIT:])
        if out.returncode != 0:
            return ClientResult(answer, error=f"exit {out.returncode}: "
                                f"{out.stderr.strip()[-300:]}", raw=out.stderr[-_RAW_LIMIT:])
        return ClientResult(answer, raw=out.stderr[-_RAW_LIMIT:])


__all__ = [
    "ClaudeCliClient",
    "CodexCliClient",
    "claude_mcp_config",
    "claude_settings",
    "elicitation_hook_output",
]
