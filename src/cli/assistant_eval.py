"""``evoskill assistant-eval run|report``: the MCP assistant benchmark (tool use per model)."""

from __future__ import annotations

import argparse
import asyncio
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from src.cli.base import Command

if TYPE_CHECKING:
    from src.container import Container


def eval_root(container: Container) -> Path:
    return container.settings.storage_dir / "assistant_eval"


class AssistantEvalCommand(Command):
    name = "assistant-eval"
    help = (
        "Benchmark model clients (ollama, claude, codex) on the MCP assistant task bank: "
        "tool selection, arguments, completion, latency and unauthorized writes."
    )

    def configure(self, parser: argparse.ArgumentParser) -> None:
        sub = parser.add_subparsers(dest="action", required=True)
        run = sub.add_parser("run", help="Run the task bank (resumable with --run-id).")
        run.add_argument("--client", required=True, choices=("ollama", "claude", "codex"))
        run.add_argument("--model", default=None, help="Model name (client default if omitted).")
        run.add_argument("--repeats", type=int, default=3)
        run.add_argument("--error-style", required=True, choices=("raw", "structured"),
                         help="The mcp_error_style the running server was started with.")
        run.add_argument("--run-id", default=None, help="Resume or name a run.")
        run.add_argument("--tasks-file", type=Path, default=Path("config/assistant_tasks.yaml"))
        run.add_argument("--task", dest="tasks", action="append", default=None,
                         metavar="TASK_ID", help="Only these tasks (repeatable).")
        run.add_argument("--max-turns", type=int, default=8)
        run.add_argument("--ollama-url", default="http://127.0.0.1:11434")
        run.add_argument("--effort", default=None, help="codex model_reasoning_effort.")
        run.add_argument("--skip-error-style-check", action="store_true",
                         help="Do not probe the server's error style before running.")
        report = sub.add_parser("report", help="Markdown report of one run, or compare two.")
        report.add_argument("run_id")
        report.add_argument("run_id_b", nargs="?", default=None)
        report.add_argument("--output", type=Path, default=None,
                            help="Write the Markdown here (default: <run dir>/report.md).")

    def run(self, args: argparse.Namespace, container: Container) -> int:
        if args.action == "run":
            return asyncio.run(self._run(args, container))
        return self._report(args, container)

    async def _run(self, args: argparse.Namespace, container: Container) -> int:
        from src.db.assistant_eval import AssistantEvalRepository
        from src.services.evaluation.assistant.clients import build_client
        from src.services.evaluation.assistant.mcp_session import (
            streamable_http_sessions,
            verify_error_style,
        )
        from src.services.evaluation.assistant.runner import AssistantEvalRunner
        from src.services.evaluation.assistant.store import RunStore
        from src.services.evaluation.assistant.tasks import load_task_bank

        settings = container.settings
        bank = load_task_bank(args.tasks_file)
        client = build_client(
            args.client, mcp_url=settings.mcp_url, model=args.model,
            ollama_url=args.ollama_url, max_turns=args.max_turns, effort=args.effort,
        )
        if not args.skip_error_style_check:
            await verify_error_style(streamable_http_sessions(settings.mcp_url), args.error_style)
        run_id = args.run_id or (
            f"{client.name}-{client.model}-{args.error_style}-"
            f"{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}"
        ).replace(":", "_").replace("/", "_")
        runner = AssistantEvalRunner(
            bank, client, AssistantEvalRepository(settings.database_url),
            RunStore(eval_root(container), run_id),
            repeats=args.repeats, error_style=args.error_style, task_ids=args.tasks,
            progress=lambda msg: print(msg, flush=True),
        )
        summary = await runner.run()
        print(f"run {summary.run_id}: executed {summary.executed}, already done "
              f"{summary.skipped_existing}, unresolved placeholders {summary.unresolved}")
        return 0

    def _report(self, args: argparse.Namespace, container: Container) -> int:
        from src.services.evaluation.assistant.report import (
            compare_runs,
            format_comparison_markdown,
            format_markdown,
            report_run,
        )
        from src.services.evaluation.assistant.store import RunStore

        store_a = RunStore(eval_root(container), args.run_id)
        meta_a, records_a = store_a.meta(), store_a.records()
        parts = [format_markdown(meta_a, report_run(records_a))]
        if args.run_id_b:
            store_b = RunStore(eval_root(container), args.run_id_b)
            meta_b, records_b = store_b.meta(), store_b.records()
            parts.append(format_markdown(meta_b, report_run(records_b)))
            parts.append(format_comparison_markdown(
                meta_a, meta_b, compare_runs(records_a, records_b)
            ))
        markdown = "\n\n".join(parts) + "\n"
        output = args.output or store_a.dir / (
            f"compare-{args.run_id_b}.md" if args.run_id_b else "report.md"
        )
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(markdown, encoding="utf-8")
        print(markdown)
        return 0


__all__ = ["AssistantEvalCommand"]
