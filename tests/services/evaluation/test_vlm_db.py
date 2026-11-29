"""Train/good roles, reference selectors, observation cache, decision rules and calibration."""

from __future__ import annotations

import asyncio
import json
import math
import sys
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import httpx
import psycopg
import pytest

from src.api.app import create_app
from src.core.config import Settings
from src.core.errors import ValidationError
from src.db.models import Exemplar, ImageEmbedding, ScoreCalibration
from src.db.repos import Repositories
from src.schemas.batch import BatchItemResult, BatchReport, BatchSpec
from src.schemas.calibration import CalibrationSpec
from src.schemas.common import (
    AnomalyKind,
    BatchItemStatus,
    BatchStatus,
    BatchStrategy,
    CalibrationMethod,
    DecisionPolicy,
    ReferencePolicy,
    RiskLevel,
    SampleLabel,
    SampleSplit,
    TrainRole,
)
from src.schemas.dataset import SampleRecord
from src.schemas.inspection import VisualCheckRequest, VisualCheckResult
from src.schemas.llm import ModelIdentity
from src.schemas.skill import SkillSpec
from src.services.datasets import CALIBRATION_SIZE, DatasetCatalog, assign_train_roles
from src.services.datasets.embeddings import index_images
from src.services.embedding import HashEmbedder
from src.services.evaluation.batch import BatchRunner, resolve_batch
from src.services.evaluation.batch_jobs import JobManager
from src.services.evaluation.calibration import (
    CalibrationRunner,
    calibration_scores,
    good_max,
    resolve_calibration,
)
from src.services.evaluation.references import FixedReference, NearestReference
from src.services.inspection import Harness
from src.services.llm import RuleReasoner
from src.services.llm.decision import (
    CalibratedDecision,
    RawDecision,
    calibration_scope,
    checklist_sha256,
)
from src.services.llm.observations import ObservationCache
from src.services.skills import make_skill
from src.services.vision.dinov2 import DINOV2_MODEL_ID
from tests import helpers
from tests.fakes import InMemoryRepository
from tests.helpers import build_fake_mvtec_loco, make_settings

SKILL_NAME = "loco-connector-check"
CHECKLIST = "左右連接器腳位數相同，導線顏色與腳位數相符。"
IDENTITY = ModelIdentity(provider="claude", model_name="haiku", effort="low")
CATEGORY = "splicing_connectors"


class IdentifiedReasoner:
    """Reasoner double with a model identity (so its answers are cacheable)."""

    backend = "fake"

    def __init__(self, answers: dict[str, VisualCheckResult | None]) -> None:
        self.identity: ModelIdentity | None = IDENTITY
        self._answers = answers
        self.requests: list[VisualCheckRequest] = []

    async def visual_check(self, request: VisualCheckRequest) -> VisualCheckResult | None:
        self.requests.append(request)
        return self._answers.get(request.query_path.parent.name)

    async def aclose(self) -> None:
        return None


def _check(defect: bool, confidence: float) -> VisualCheckResult:
    return VisualCheckResult(defect=defect, confidence=confidence, reason="r", backend="fake")


ANSWERS = {
    "good": _check(False, 0.9),  # anomaly score 0.1
    "logical_anomalies": _check(False, 0.7),  # 0.3: missed by raw, caught when calibrated
    "structural_anomalies": _check(True, 0.95),
}


@pytest.fixture
def env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[Settings, DatasetCatalog, InMemoryRepository]:
    """Fake LOCO whose splicing_connectors train/good has 60 images, as the real dataset."""
    monkeypatch.setitem(helpers.FAKE_LOCO_LAYOUT[CATEGORY], "train", {"good": 60})
    settings = make_settings(tmp_path)
    build_fake_mvtec_loco(settings.storage_dir)
    repo = InMemoryRepository()
    crop = settings.storage_dir / "exemplars" / "crop.png"
    crop.parent.mkdir(parents=True, exist_ok=True)
    loco = settings.storage_dir / "datasets" / "mvtec-loco-full"
    crop.write_bytes((loco / CATEGORY / "test" / "logical_anomalies" / "000.png").read_bytes())
    exemplar = Exemplar(
        exemplar_id=uuid4(),
        defect_name="mismatch",
        crop_uri="storage://exemplars/crop.png",
        created_at=datetime.now(UTC),
    )
    repo.create_exemplar(exemplar, [])
    spec = SkillSpec(
        name=SKILL_NAME,
        description=CHECKLIST,
        version="1.0.0",
        risk_level=RiskLevel.L1,
        process_type="assembly",
        exemplar_id=exemplar.exemplar_id,
        threshold=0.6,
    )
    repo.publish_skill(make_skill(spec, "# check"), [])
    return settings, DatasetCatalog(settings), repo


def _vlm_spec(**update: object) -> BatchSpec:
    data: dict[str, object] = {
        "categories": [CATEGORY],
        "strategy": BatchStrategy.VLM,
        "checklist_skill": SKILL_NAME,
    }
    data.update(update)
    return BatchSpec.model_validate(data)


def _run(
    settings: Settings,
    catalog: DatasetCatalog,
    repo: InMemoryRepository,
    spec: BatchSpec,
    reasoner: IdentifiedReasoner,
    identity: ModelIdentity | None = None,
) -> BatchReport:
    runner = BatchRunner(
        settings,
        catalog,
        resolve_batch(spec, catalog, repo, settings, identity),
        patchcore_factory=lambda: pytest.fail("no PatchCore for the vlm strategy"),
        reasoner_factory=lambda: reasoner,
        observations=repo,
        persist=False,
    )
    return asyncio.run(runner.run())


# --- train/good roles ------------------------------------------------------------------------


def _train_good(category: str, n: int) -> list[SampleRecord]:
    return [
        SampleRecord(
            sample_id=f"{category}-train-good-{i:03d}",
            dataset="d",
            category=category,
            split=SampleSplit.TRAIN,
            label=SampleLabel.GOOD,
            anomaly_kind=AnomalyKind.NONE,
            relative_path=f"{category}/train/good/{i:03d}.png",
            sha256=f"{i:064x}",
        )
        for i in range(n)
    ]


def test_train_roles_are_disjoint_deterministic_and_sized() -> None:
    records = _train_good("a", 60) + _train_good("small", 4)
    roles = assign_train_roles(records)
    again = assign_train_roles(list(reversed(records)))
    assert roles == again  # input order does not matter, the seed is fixed (42)
    a_cal = {s for s, r in roles.items() if s.startswith("a-") and r is TrainRole.CALIBRATION}
    a_ref = {s for s, r in roles.items() if s.startswith("a-") and r is TrainRole.REFERENCE}
    assert len(a_cal) == CALIBRATION_SIZE == 20 and len(a_ref) == 40 and not a_cal & a_ref
    # A small category keeps every image in the reference pool (no calibration set).
    assert {r for s, r in roles.items() if s.startswith("small-")} == {TrainRole.REFERENCE}
    assert assign_train_roles(records, seed=7) != roles


def test_catalog_roles_and_batch_references_come_only_from_the_pool(env) -> None:
    settings, catalog, repo = env
    calibration = catalog.train_good("mvtec-loco", CATEGORY, TrainRole.CALIBRATION)
    pool = catalog.train_good("mvtec-loco", CATEGORY, TrainRole.REFERENCE)
    assert len(calibration) == 20 and len(pool) == 40
    assert not {r.sample_id for r in calibration} & {r.sample_id for r in pool}
    assert DatasetCatalog(settings).train_good("mvtec-loco", CATEGORY, TrainRole.CALIBRATION) == (
        calibration
    )
    resolved = resolve_batch(_vlm_spec(), catalog, repo, settings)
    pool_ids = {r.sample_id for r in pool}
    assert {r.sample_id for r in resolved.references[CATEGORY]} <= pool_ids
    assert {r.sample_id for r in resolved.vlm_references.values()} <= pool_ids


# --- reference selectors ---------------------------------------------------------------------


def test_fixed_reference_is_the_first_patchcore_reference_and_old_specs_are_unchanged(
    env,
) -> None:
    settings, catalog, repo = env
    legacy = {"categories": [CATEGORY], "strategy": "vlm", "checklist_skill": SKILL_NAME}
    spec = BatchSpec.model_validate(legacy)
    assert spec.reference_policy is ReferencePolicy.FIXED and spec.decision is DecisionPolicy.RAW
    resolved = resolve_batch(spec, catalog, repo, settings)
    first = resolved.references[CATEGORY][0]
    assert set(resolved.vlm_references.values()) == {first}
    assert isinstance(resolved.decision, RawDecision)
    assert resolved.decision.min_confidence == settings.vlm_min_confidence
    # A report written before the new fields existed still loads, with their defaults.
    old_report = {
        "batch_id": "20261128T000000-abcdef12",
        "spec": legacy,
        "status": "completed",
        "started_at": "2026-11-28T00:00:00Z",
        "items": [
            {
                "sample_id": "s1",
                "category": CATEGORY,
                "split": "dev",
                "label": "good",
                "anomaly_kind": "none",
                "status": "scored",
                "predicted_defect": False,
            }
        ],
    }
    report = BatchReport.model_validate_json(json.dumps(old_report))
    assert report.calibration_id is None and report.items[0].cache_hit is False
    assert report.items[0].reference_id is None
    assert FixedReference().policy is ReferencePolicy.FIXED


@pytest.fixture()
def pg_repo(repo: Repositories, test_database_url: str) -> Iterator[Repositories]:
    with psycopg.connect(test_database_url, autocommit=True) as conn:
        conn.execute("TRUNCATE image_embeddings, vlm_observations, score_calibrations")
    yield repo


def test_nearest_never_picks_the_query_itself_or_outside_the_pool(env, pg_repo) -> None:
    _settings, catalog, _repo = env
    pool = catalog.train_good("mvtec-loco", CATEGORY, TrainRole.REFERENCE)
    calibration = catalog.train_good("mvtec-loco", CATEGORY, TrainRole.CALIBRATION)
    query = calibration[0]  # a train image that is itself indexed (as every sample is)
    near_pool, far_pool = pool[5], pool[6]

    def vec(x: float, y: float) -> list[float]:
        norm = math.hypot(x, y)
        return [x / norm, y / norm, *([0.0] * 766)]

    vectors = {r.sample_id: vec(0.0, 1.0) for r in pool}  # the pool points away from the query
    vectors[near_pool.sample_id] = vec(0.8, 0.2)
    vectors[far_pool.sample_id] = vec(0.5, 0.5)
    vectors[query.sample_id] = vec(1.0, 0.0)
    vectors[calibration[1].sample_id] = vec(1.0, 0.001)  # closest overall, but not in the pool
    pg_repo.upsert_image_embeddings(
        [
            (
                ImageEmbedding(
                    dataset="mvtec-loco",
                    sample_id=sid,
                    model_id=DINOV2_MODEL_ID,
                    sha256="b" * 64,
                    created_at=datetime.now(UTC),
                ),
                v,
            )
            for sid, v in vectors.items()
        ]
    )
    selector = NearestReference(pg_repo)
    pools = {CATEGORY: (*pool, query)}  # even a pool holding the query never returns it
    chosen = selector.select([query], pools, {})
    assert chosen == {query.sample_id: near_pool}
    # An image that was never indexed is a clear validation error (422 through the API).
    with pytest.raises(ValidationError, match="index-images"):
        selector.select([calibration[2]], {CATEGORY: pool}, {})


def test_nearest_rejects_an_answer_outside_the_pool(env) -> None:
    _settings, catalog, _repo = env
    pool = catalog.train_good("mvtec-loco", CATEGORY, TrainRole.REFERENCE)
    query = catalog.train_good("mvtec-loco", CATEGORY, TrainRole.CALIBRATION)[0]

    class Rogue:
        def nearest_images(self, dataset, sample_id, model_id, candidates, k=1):
            del dataset, model_id, candidates, k
            return [(sample_id, 1.0)]  # the query itself

    with pytest.raises(ValidationError, match="reference-pool"):
        NearestReference(Rogue()).select([query], {CATEGORY: pool}, {})


# --- observation cache -----------------------------------------------------------------------


def test_cache_hit_does_not_call_the_reasoner_or_spend_the_budget(env) -> None:
    settings, catalog, repo = env
    spec = _vlm_spec(limit=6)
    first = IdentifiedReasoner(ANSWERS)
    report1 = _run(settings, catalog, repo, spec, first)
    assert report1.status is BatchStatus.COMPLETED
    assert len(first.requests) == 6 and len(repo.observations) == 6
    m1 = report1.metrics
    assert m1 is not None and m1.vlm_calls == 6 and m1.cache_hits == 0
    assert all(i.reference_id is not None and not i.cache_hit for i in report1.items)

    second = IdentifiedReasoner(ANSWERS)
    report2 = _run(settings, catalog, repo, spec.model_copy(update={"max_vlm_calls": 0}), second)
    assert second.requests == []  # every answer came from the cache
    m2 = report2.metrics
    assert m2 is not None and m2.vlm_calls == 0 and m2.cache_hits == 6 and m2.n_unscored == 0
    assert all(i.cache_hit and i.vlm_requests == 0 for i in report2.items)
    assert [i.predicted_defect for i in report2.items] == [
        i.predicted_defect for i in report1.items
    ]


def test_failed_and_unparsed_answers_are_not_cached(env) -> None:
    settings, catalog, repo = env
    reasoner = IdentifiedReasoner({})  # every answer is None (unparsed / failed)
    report = _run(settings, catalog, repo, _vlm_spec(limit=3), reasoner)
    assert len(reasoner.requests) == 3 and repo.observations == {}
    assert all(i.status is BatchItemStatus.UNPARSED for i in report.items)


def test_a_reasoner_without_identity_is_never_cached(env, tmp_path: Path) -> None:
    _settings, _catalog, repo = env
    reasoner = IdentifiedReasoner({"good": _check(False, 0.9)})
    reasoner.identity = None
    image = tmp_path / "good" / "q.png"
    image.parent.mkdir()
    image.write_bytes(b"png")
    request = VisualCheckRequest(
        query_path=image, exemplar_path=image, skill_name=SKILL_NAME, checklist=CHECKLIST
    )
    cache = ObservationCache(reasoner, repo)
    assert cache.key(request) is None
    assert asyncio.run(cache.visual_check(request)) == _check(False, 0.9)
    assert asyncio.run(cache.visual_check(request)) == _check(False, 0.9)
    assert len(reasoner.requests) == 2 and repo.observations == {}
    reasoner.identity = IDENTITY
    key = cache.key(request)
    assert key is not None and key.reference_sha256 == "none"
    assert key.checklist_sha256 == checklist_sha256(CHECKLIST)


# --- decision rules and calibration ----------------------------------------------------------


def test_good_max_threshold_and_calibrated_rule() -> None:
    assert good_max([0.05, 0.15, 0.1]) == 0.15
    with pytest.raises(ValidationError):
        good_max([])

    def item(label: SampleLabel, status: BatchItemStatus, check: VisualCheckResult | None):
        return BatchItemResult(
            sample_id=f"s{uuid4().hex[:6]}",
            category="c",
            split=SampleSplit.TRAIN,
            label=label,
            anomaly_kind=AnomalyKind.NONE,
            status=status,
            vlm=check,
        )

    items = [
        item(SampleLabel.GOOD, BatchItemStatus.SCORED, _check(False, 0.85)),
        item(SampleLabel.GOOD, BatchItemStatus.SCORED, _check(True, 0.12)),
        item(SampleLabel.GOOD, BatchItemStatus.UNPARSED, None),
        item(SampleLabel.DEFECT, BatchItemStatus.SCORED, _check(True, 0.99)),
    ]
    scores = [score for _sid, score in calibration_scores(items)]
    assert scores == pytest.approx([0.15, 0.12])
    assert good_max(scores) == pytest.approx(0.15)

    scope = calibration_scope(CHECKLIST, IDENTITY, ReferencePolicy.FIXED)

    rule = CalibratedDecision(
        ScoreCalibration(
            calibration_id=uuid4(),
            scope=scope,
            method=CalibrationMethod.GOOD_MAX,
            threshold=good_max(scores),  # exactly the max good score, 1 - 0.85
            dataset="d",
            category="c",
            sample_ids=[],
            created_at=datetime.now(UTC),
        )
    )
    assert rule.vlm_defect(_check(False, 0.84))  # 0.16 > 0.15
    assert not rule.vlm_defect(_check(False, 0.85))  # the max good score itself is not above
    assert rule.vlm_defect(_check(True, 0.2))
    assert not RawDecision(0.6).vlm_defect(_check(True, 0.59))


def test_calibrated_without_a_calibration_is_rejected(env) -> None:
    settings, catalog, repo = env
    spec = _vlm_spec(decision="calibrated")
    with pytest.raises(ValidationError, match="calibrate"):
        resolve_batch(spec, catalog, repo, settings, IDENTITY)
    with pytest.raises(ValidationError, match="model and effort"):
        resolve_batch(spec, catalog, repo, settings, None)
    # WO-036: a local strategy (PatchCore) may be calibrated too; its calibration set is
    # scored at run time, so resolving needs neither a model identity nor a stored row.
    local = resolve_batch(
        BatchSpec(categories=[CATEGORY], decision=DecisionPolicy.CALIBRATED),
        catalog,
        repo,
        settings,
        None,
    )
    assert len(local.calibration_samples) == CALIBRATION_SIZE


def test_calibration_run_stores_good_max_and_feeds_the_calibrated_batch(env) -> None:
    settings, catalog, repo = env
    cal_spec = CalibrationSpec(category=CATEGORY, checklist_skill=SKILL_NAME)
    resolved = resolve_calibration(cal_spec, catalog, repo, settings)
    calibration_ids = {
        r.sample_id for r in catalog.train_good("mvtec-loco", CATEGORY, TrainRole.CALIBRATION)
    }
    assert {r.sample_id for r in resolved.samples} == calibration_ids
    pool_ids = {
        r.sample_id for r in catalog.train_good("mvtec-loco", CATEGORY, TrainRole.REFERENCE)
    }
    assert {r.sample_id for r in resolved.vlm_references.values()} <= pool_ids

    reasoner = IdentifiedReasoner(ANSWERS)
    events: list[str] = []

    async def _emit(event) -> None:
        events.append(event.type.value)

    report = asyncio.run(
        CalibrationRunner(
            settings,
            catalog,
            repo,
            cal_spec,
            resolved,
            IDENTITY,
            reasoner_factory=lambda: reasoner,
            emit=_emit,
        ).run()
    )
    assert report.status is BatchStatus.COMPLETED and report.threshold == pytest.approx(0.1)
    assert events[-1] == "finished" and events.count("finished") == 1
    stored = repo.latest_calibration(calibration_scope(CHECKLIST, IDENTITY, ReferencePolicy.FIXED))
    assert stored is not None and stored.calibration_id == report.calibration_id
    assert set(stored.sample_ids) == calibration_ids

    batch = _run(
        settings, catalog, repo, _vlm_spec(decision="calibrated"), reasoner, IDENTITY
    )
    assert batch.calibration_id == stored.calibration_id
    assert batch.decision_threshold == pytest.approx(0.1)
    logical = [i for i in batch.items if i.anomaly_kind is AnomalyKind.LOGICAL]
    assert logical and all(i.predicted_defect for i in logical)  # 0.3 > 0.1
    goods = [i for i in batch.items if i.label is SampleLabel.GOOD]
    assert goods and not any(i.predicted_defect for i in goods)  # 0.1 is not above 0.1
    # Another effort is another scope: it needs its own calibration.
    with pytest.raises(ValidationError, match="calibrate"):
        resolve_batch(
            _vlm_spec(decision="calibrated"),
            catalog,
            repo,
            settings,
            IDENTITY.model_copy(update={"effort": "high"}),
        )


def test_small_category_has_no_calibration_set(env) -> None:
    settings, catalog, repo = env
    with pytest.raises(ValidationError, match="no calibration set"):
        resolve_calibration(
            CalibrationSpec(category="pushpins", checklist_skill=SKILL_NAME),
            catalog,
            repo,
            settings,
        )


def test_harness_uses_the_calibrated_rule_only_when_a_calibration_exists(env) -> None:
    settings, _catalog, repo = env
    harness = Harness(settings, repo, RuleReasoner(), HashEmbedder())
    reasoner = IdentifiedReasoner({})
    assert isinstance(harness._decision_rule(reasoner, CHECKLIST), RawDecision)

    repo.add_calibration(
        ScoreCalibration(
            calibration_id=uuid4(),
            scope=calibration_scope(CHECKLIST, IDENTITY, ReferencePolicy.FIXED),
            method=CalibrationMethod.GOOD_MAX,
            threshold=0.2,
            dataset="d",
            category="c",
            sample_ids=["x"],
            created_at=datetime.now(UTC),
        )
    )
    rule = harness._decision_rule(reasoner, CHECKLIST)
    assert isinstance(rule, CalibratedDecision) and rule.threshold == 0.2
    assert isinstance(harness._decision_rule(RuleReasoner(), CHECKLIST), RawDecision)


# --- API -------------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_api_calibrated_batch_without_calibration_is_422_and_lists_calibrations(
    env,
) -> None:
    settings, catalog, repo = env
    harness = Harness(settings, repo, RuleReasoner(), HashEmbedder())
    app = create_app(settings, repo, harness, dataset_catalog=catalog)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        body = {
            "categories": [CATEGORY],
            "strategy": "vlm",
            "checklist_skill": SKILL_NAME,
            "decision": "calibrated",
        }
        resp = await client.post("/api/batches", json=body)
        assert resp.status_code == 422, resp.text
        assert "calibrate" in resp.json()["error"]["message"]
        resp = await client.post(
            "/api/calibrations", json={"category": "pushpins", "checklist_skill": SKILL_NAME}
        )
        assert resp.status_code == 422, resp.text
        resp = await client.get("/api/calibrations")
        assert resp.status_code == 200 and resp.json() == []


def test_index_images_is_idempotent(env) -> None:
    _settings, catalog, _repo = env

    class Store:
        def __init__(self) -> None:
            self.rows: dict[str, ImageEmbedding] = {}

        def list_image_embeddings(self, dataset, model_id):
            return [e for e in self.rows.values() if e.model_id == model_id]

        def upsert_image_embeddings(self, rows):
            for entity, vec in rows:
                assert len(vec) == 768
                self.rows[entity.sample_id] = entity

    class Encoder:
        model_id = DINOV2_MODEL_ID

        def __init__(self) -> None:
            self.calls = 0

        def embed(self, path: Path) -> list[float]:
            self.calls += 1
            return [1.0, *([0.0] * 767)]

    store, encoder = Store(), Encoder()
    total = len([r for r in catalog.records("mvtec-loco") if r.category == CATEGORY])
    first = index_images(catalog, store, encoder, "mvtec-loco", CATEGORY)
    assert (first.total, first.embedded, first.unchanged) == (total, total, 0)
    second = index_images(catalog, store, encoder, "mvtec-loco", CATEGORY)
    assert (second.embedded, second.unchanged) == (0, total) and encoder.calls == total


SLEEPER = "import sys, time\ntime.sleep(30)\n"


@pytest.mark.asyncio
async def test_api_calibration_runs_as_a_job_and_holds_the_single_slot(env, tmp_path) -> None:

    settings, catalog, repo = env
    script = tmp_path / "sleeper.py"
    script.write_text(SLEEPER, encoding="utf-8")
    seen: list[list[str]] = []

    def _command(job_id: str, spec_file: Path, events_file: Path) -> list[str]:
        seen.append([job_id, spec_file.name, events_file.name])
        return [sys.executable, str(script)]

    manager = JobManager(
        settings, command_factories={"calibration": _command}, poll_interval_s=0.05
    )
    harness = Harness(settings, repo, RuleReasoner(), HashEmbedder())
    app = create_app(settings, repo, harness, dataset_catalog=catalog, batch_manager=manager)
    transport = httpx.ASGITransport(app=app)
    try:
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.post(
                "/api/calibrations", json={"category": CATEGORY, "checklist_skill": SKILL_NAME}
            )
            assert resp.status_code == 200, resp.text
            job_id = resp.json()["job_id"]
            assert seen and seen[0][0] == job_id
            assert (settings.calibrations_dir / f"{job_id}.spec.json").is_file()
            report = await client.get(f"/api/calibrations/jobs/{job_id}")
            assert report.status_code == 200 and report.json()["status"] == "running"
            busy = await client.post("/api/batches", json={"categories": [CATEGORY]})
            assert busy.status_code == 409
    finally:
        await manager.aclose()
    final = manager.get_report(job_id, "calibration")
    assert final.status is BatchStatus.CANCELLED
