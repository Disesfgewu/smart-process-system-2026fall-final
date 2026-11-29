"""Real PostgreSQL tests: image_embeddings (HNSW cosine), vlm_observations, score_calibrations."""

from __future__ import annotations

import math
import random
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import psycopg
import pytest

from src.core.errors import NotFoundError, ValidationError
from src.db.models import (
    CalibrationScope,
    ImageEmbedding,
    ObservationKey,
    ScoreCalibration,
    VlmObservation,
)
from src.db.repos import Repositories
from src.schemas.common import IMAGE_DIM, CalibrationMethod, ReferencePolicy
from src.schemas.inspection import VisualCheckResult
from src.schemas.llm import ModelIdentity

MODEL = "facebook/dinov2-base"
SHA = "a" * 64
IDENTITY = ModelIdentity(provider="claude", model_name="haiku", effort="low")


@pytest.fixture()
def vlm_repo(repo: Repositories, test_database_url: str) -> Iterator[Repositories]:
    with psycopg.connect(test_database_url, autocommit=True) as conn:
        conn.execute("TRUNCATE image_embeddings, vlm_observations, score_calibrations")
    yield repo


def _unit(vec: list[float]) -> list[float]:
    norm = math.sqrt(sum(v * v for v in vec))
    return [v / norm for v in vec]


def _vec(*head: float, seed: int | None = None) -> list[float]:
    if seed is not None:
        rng = random.Random(seed)
        return _unit([rng.gauss(0.0, 1.0) for _ in range(IMAGE_DIM)])
    return _unit([*head, *([0.0] * (IMAGE_DIM - len(head)))])


def _emb(sample_id: str, dataset: str = "ds") -> ImageEmbedding:
    return ImageEmbedding(
        dataset=dataset,
        sample_id=sample_id,
        model_id=MODEL,
        sha256=SHA,
        created_at=datetime.now(UTC),
    )


def test_schema_has_the_three_tables_and_hnsw_index(
    vlm_repo: Repositories, test_database_url: str
) -> None:
    vlm_repo.ensure_schema()  # idempotent on an existing database
    vlm_repo.ensure_schema()
    with psycopg.connect(test_database_url) as conn:
        tables = {
            r[0]
            for r in conn.execute(
                "SELECT tablename FROM pg_tables WHERE schemaname = 'public'"
            ).fetchall()
        }
        index = conn.execute(
            "SELECT indexdef FROM pg_indexes WHERE indexname = 'idx_image_embeddings_embedding'"
        ).fetchone()
    assert {"image_embeddings", "vlm_observations", "score_calibrations"} <= tables
    assert index is not None and "hnsw" in index[0] and "vector_cosine_ops" in index[0]


def test_upsert_is_idempotent_and_nearest_stays_in_the_pool(vlm_repo: Repositories) -> None:
    rows = [
        (_emb("query"), _vec(1.0, 0.0)),
        (_emb("pool-near"), _vec(0.9, 0.1)),
        (_emb("pool-far"), _vec(0.0, 1.0)),
        (_emb("outside-closest"), _vec(1.0, 0.01)),  # closest of all, but not in the pool
        (_emb("query", dataset="other"), _vec(1.0, 0.0)),
    ]
    vlm_repo.upsert_image_embeddings(rows)
    vlm_repo.upsert_image_embeddings(rows)  # same keys: updated, not duplicated
    listed = vlm_repo.list_image_embeddings("ds", MODEL)
    assert [e.sample_id for e in listed] == ["outside-closest", "pool-far", "pool-near", "query"]

    pool = ["pool-near", "pool-far", "query"]  # the query itself is never its own neighbour
    hits = vlm_repo.nearest_images("ds", "query", MODEL, pool, k=3)
    assert [sid for sid, _sim in hits] == ["pool-near", "pool-far"]
    assert hits[0][1] > hits[1][1] and math.isclose(hits[0][1], 0.9 / math.sqrt(0.82), rel_tol=1e-5)
    with pytest.raises(NotFoundError, match="index-images"):
        vlm_repo.nearest_images("ds", "missing", MODEL, pool)


def test_nearest_to_an_unindexed_vector_stays_in_the_pool(vlm_repo: Repositories) -> None:
    """An online query image has no row: its vector is searched directly, pool only."""
    vlm_repo.upsert_image_embeddings(
        [
            (_emb("pool-near"), _vec(0.9, 0.1)),
            (_emb("pool-far"), _vec(0.0, 1.0)),
            (_emb("outside-closest"), _vec(1.0, 0.01)),
        ]
    )
    query = _vec(1.0, 0.0)
    hits = vlm_repo.nearest_images_to_vector("ds", MODEL, query, ["pool-near", "pool-far"], k=2)
    assert [sid for sid, _sim in hits] == ["pool-near", "pool-far"]
    assert math.isclose(hits[0][1], 0.9 / math.sqrt(0.82), rel_tol=1e-5)
    assert vlm_repo.nearest_images_to_vector("other", MODEL, query, ["pool-near"]) == []
    with pytest.raises(ValidationError):
        vlm_repo.nearest_images_to_vector("ds", MODEL, [1.0, 0.0], ["pool-near"])


def test_hnsw_nearest_with_a_small_pool_among_many_rows(vlm_repo: Repositories) -> None:
    """Iterative HNSW scan: a 4-image pool hidden among 400 rows still gets the true neighbour."""
    vectors = {f"s{i:03d}": _vec(seed=i) for i in range(400)}
    vlm_repo.upsert_image_embeddings([(_emb(sid), vec) for sid, vec in vectors.items()])
    query = "s000"
    pool = ["s101", "s202", "s303", "s399"]

    def cosine(a: list[float], b: list[float]) -> float:
        return sum(x * y for x, y in zip(a, b, strict=True))

    expected = max(pool, key=lambda sid: cosine(vectors[query], vectors[sid]))
    hits = vlm_repo.nearest_images("ds", query, MODEL, pool, k=1)
    assert [sid for sid, _ in hits] == [expected]


def _key(**update: object) -> ObservationKey:
    base = ObservationKey(
        query_sha256="1" * 64,
        reference_sha256="2" * 64,
        exemplar_sha256="3" * 64,
        checklist_sha256="4" * 64,
        prompt_version="vc-1",
        model=IDENTITY,
    )
    return base.model_copy(update=update)


def _observation(key: ObservationKey, defect: bool, confidence: float) -> VlmObservation:
    return VlmObservation(
        observation_id=uuid4(),
        key=key,
        result=VisualCheckResult(defect=defect, confidence=confidence, reason="r", backend="cli"),
        created_at=datetime.now(UTC),
    )


def test_observation_cache_key_is_unique_and_first_answer_wins(vlm_repo: Repositories) -> None:
    key = _key()
    assert vlm_repo.get_observation(key) is None
    first = vlm_repo.put_observation(_observation(key, False, 0.9))
    second = vlm_repo.put_observation(_observation(key, True, 0.7))
    assert second == first and second.result.defect is False
    got = vlm_repo.get_observation(key)
    assert got is not None and got.result.confidence == 0.9
    assert math.isclose(got.anomaly_score, 0.1)
    # Any key field differing is a different observation.
    other_effort = _key(model=IDENTITY.model_copy(update={"effort": "high"}))
    assert vlm_repo.get_observation(other_effort) is None
    assert vlm_repo.get_observation(_key(reference_sha256="none")) is None


def _calibration(scope: CalibrationScope, threshold: float, at: datetime) -> ScoreCalibration:
    return ScoreCalibration(
        calibration_id=uuid4(),
        scope=scope,
        method=CalibrationMethod.GOOD_MAX,
        threshold=threshold,
        dataset="ds",
        category="cat",
        sample_ids=["a", "b"],
        created_at=at,
    )


def test_latest_calibration_of_a_scope_wins_and_history_is_kept(
    vlm_repo: Repositories,
) -> None:
    scope = CalibrationScope(
        checklist_sha256="4" * 64, model=IDENTITY, reference_policy=ReferencePolicy.NEAREST
    )
    t0 = datetime(2026, 11, 29, 10, 0, tzinfo=UTC)
    old = vlm_repo.add_calibration(_calibration(scope, 0.15, t0))
    new = vlm_repo.add_calibration(_calibration(scope, 0.1, t0 + timedelta(minutes=1)))
    fixed = scope.model_copy(update={"reference_policy": ReferencePolicy.FIXED})
    assert vlm_repo.latest_calibration(scope) == new
    assert vlm_repo.latest_calibration(fixed) is None
    assert [c.calibration_id for c in vlm_repo.list_calibrations()] == [
        new.calibration_id,
        old.calibration_id,
    ]
    # reset() (seed) truncates the seeded tables only; derived rows and the schema survive.
    vlm_repo.reset()
    vlm_repo.ensure_schema()
    assert vlm_repo.latest_calibration(scope) == new


def test_local_scorer_scopes_share_the_table_with_vlm_scopes(vlm_repo: Repositories) -> None:
    t0 = datetime(2026, 11, 29, 12, 0, tzinfo=UTC)
    patchcore = CalibrationScope(scorer="patchcore:wrn50")
    winclip = CalibrationScope(scorer="winclip:vit-b16")
    vlm = CalibrationScope(
        checklist_sha256="5" * 64, model=IDENTITY, reference_policy=ReferencePolicy.FIXED
    )
    pc = vlm_repo.add_calibration(_calibration(patchcore, 0.42, t0))
    wc = vlm_repo.add_calibration(_calibration(winclip, 0.51, t0))
    vl = vlm_repo.add_calibration(_calibration(vlm, 0.2, t0))
    assert vlm_repo.latest_calibration(patchcore) == pc
    assert pc.scope.model is None and pc.scope.reference_policy is None
    assert vlm_repo.latest_calibration(winclip) == wc
    assert vlm_repo.latest_calibration(vlm) == vl
    # The category filter: rows are stored for "cat" only.
    assert vlm_repo.latest_calibration(patchcore, "cat") == pc
    assert vlm_repo.latest_calibration(patchcore, "other") is None


def test_ensure_schema_migrates_a_pre_scorer_table_and_old_rows_still_match(
    vlm_repo: Repositories, test_database_url: str
) -> None:
    """A score_calibrations table from before the scorer column keeps its VLM rows usable."""
    row_id = uuid4()
    with psycopg.connect(test_database_url, autocommit=True) as conn:
        conn.execute("DROP TABLE score_calibrations")
        conn.execute(
            """
            CREATE TABLE score_calibrations (
                calibration_id uuid PRIMARY KEY,
                checklist_sha256 text NOT NULL,
                provider text NOT NULL,
                model_name text NOT NULL,
                effort text NOT NULL,
                reference_policy text NOT NULL CHECK (reference_policy IN ('fixed', 'nearest')),
                method text NOT NULL CHECK (method IN ('good_max')),
                threshold double precision NOT NULL CHECK (threshold >= 0 AND threshold <= 1),
                dataset text NOT NULL,
                category text NOT NULL,
                sample_ids text[] NOT NULL,
                created_at timestamptz NOT NULL DEFAULT now()
            )
            """
        )
        conn.execute(
            "INSERT INTO score_calibrations VALUES "
            "(%s, %s, 'claude', 'haiku', 'low', 'nearest', 'good_max', 0.15, 'ds', 'cat', "
            "ARRAY['a'], now())",
            (row_id, "6" * 64),
        )
    try:
        vlm_repo.ensure_schema()
        old_scope = CalibrationScope(
            checklist_sha256="6" * 64, model=IDENTITY, reference_policy=ReferencePolicy.NEAREST
        )
        old = vlm_repo.latest_calibration(old_scope)
        assert old is not None and old.calibration_id == row_id and old.scope.scorer == "vlm"
        local = vlm_repo.add_calibration(
            _calibration(CalibrationScope(scorer="patchcore:wrn50"), 0.3, datetime.now(UTC))
        )
        assert vlm_repo.latest_calibration(CalibrationScope(scorer="patchcore:wrn50")) == local
    finally:
        with psycopg.connect(test_database_url, autocommit=True) as conn:
            conn.execute("DROP TABLE score_calibrations")
        vlm_repo.ensure_schema()


def test_ensure_schema_adds_the_visual_input_columns_and_keeps_old_rows_as_legacy(
    vlm_repo: Repositories, test_database_url: str
) -> None:
    """WO-038: a table without exemplar/prompt/reference columns gains them; old rows stay."""
    row_id = uuid4()
    with psycopg.connect(test_database_url, autocommit=True) as conn:
        conn.execute("DROP TABLE score_calibrations")
        conn.execute(
            """
            CREATE TABLE score_calibrations (
                calibration_id uuid PRIMARY KEY,
                scorer text NOT NULL DEFAULT 'vlm',
                checklist_sha256 text,
                provider text,
                model_name text,
                effort text,
                reference_policy text CHECK (reference_policy IN ('fixed', 'nearest')),
                method text NOT NULL CHECK (method IN ('good_max')),
                threshold double precision NOT NULL CHECK (threshold >= 0 AND threshold <= 1),
                dataset text NOT NULL,
                category text NOT NULL,
                sample_ids text[] NOT NULL,
                created_at timestamptz NOT NULL DEFAULT now()
            )
            """
        )
        conn.execute(
            "INSERT INTO score_calibrations VALUES "
            "(%s, 'vlm', %s, 'claude', 'haiku', 'low', 'fixed', 'good_max', 0.15, 'ds', 'cat', "
            "ARRAY['a'], now())",
            (row_id, "7" * 64),
        )
    try:
        vlm_repo.ensure_schema()
        vlm_repo.ensure_schema()  # idempotent
        (old,) = vlm_repo.list_calibrations()
        assert old.calibration_id == row_id and old.scope.legacy
        assert old.scope.exemplar_sha256 is None and old.scope.reference_id is None
        new_scope = old.scope.model_copy(
            update={"exemplar_sha256": "none", "prompt_version": "vc-1", "reference_id": "8" * 64}
        )
        assert not new_scope.legacy
        assert vlm_repo.latest_calibration(new_scope) is None  # the old row is not a match
        new = vlm_repo.add_calibration(_calibration(new_scope, 0.2, datetime.now(UTC)))
        assert new.scope == new_scope and vlm_repo.latest_calibration(new_scope) == new
        other = new_scope.model_copy(update={"reference_id": "9" * 64})
        assert vlm_repo.latest_calibration(other) is None
        assert vlm_repo.latest_calibration(old.scope) == old  # still readable as itself
        assert len(vlm_repo.list_calibrations()) == 2
    finally:
        with psycopg.connect(test_database_url, autocommit=True) as conn:
            conn.execute("DROP TABLE score_calibrations")
        vlm_repo.ensure_schema()
