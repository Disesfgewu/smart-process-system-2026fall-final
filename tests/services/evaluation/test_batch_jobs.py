"""BatchJobManager tests with a fake batch command (no torch, no LLM, no shell)."""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

import pytest

from src.core.config import Settings
from src.schemas.batch import BatchEvent, BatchSpec
from src.schemas.common import BatchEventType, BatchItemStatus, BatchStatus
from src.services.evaluation.batch_jobs import BatchConflictError, BatchJobManager
from tests.helpers import FAKE_BATCH, make_settings


def _manager(settings: Settings, script: Path, mode: str | list[str]) -> BatchJobManager:
    modes = mode if isinstance(mode, list) else [mode]

    def _command(batch_id: str, spec_file: Path, events_file: Path) -> list[str]:
        current = modes.pop(0) if len(modes) > 1 else modes[0]
        return [sys.executable, str(script), batch_id, str(spec_file), str(events_file), current]

    return BatchJobManager(
        settings, command_factory=_command, poll_interval_s=0.05, kill_grace_s=2.0
    )


@pytest.fixture
def fake(tmp_path: Path) -> tuple[Settings, Path]:
    script = tmp_path / "fake_batch.py"
    script.write_text(FAKE_BATCH, encoding="utf-8")
    return make_settings(tmp_path), script


async def _collect(manager: BatchJobManager, batch_id: str) -> list[BatchEvent]:
    return [event async for event in manager.stream_events(batch_id)]


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


@pytest.mark.asyncio
async def test_events_are_forwarded_and_report_is_kept(fake: tuple[Settings, Path]) -> None:
    settings, script = fake
    manager = _manager(settings, script, "finish")
    batch_id = await manager.start(BatchSpec())
    events = await asyncio.wait_for(_collect(manager, batch_id), timeout=20)

    assert [e.type for e in events] == [
        BatchEventType.STARTED,
        BatchEventType.ITEM,
        BatchEventType.FINISHED,
    ]
    assert all(e.batch_id == batch_id for e in events)
    assert manager.get_report(batch_id).status is BatchStatus.COMPLETED
    assert [s.batch_id for s in manager.list_reports()] == [batch_id]
    assert manager.active_batch_id is None
    # A finished batch replays its events from the JSONL file.
    replay = await _collect(BatchJobManager(settings), batch_id)
    assert [e.seq for e in replay] == [1, 2, 3]
    await manager.aclose()


@pytest.mark.asyncio
async def test_only_one_batch_at_a_time_and_cancel_kills_process_group(
    fake: tuple[Settings, Path],
) -> None:
    settings, script = fake
    manager = _manager(settings, script, ["hang", "crash"])
    batch_id = await manager.start(BatchSpec())
    with pytest.raises(BatchConflictError):
        await manager.start(BatchSpec())

    pid_file = settings.batches_dir / "grandchild.pid"
    for _ in range(200):
        if pid_file.is_file() and pid_file.read_text():
            break
        await asyncio.sleep(0.05)
    grandchild = int(pid_file.read_text())
    assert _alive(grandchild)

    await manager.cancel(batch_id)
    events = await asyncio.wait_for(_collect(manager, batch_id), timeout=20)
    assert events[-1].type is BatchEventType.FINISHED
    assert events[-1].payload["status"] == BatchStatus.CANCELLED.value

    for _ in range(100):
        if not _alive(grandchild):
            break
        await asyncio.sleep(0.05)
    assert not _alive(grandchild)

    report = manager.get_report(batch_id)
    assert report.status is BatchStatus.CANCELLED
    assert [i.status for i in report.items] == [
        BatchItemStatus.SCORED,
        BatchItemStatus.UNSCORED,
        BatchItemStatus.UNSCORED,
    ]
    assert report.metrics is not None and report.metrics.n_unscored == 2
    assert manager.active_batch_id is None

    # The slot is free again once the cancelled batch is finalized.
    second = await manager.start(BatchSpec())
    await asyncio.wait_for(_collect(manager, second), timeout=20)
    failed = manager.get_report(second)
    assert failed.status is BatchStatus.FAILED and "code 3" in (failed.error or "")
    await manager.aclose()


_ENV_DUMP = """
import json, os, sys
keys = [k for k in os.environ if k.startswith("EVOSKILL_LLM_")]
with open(sys.argv[1], "w", encoding="utf-8") as fh:
    json.dump({k: os.environ[k] for k in keys}, fh)
"""


@pytest.mark.asyncio
async def test_batch_subprocess_receives_current_llm_selection_env(tmp_path: Path) -> None:
    from src.schemas.llm import LlmSelection
    from src.services.llm.providers import selection_env

    settings = make_settings(tmp_path)
    script = tmp_path / "env_dump.py"
    script.write_text(_ENV_DUMP, encoding="utf-8")
    dumps: list[Path] = []

    def _command(batch_id: str, spec_file: Path, events_file: Path) -> list[str]:
        out = tmp_path / f"{batch_id}.env.json"
        dumps.append(out)
        return [sys.executable, str(script), str(out)]

    current = {
        "sel": LlmSelection(
            provider="claude", complex_model="sonnet", simple_model="haiku", effort="low"
        )
    }
    manager = BatchJobManager(
        settings,
        command_factory=_command,
        poll_interval_s=0.05,
        llm_selection=lambda: current["sel"],
    )
    first = await manager.start(BatchSpec())
    await asyncio.wait_for(_collect(manager, first), timeout=20)
    assert json.loads(dumps[0].read_text(encoding="utf-8")) == selection_env(current["sel"])

    # The selection is read at spawn time: a later switch reaches the next batch.
    current["sel"] = current["sel"].model_copy(update={"complex_model": "opus"})
    second = await manager.start(BatchSpec())
    await asyncio.wait_for(_collect(manager, second), timeout=20)
    assert json.loads(dumps[1].read_text(encoding="utf-8"))["EVOSKILL_LLM_COMPLEX_MODEL"] == (
        "opus"
    )
    await manager.aclose()
