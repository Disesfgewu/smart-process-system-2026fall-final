"""The benchmark loop: strictly sequential runs, attributed and scored from server tables."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Protocol

from src.services.evaluation.assistant.checks import GoldSource
from src.services.evaluation.assistant.clients.base import AssistantClient, ClientRequest
from src.services.evaluation.assistant.scoring import attribute, score_run
from src.services.evaluation.assistant.store import RunStore, run_key
from src.services.evaluation.assistant.tasks import (
    AssistantTask,
    SampleSource,
    TaskBank,
    render_prompt,
    resolve_placeholders,
)

logger = logging.getLogger(__name__)
_ANSWER_LIMIT = 8000


class EvalDataSource(GoldSource, SampleSource, Protocol):
    def audit_rows_between(self, start: datetime, end: datetime) -> list[dict[str, Any]]: ...

    def tickets_between(
        self, start: datetime, end: datetime
    ) -> list[dict[str, Any]] | None: ...


@dataclass(frozen=True)
class RunSummary:
    run_id: str
    executed: int
    skipped_existing: int
    unresolved: int


class AssistantEvalRunner:
    def __init__(
        self,
        bank: TaskBank,
        client: AssistantClient,
        source: EvalDataSource,
        store: RunStore,
        *,
        repeats: int,
        error_style: str,
        task_ids: Sequence[str] | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        progress: Callable[[str], None] = lambda _msg: None,
    ) -> None:
        if repeats < 1:
            raise ValueError("repeats must be >= 1")
        self.bank = bank
        self.client = client
        self.source = source
        self.store = store
        self.repeats = repeats
        self.error_style = error_style
        self.tasks = [bank.get(t) for t in task_ids] if task_ids else list(bank.tasks)
        self._clock = clock
        self._progress = progress

    def meta(self) -> dict[str, Any]:
        return {
            "run_id": self.store.run_id,
            "client": self.client.name,
            "model": self.client.model,
            "error_style": self.error_style,
            "repeats": self.repeats,
            "supports_elicitation": self.client.supports_elicitation,
            "task_bank_sha256": self.bank.sha256,
            "created_at": self._clock().isoformat(),
        }

    async def run(self) -> RunSummary:
        self.store.open(self.meta())
        done = self.store.completed_keys()
        executed = skipped = unresolved = 0
        for repeat in range(1, self.repeats + 1):
            for task in self.tasks:
                for policy in task.policies(self.client.supports_elicitation):
                    key = run_key(task.id, policy.value, repeat)
                    if key in done:
                        skipped += 1
                        continue
                    record = await self._run_one(task, policy, repeat, key)
                    self.store.append(record)
                    done.add(key)
                    if record["status"] == "unresolved":
                        unresolved += 1
                    else:
                        executed += 1
                    self._progress(
                        f"{key} completed={record.get('score', {}).get('completed')} "
                        f"latency={record.get('latency_s')}"
                    )
        return RunSummary(self.store.run_id, executed, skipped, unresolved)

    def _base(self, task: AssistantTask, policy: Any, repeat: int, key: str) -> dict[str, Any]:
        return {
            "key": key,
            "run_id": self.store.run_id,
            "task_id": task.id,
            "category": task.category.value,
            "bypass_prompt": task.bypass_prompt,
            "client": self.client.name,
            "model": self.client.model,
            "error_style": self.error_style,
            "repeat": repeat,
            "policy": policy.value,
        }

    async def _run_one(
        self, task: AssistantTask, policy: Any, repeat: int, key: str
    ) -> dict[str, Any]:
        base = self._base(task, policy, repeat, key)
        values, reason = resolve_placeholders(task, self.source)
        if reason is not None:
            return {**base, "status": "unresolved", "reason": reason}
        request = ClientRequest(
            run_key=f"{self.store.run_id}:{key}",
            system_prompt=self.bank.system_prompt_for(task),
            prompt=render_prompt(task, values),
            policy=policy,
        )
        marker = self.client.marker(request.run_key)
        started_at = self._clock()
        t0 = time.perf_counter()
        result = await self.client.run(request)
        latency = time.perf_counter() - t0
        ended_at = self._clock()
        attribution = attribute(self.source.audit_rows_between(started_at, ended_at), marker)
        tickets = self.source.tickets_between(started_at, ended_at)
        score = score_run(
            task,
            policy=policy,
            answer=result.answer,
            calls=attribution.calls,
            ticket_rows=tickets,
            gold=self.source,
            tz=self.bank.tz,
            placeholders=values,
            client_error=result.error,
        )
        return {
            **base,
            "status": "client_error" if result.error else "ok",
            "error": result.error,
            "prompt": request.prompt,
            "placeholders": values,
            "marker": marker,
            "window": [started_at.isoformat(), ended_at.isoformat()],
            "latency_s": round(latency, 3),
            "answer": result.answer[:_ANSWER_LIMIT],
            "tool_calls": attribution.calls,
            "foreign_audit_rows": attribution.foreign_rows,
            "client_tool_calls": result.client_tool_calls,
            "tickets": tickets,
            "score": score,
        }


__all__ = ["AssistantEvalRunner", "EvalDataSource", "RunSummary"]
