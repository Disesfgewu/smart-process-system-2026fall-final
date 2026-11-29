"""Generic checklist (no skill, no exemplar) and calibrated local scorers (PatchCore, WinCLIP)."""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import httpx
import pytest

from src.api.app import create_app
from src.core.config import Settings
from src.core.errors import ValidationError
from src.db.models import NO_REFERENCE, CalibrationScope, ScoreCalibration
from src.schemas.batch import GENERIC_CHECKLIST_NAME, BatchReport, BatchSpec
from src.schemas.calibration import CalibrationSpec
from src.schemas.common import (
    AnomalyKind,
    BatchStatus,
    BatchStrategy,
    BBox,
    CalibrationMethod,
    DecisionPolicy,
    ReferencePolicy,
    SampleLabel,
    TrainRole,
)
from src.schemas.inspection import VisualCheckRequest, VisualCheckResult
from src.schemas.llm import ModelIdentity
from src.services.datasets import DatasetCatalog, ImageVariant
from src.services.embedding import HashEmbedder
from src.services.evaluation.batch import (
    PATCHCORE_SCORER_ID,
    BatchRunner,
    load_generic_checklist,
    resolve_batch,
    select_samples,
)
from src.services.evaluation.calibration import CalibrationRunner, resolve_calibration
from src.services.inspection import Harness
from src.services.llm import RuleReasoner
from src.services.llm.decision import (
    VisualInputs,
    calibration_scope,
    checklist_sha256,
    local_calibration_scope,
)
from src.services.llm.observations import ObservationCache
from src.services.llm.reasoner import build_visual_check_prompt
from src.services.vision.winclip import WINCLIP_SCORER_ID
from tests import helpers
from tests.fakes import InMemoryRepository
from tests.helpers import build_fake_mvtec_loco, make_settings

CATEGORY = "splicing_connectors"
IDENTITY = ModelIdentity(provider="claude", model_name="haiku", effort="low")


@pytest.fixture
def env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[Settings, DatasetCatalog, InMemoryRepository]:
    """Fake LOCO with 60 train/good images and no published skill at all."""
    monkeypatch.setitem(helpers.FAKE_LOCO_LAYOUT[CATEGORY], "train", {"good": 60})
    settings = make_settings(tmp_path)
    build_fake_mvtec_loco(settings.storage_dir)
    return settings, DatasetCatalog(settings), InMemoryRepository()


class Reasoner:
    """Identified VLM double: answers by the label directory of the query image."""

    backend = "fake"

    def __init__(self) -> None:
        self.identity: ModelIdentity | None = IDENTITY
        self.requests: list[VisualCheckRequest] = []

    async def visual_check(self, request: VisualCheckRequest) -> VisualCheckResult | None:
        self.requests.append(request)
        defect = request.query_path.parent.name != "good"
        return VisualCheckResult(defect=defect, confidence=0.8, reason="r", backend="fake")

    async def aclose(self) -> None:
        return None


def _score_by_path(path: Path) -> float:
    """train/good 0.20 + idx/1000, test good 0.21, logical 0.25, structural 0.90."""
    label, split = path.parent.name, path.parent.parent.name
    if split == "train":
        return 0.2 + int(path.stem) / 1000
    return {"good": 0.21, "logical_anomalies": 0.25}.get(label, 0.9)


class FakeWinClip:
    scorer_id = WINCLIP_SCORER_ID

    def __init__(self) -> None:
        self.categories: list[str] = []

    def score(self, query: Path, category: str, references: Sequence[Path]) -> float:
        self.categories.append(category)
        return _score_by_path(query)


class FakeVision:
    def locate(
        self, query: Path, exemplar: Path, threshold: float, references: Sequence[Path] = ()
    ) -> tuple[BBox | None, float]:
        del exemplar, threshold, references
        return None, _score_by_path(query)


def _run(
    settings: Settings,
    catalog: DatasetCatalog,
    repo: InMemoryRepository,
    spec: BatchSpec,
    *,
    reasoner: Reasoner | None = None,
    winclip: FakeWinClip | None = None,
    identity: ModelIdentity | None = None,
) -> BatchReport:
    runner = BatchRunner(
        settings,
        catalog,
        resolve_batch(spec, catalog, repo, settings, identity),
        patchcore_factory=FakeVision,
        winclip_factory=(lambda: winclip) if winclip is not None else None,
        reasoner_factory=lambda: reasoner or pytest.fail("no VLM expected"),
        observations=repo,
        calibrations=repo,
        persist=False,
    )
    return asyncio.run(runner.run())


# --- generic checklist ---------------------------------------------------------------------


def test_generic_source_is_exclusive_and_needs_no_skill() -> None:
    assert BatchSpec(strategy=BatchStrategy.VLM, checklist_generic=True).checklist_generic
    with pytest.raises(ValueError, match="mutually exclusive"):
        BatchSpec(strategy=BatchStrategy.VLM, checklist_generic=True, checklist_skill="a-b")
    with pytest.raises(ValueError, match="checklist_generic"):
        BatchSpec(strategy=BatchStrategy.VLM)
    with pytest.raises(ValueError, match="exactly one"):
        CalibrationSpec(category=CATEGORY, checklist_generic=True, checklist_text="x")
    assert CalibrationSpec(category=CATEGORY, checklist_generic=True).checklist_generic


def test_generic_checklist_comes_from_config_in_english_and_passes_the_audit(env) -> None:
    settings, _catalog, _repo = env
    text = load_generic_checklist(settings)
    assert text == Path("config/generic_checklist.txt").read_text(encoding="utf-8").strip()
    assert text.isascii() and "reference" in text and "logical" in text
    with pytest.raises(ValidationError, match="Cannot read"):
        load_generic_checklist(
            settings.model_copy(update={"generic_checklist_file": Path("missing.txt")})
        )


def test_generic_vlm_batch_runs_without_skill_or_exemplar(env) -> None:
    settings, catalog, repo = env
    reasoner = Reasoner()
    spec = BatchSpec(
        categories=["pushpins"], strategy=BatchStrategy.VLM, checklist_generic=True, limit=4
    )
    report = _run(settings, catalog, repo, spec, reasoner=reasoner)
    assert report.status is BatchStatus.COMPLETED and report.metrics is not None
    assert report.metrics.n_evaluated == 4
    request = reasoner.requests[0]
    assert request.exemplar_path is None and request.reference_path is not None
    assert request.skill_name == GENERIC_CHECKLIST_NAME
    assert request.checklist == load_generic_checklist(settings)
    # The cache key marks the missing exemplar with the sentinel; a rerun is all cache hits.
    key = ObservationCache(reasoner, repo).key(request)
    assert key is not None and key.exemplar_sha256 == "none"
    again = _run(settings, catalog, repo, spec, reasoner=reasoner)
    assert again.metrics is not None and again.metrics.cache_hits == 4
    assert len(reasoner.requests) == 4


def test_prompt_without_exemplar_never_mentions_one(tmp_path: Path) -> None:
    image = tmp_path / "q.png"
    image.write_bytes(b"x")
    base = {"query_path": image, "reference_path": image, "skill_name": "s", "checklist": "c"}
    generic = build_visual_check_prompt(VisualCheckRequest(**base))
    assert "範本" not in generic and "1. 待測影像" in generic and "2. 同製程良品參考影像" in generic
    assert "並與良品參考影像比對" in generic
    with_exemplar = build_visual_check_prompt(VisualCheckRequest(**base, exemplar_path=image))
    assert "2. 工程師框選的瑕疵範本裁切圖" in with_exemplar
    assert "3. 同製程良品參考影像" in with_exemplar
    no_reference = build_visual_check_prompt(
        VisualCheckRequest(query_path=image, skill_name="s", checklist="c")
    )
    assert "範本" not in no_reference and "請只依檢核清單判斷" in no_reference


def test_generic_calibration_is_scoped_to_its_category(env) -> None:
    settings, catalog, repo = env
    cal_spec = CalibrationSpec(category=CATEGORY, checklist_generic=True)
    resolved = resolve_calibration(cal_spec, catalog, repo, settings)
    report = asyncio.run(
        CalibrationRunner(
            settings,
            catalog,
            repo,
            cal_spec,
            resolved,
            IDENTITY,
            reasoner_factory=Reasoner,
        ).run()
    )
    assert report.status is BatchStatus.COMPLETED and report.threshold == pytest.approx(0.2)
    scope = resolved.vlm_scope(CATEGORY, IDENTITY)
    assert scope.checklist_sha256 == checklist_sha256(load_generic_checklist(settings))
    assert scope.exemplar_sha256 == NO_REFERENCE  # the generic checklist shows no exemplar
    assert repo.latest_calibration(scope, CATEGORY) is not None
    calibrated = BatchSpec(
        categories=[CATEGORY],
        strategy=BatchStrategy.VLM,
        checklist_generic=True,
        decision=DecisionPolicy.CALIBRATED,
    )
    batch = _run(settings, catalog, repo, calibrated, reasoner=Reasoner(), identity=IDENTITY)
    assert batch.calibration_id == report.calibration_id
    # The generic checklist is shared by every category: one category's threshold does not
    # carry over to another, and a calibrated batch needs a single category.
    with pytest.raises(ValidationError, match="calibrate"):
        resolve_batch(
            calibrated.model_copy(update={"categories": ["pushpins"]}),
            catalog,
            repo,
            settings,
            IDENTITY,
        )
    with pytest.raises(ValidationError, match="single category"):
        resolve_batch(
            calibrated.model_copy(update={"categories": [CATEGORY, "pushpins"]}),
            catalog,
            repo,
            settings,
            IDENTITY,
        )


# --- calibrated local scorers --------------------------------------------------------------


def _expected_threshold(catalog: DatasetCatalog) -> float:
    calibration = catalog.train_good("mvtec-loco", CATEGORY, TrainRole.CALIBRATION)
    path = lambda r: catalog.image_path(r.dataset, r.sample_id, ImageVariant.THUMB)  # noqa: E731
    return max(_score_by_path(path(r)) for r in calibration)


@pytest.mark.parametrize(
    ("strategy", "scorer_id"),
    [(BatchStrategy.WINCLIP, WINCLIP_SCORER_ID), (BatchStrategy.PATCHCORE, PATCHCORE_SCORER_ID)],
)
def test_calibrated_local_strategy_scores_the_calibration_set_and_stores_it(
    env, strategy: BatchStrategy, scorer_id: str
) -> None:
    settings, catalog, repo = env
    winclip = FakeWinClip()
    spec = BatchSpec(categories=[CATEGORY], strategy=strategy, decision=DecisionPolicy.CALIBRATED)
    report = _run(settings, catalog, repo, spec, winclip=winclip)
    assert report.status is BatchStatus.COMPLETED
    (stored,) = repo.calibrations
    assert stored.scope == CalibrationScope(scorer=scorer_id) == local_calibration_scope(scorer_id)
    assert stored.scope.model is None and stored.scope.checklist_sha256 is None
    assert stored.category == CATEGORY and stored.method is CalibrationMethod.GOOD_MAX
    calibration_ids = {
        r.sample_id for r in catalog.train_good("mvtec-loco", CATEGORY, TrainRole.CALIBRATION)
    }
    assert set(stored.sample_ids) == calibration_ids and len(calibration_ids) == 20
    assert stored.threshold == pytest.approx(_expected_threshold(catalog))
    assert report.calibration_id == stored.calibration_id
    assert report.decision_threshold == pytest.approx(stored.threshold)
    # Report items are the dev batch only; calibration images are never among them.
    assert not {i.sample_id for i in report.items} & calibration_ids
    by_kind = {i.anomaly_kind: i.predicted_defect for i in report.items}
    assert by_kind[AnomalyKind.STRUCTURAL] is True  # 0.90 > threshold
    good = [i for i in report.items if i.label is SampleLabel.GOOD]
    assert good and not any(i.predicted_defect for i in good)  # 0.21 < threshold
    if strategy is BatchStrategy.WINCLIP:
        assert report.patchcore_threshold is None and all(
            i.patchcore_score is None and i.anomaly_score is not None for i in report.items
        )
        assert set(winclip.categories) == {CATEGORY}
    else:
        assert report.patchcore_threshold == pytest.approx(stored.threshold)


def test_raw_winclip_uses_its_fixed_threshold_and_needs_no_calibration(env) -> None:
    settings, catalog, repo = env
    report = _run(
        settings,
        catalog,
        repo,
        BatchSpec(categories=[CATEGORY], strategy=BatchStrategy.WINCLIP),
        winclip=FakeWinClip(),
    )
    assert report.decision_threshold == 0.5 and report.calibration_id is None
    assert not repo.calibrations
    assert report.metrics is not None and report.metrics.auroc is not None
    with pytest.raises(ValidationError, match="no calibration set"):
        resolve_batch(
            BatchSpec(
                categories=["pushpins"],
                strategy=BatchStrategy.WINCLIP,
                decision=DecisionPolicy.CALIBRATED,
            ),
            catalog,
            repo,
            settings,
        )


def test_calibration_scope_validates_scorer_fields_and_old_vlm_scopes_still_match() -> None:
    with pytest.raises(ValueError, match="vlm scope"):
        CalibrationScope(checklist_sha256="a" * 64, reference_policy=ReferencePolicy.FIXED)
    with pytest.raises(ValueError, match="local"):
        CalibrationScope(scorer="patchcore:wrn50", model=IDENTITY)
    with pytest.raises(ValueError):
        CalibrationScope(scorer="Not Valid")
    old = CalibrationScope.model_validate(
        {"checklist_sha256": "b" * 64, "model": IDENTITY.model_dump(), "reference_policy": "fixed"}
    )
    assert old.scorer == "vlm"
    inputs = VisualInputs(
        exemplar_sha256=NO_REFERENCE, reference_policy=ReferencePolicy.FIXED, reference_id="c" * 64
    )
    assert calibration_scope("x", IDENTITY, inputs).scorer == "vlm"
    assert old.legacy and not calibration_scope("x", IDENTITY, inputs).legacy
    repo = InMemoryRepository()
    row = ScoreCalibration(
        calibration_id=uuid4(),
        scope=old,
        method=CalibrationMethod.GOOD_MAX,
        threshold=0.3,
        dataset="mvtec-loco",
        category=CATEGORY,
        sample_ids=[],
        created_at=datetime.now(UTC),
    )
    repo.add_calibration(row)
    assert repo.latest_calibration(old) == row  # the harness looks up without a category
    assert repo.latest_calibration(old, CATEGORY) == row
    assert repo.latest_calibration(old, "pushpins") is None


# --- WO-038: a calibrated batch may not evaluate its calibration images ---------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("strategy", ["patchcore", "winclip"])
async def test_api_calibrated_local_batch_on_train_good_is_422_with_the_overlap(
    env, strategy: str
) -> None:
    settings, catalog, repo = env
    harness = Harness(settings, repo, RuleReasoner(), HashEmbedder())
    app = create_app(settings, repo, harness, dataset_catalog=catalog)
    transport = httpx.ASGITransport(app=app)
    body = {
        "categories": [CATEGORY],
        "splits": ["train"],
        "labels": ["good"],
        "strategy": strategy,
        "decision": "calibrated",
    }
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.post("/api/batches", json=body)
        assert resp.status_code == 422, resp.text
        assert "20 of the 60 evaluated samples overlap" in resp.json()["error"]["message"]
    assert not repo.calibrations
    # The raw decision has no calibration set: the same images resolve (no overlap check).
    raw = BatchSpec.model_validate({**body, "decision": "raw", "limit": 5})
    assert resolve_batch(raw, catalog, repo, settings).calibration_samples == ()


def test_calibrated_local_batch_rejects_a_content_twin_of_a_calibration_image(env) -> None:
    settings, catalog, repo = env
    calibration = catalog.train_good("mvtec-loco", CATEGORY, TrainRole.CALIBRATION)
    spec = BatchSpec(categories=[CATEGORY], decision=DecisionPolicy.CALIBRATED)
    dev = select_samples(catalog.records("mvtec-loco"), spec)
    twin = dev[0].model_copy(update={"sha256": calibration[0].sha256})
    with pytest.raises(ValidationError, match=r"1 of the \d+ evaluated samples overlap"):
        resolve_batch(spec, catalog, repo, settings, samples=[twin, *dev[1:]])
    assert len(resolve_batch(spec, catalog, repo, settings).calibration_samples) == 20
