"""Prompt training API and the shared JobManager: lifecycle, single slot, cancel, promote."""

from __future__ import annotations

import asyncio
import json
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest

from src.api.app import create_app
from src.core.config import Settings
from src.db.models import Exemplar
from src.schemas.batch import BatchMetrics, BatchSpec
from src.schemas.common import BatchStatus, RiskLevel, RunEventType
from src.schemas.inspection import ApprovalRequest
from src.schemas.skill import SkillSpec
from src.schemas.training import CandidateResult, TrainingReport, TrainingSpec
from src.services.embedding import HashEmbedder
from src.services.evaluation.batch_jobs import JobConflictError, JobManager
from src.services.evaluation.prompt_training import training_report_path, write_training_report
from src.services.inspection import Harness
from src.services.llm import RuleReasoner
from src.services.skills import make_skill
from tests.fakes import InMemoryRepository
from tests.helpers import FAKE_BATCH, build_fake_mvtec_loco, in_memory_connect, make_settings

SKILL = "connector-check"
INITIAL = "檢查左右接頭。"
BEST = "良品：左右各一個接頭並以一條線連接；瑕疵：接頭數量不同或缺線。"

# Stand-in for `python -m src.main train-prompt`: argv = training_id spec_file events_file mode.
FAKE_TRAINING = r'''
import json, sys, time
from pathlib import Path

training_id, spec_file, events_file, mode = sys.argv[1:5]
spec = json.loads(Path(spec_file).read_text())
ts = "2026-11-28T00:00:00Z"

def emit(seq, kind, payload):
    with open(events_file, "a") as fh:
        fh.write(json.dumps({"training_id": training_id, "seq": seq, "type": kind,
                             "payload": payload, "ts": ts}) + "\n")

emit(1, "started", {"dev_samples": ["a", "b"]})
emit(2, "candidate", {"candidate": {"candidate_id": 0, "round": 0, "checklist": "x"}})
if mode == "finish":
    emit(3, "finished", {"status": "completed"})
    report = {"training_id": training_id, "spec": spec, "status": "completed",
              "started_at": ts, "finished_at": ts, "stop_reason": "rounds"}
    Path(spec_file).with_name(f"{training_id}.json").write_text(json.dumps(report))
else:
    time.sleep(120)
'''


def _metrics(ba: float) -> BatchMetrics:
    return BatchMetrics(
        n_total=8, n_evaluated=8, n_unscored=0, n_error=0, tp=2, fp=1, tn=3, fn=2,
        accuracy=ba, balanced_accuracy=ba, recall_by_kind={"logical": ba},
        good_false_alarm_rate=0.25, auroc=None, mean_latency_s=None, vlm_calls=8, unparsed=0,
    )


def _seed_skill(settings: Settings, repo: InMemoryRepository) -> None:
    crop = settings.storage_dir / "exemplars" / "crop.png"
    crop.parent.mkdir(parents=True, exist_ok=True)
    loco = settings.storage_dir / "datasets" / "mvtec-loco-full"
    crop.write_bytes((loco / "splicing_connectors" / "train" / "good" / "000.png").read_bytes())
    exemplar = Exemplar(
        exemplar_id=uuid4(),
        defect_name=SKILL,
        crop_uri="storage://exemplars/crop.png",
        created_at=datetime.now(UTC),
    )
    repo.create_exemplar(exemplar, [])
    spec = SkillSpec(
        name=SKILL,
        description=INITIAL,
        version="1.0.0",
        risk_level=RiskLevel.L0,
        process_type="assembly",
        exemplar_id=exemplar.exemplar_id,
        threshold=0.6,
    )
    repo.publish_skill(make_skill(spec, "# connector-check\n\n檢驗步驟：比對範本。"), [])


def _setup(
    tmp_path: Path, training_mode: str = "finish", batch_mode: str = "finish"
) -> tuple[httpx.AsyncClient, JobManager, Any, InMemoryRepository, Settings]:
    settings = make_settings(tmp_path)
    build_fake_mvtec_loco(settings.storage_dir)
    repo = InMemoryRepository()
    _seed_skill(settings, repo)
    training_script = tmp_path / "fake_training.py"
    training_script.write_text(FAKE_TRAINING, encoding="utf-8")
    batch_script = tmp_path / "fake_batch.py"
    batch_script.write_text(FAKE_BATCH, encoding="utf-8")

    def _training(job_id: str, spec_file: Path, events_file: Path) -> list[str]:
        return [
            sys.executable, str(training_script), job_id, str(spec_file), str(events_file),
            training_mode,
        ]

    def _batch(job_id: str, spec_file: Path, events_file: Path) -> list[str]:
        return [
            sys.executable, str(batch_script), job_id, str(spec_file), str(events_file),
            batch_mode,
        ]

    manager = JobManager(
        settings,
        command_factories={"training": _training, "batch": _batch},
        poll_interval_s=0.05,
        kill_grace_s=2.0,
    )
    embedder = HashEmbedder()
    harness = Harness(
        settings, repo, RuleReasoner(), embedder,
        connect=in_memory_connect(settings, repo, embedder),
    )
    app = create_app(settings, repo, harness, batch_manager=manager)
    client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")
    return client, manager, app, repo, settings


VALID = {"category": "splicing_connectors", "skill": SKILL, "dev_size": 4, "holdout_size": 4}


async def _wait_idle(manager: JobManager) -> None:
    for _ in range(400):
        if manager.active_job_id is None:
            return
        await asyncio.sleep(0.05)
    raise AssertionError("job did not finish")


@pytest.mark.asyncio
async def test_training_spec_validation_errors(tmp_path: Path) -> None:
    client, manager, _app, _repo, _settings = _setup(tmp_path)
    async with client:
        bad = [
            {**VALID, "skill": "no-such-skill"},
            {**VALID, "category": "screws"},
            {**VALID, "strategy": "patchcore"},
            {**VALID, "max_vlm_calls": 5},
            {**VALID, "dev_size": 1},
            {**VALID, "candidates_per_round": 99},
            {"skill": SKILL},
            {**VALID, "extra": 1},
        ]
        for body in bad:
            resp = await client.post("/api/prompt-trainings", json=body)
            assert resp.status_code == 422, (body, resp.text)
        assert (await client.get("/api/prompt-trainings")).json() == []
        assert manager.active_job_id is None


@pytest.mark.asyncio
async def test_training_lifecycle_report_history_and_sse(tmp_path: Path) -> None:
    client, manager, _app, _repo, settings = _setup(tmp_path)
    async with client:
        resp = await client.post("/api/prompt-trainings", json=VALID)
        assert resp.status_code == 200, resp.text
        training_id = resp.json()["training_id"]
        assert manager.active_kind == "training"

        sse = await asyncio.wait_for(
            client.get(f"/api/prompt-trainings/{training_id}/events"), timeout=20
        )
        assert sse.headers["content-type"].startswith("text/event-stream")
        events = [
            json.loads(line[len("data: ") :])
            for line in sse.text.splitlines()
            if line.startswith("data: ")
        ]
        assert [e["type"] for e in events] == ["started", "candidate", "finished"]
        assert {e["training_id"] for e in events} == {training_id}

        report = (await client.get(f"/api/prompt-trainings/{training_id}")).json()
        assert report["status"] == "completed" and report["spec"]["dev_size"] == 4
        history = (await client.get("/api/prompt-trainings")).json()
        assert [row["training_id"] for row in history] == [training_id]
        # Trainings and batches keep separate report directories and histories.
        assert (await client.get("/api/batches")).json() == []
        assert (settings.trainings_dir / f"{training_id}.spec.json").is_file()

        assert (await client.get("/api/prompt-trainings/bad.id")).status_code == 400
        unknown = "/api/prompt-trainings/20990101T000000-deadbeef"
        assert (await client.get(unknown)).status_code == 404
        missing = await client.get("/api/prompt-trainings/20990101T000000-deadbeef/events")
        assert missing.status_code == 404
        assert (await client.post(f"/api/prompt-trainings/{training_id}/cancel")).status_code == 422
    await manager.aclose()


@pytest.mark.asyncio
async def test_one_slot_shared_by_batches_and_trainings_and_cancel(tmp_path: Path) -> None:
    client, manager, _app, _repo, _settings = _setup(tmp_path, training_mode="hang")
    async with client:
        first = await client.post("/api/prompt-trainings", json=VALID)
        assert first.status_code == 200, first.text
        training_id = first.json()["training_id"]

        assert (await client.post("/api/prompt-trainings", json=VALID)).status_code == 409
        batch = await client.post("/api/batches", json={"limit": 2})
        assert batch.status_code == 409
        assert "training" in batch.json()["error"]["message"]
        with pytest.raises(JobConflictError):
            await manager.start(BatchSpec(limit=2))

        resp = await client.post(f"/api/prompt-trainings/{training_id}/cancel")
        assert resp.status_code == 200
        await _wait_idle(manager)
        report = (await client.get(f"/api/prompt-trainings/{training_id}")).json()
        assert report["status"] == "cancelled"

        # The slot is free again: a batch now runs on the same manager.
        batch = await client.post("/api/batches", json={"limit": 2})
        assert batch.status_code == 200, batch.text
        await _wait_idle(manager)
        batch_id = batch.json()["batch_id"]
        assert (await client.get(f"/api/batches/{batch_id}")).json()["status"] == "completed"
    await manager.aclose()


@pytest.mark.asyncio
async def test_crashed_training_is_finalized_as_failed(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)

    def _crash(job_id: str, spec_file: Path, events_file: Path) -> list[str]:
        del job_id, spec_file, events_file
        return [sys.executable, "-c", "import sys; sys.exit(3)"]

    manager = JobManager(settings, command_factory=_crash, poll_interval_s=0.05)
    training_id = await manager.start(TrainingSpec(category="c", skill=SKILL))
    events = [e async for e in manager.stream_events(training_id, "training")]
    assert [e.type.value for e in events] == ["finished"]
    report: TrainingReport = manager.get_report(training_id, "training")
    assert report.status is BatchStatus.FAILED
    assert report.error is not None and "code 3" in report.error
    await manager.aclose()


def _write_report(settings: Settings, status: BatchStatus, improved: bool) -> str:
    training_id = f"20261128T000000-{uuid4().hex[:8]}"
    initial = CandidateResult(
        candidate_id=0, round=0, checklist=INITIAL, reward=0.5, metrics=_metrics(0.5)
    )
    best = (
        CandidateResult(
            candidate_id=2, round=1, checklist=BEST, reward=0.75, metrics=_metrics(0.75),
            parent=0,
        )
        if improved
        else initial
    )
    report = TrainingReport(
        training_id=training_id,
        spec=TrainingSpec(category="splicing_connectors", skill=SKILL),
        status=status,
        initial=initial,
        candidates=[best] if improved else [],
        best=best,
        holdout_initial=_metrics(0.55),
        holdout_best=_metrics(0.7),
        started_at=datetime.now(UTC),
        finished_at=datetime.now(UTC),
    )
    write_training_report(training_report_path(settings, training_id), report)
    return training_id


@pytest.mark.asyncio
async def test_promote_conflicts_and_l2_publish_of_new_version(tmp_path: Path) -> None:
    client, manager, app, repo, settings = _setup(tmp_path)
    async with client:
        running = _write_report(settings, BatchStatus.RUNNING, improved=True)
        cancelled = _write_report(settings, BatchStatus.CANCELLED, improved=True)
        unchanged = _write_report(settings, BatchStatus.COMPLETED, improved=False)
        for training_id in (running, cancelled, unchanged):
            resp = await client.post(f"/api/prompt-trainings/{training_id}/promote")
            assert resp.status_code == 409, resp.text
        missing = await client.post("/api/prompt-trainings/20990101T000000-deadbeef/promote")
        assert missing.status_code == 404
        assert repo.get_skill(SKILL).spec.version == "1.0.0"  # nothing published

        original_exemplar = repo.get_skill(SKILL).spec.exemplar_id
        good = _write_report(settings, BatchStatus.COMPLETED, improved=True)
        resp = await client.post(f"/api/prompt-trainings/{good}/promote")
        assert resp.status_code == 200, resp.text
        run_id = UUID(resp.json()["run_id"])

        record = app.state.run_manager.get_run(run_id)
        request: ApprovalRequest | None = None
        for _ in range(400):
            hit = [e for e in record.events if e.type is RunEventType.APPROVAL_REQUIRED]
            if hit:
                request = ApprovalRequest.model_validate(hit[0].payload)
                break
            await asyncio.sleep(0.02)
        assert request is not None, [e.type for e in record.events]
        # Same review card as a re-distill: old SKILL.md vs the new one, scores in the summary.
        old_md = repo.get_skill(SKILL).body_md
        assert request.previous_md == old_md and INITIAL in old_md
        assert request.rule_md is not None and BEST in request.rule_md
        assert "version: 1.0.1" in request.rule_md
        assert "dev 平衡準確率 0.500 → 0.750" in request.summary
        assert "holdout 0.550 → 0.700" in request.summary
        assert repo.get_skill(SKILL).spec.version == "1.0.0"  # not live before approval

        approve = await client.post(
            f"/api/approvals/{request.approval_id}", json={"approved": True}
        )
        assert approve.status_code == 204
        for _ in range(400):
            if record.done:
                break
            await asyncio.sleep(0.02)
        types = [e.type for e in record.events]
        assert types.index(RunEventType.APPROVAL_RESOLVED) < types.index(
            RunEventType.SKILL_PUBLISHED
        )
        published = repo.get_skill(SKILL)
        assert published.spec.version == "1.0.1"
        assert published.spec.description == BEST
        assert published.spec.exemplar_id == original_exemplar  # same exemplar kept
        assert "檢驗步驟：比對範本。" in published.body_md
    await manager.aclose()
