"""Unit tests for HashEmbedder, OpenAIEmbedder, get_embedder factory, and role propagation."""

from __future__ import annotations

import json
import math
import shutil
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import httpx
import mcp.types as types
import numpy as np
import pytest
from mcp import ClientSession
from mcp.shared.memory import create_connected_server_and_client_session
from PIL import Image

from evoskill.config import Settings, storage_uri
from evoskill.domain import (
    AuditLog,
    Exemplar,
    InspectionSession,
    Metric,
    PublishResult,
    RagChunk,
    RagHit,
    RiskLevel,
    RunEvent,
    SensorRagResult,
    SensorReading,
    SessionStatus,
    Skill,
    SkillSpec,
)
from evoskill.embedding import (
    IMAGE_DIM,
    TEXT_DIM,
    EmbedRole,
    HashEmbedder,
    OpenAIEmbedder,
    get_embedder,
)
from evoskill.errors import BackendError, NotFoundError, ValidationError
from evoskill.harness import ElicitationFn, Harness
from evoskill.llm import RuleReasoner
from evoskill.mcp_server import build_server
from evoskill.seed import TlCaxtonSource, seed
from evoskill.skills import cp_score, render_skill_md, skill_uri

FIXTURE_PARQUET = Path(__file__).resolve().parent / "fixtures" / "tl_caxton_sample.parquet"


def _cosine(a: list[float], b: list[float]) -> float:
    return float(np.dot(np.asarray(a), np.asarray(b)))


def _l2_norm(vec: list[float]) -> float:
    return float(np.linalg.norm(np.asarray(vec)))


def _mock_raw_vec() -> list[float]:
    return [float((i % 7) + 1) for i in range(TEXT_DIM)]


def test_hash_embedder_text_properties() -> None:
    embedder = HashEmbedder()
    v1 = embedder.embed_text("over extrusion defect on additive manufacturing bed")
    v2 = embedder.embed_text("over extrusion defect on additive manufacturing bed")
    v_similar = embedder.embed_text("over extrusion anomaly on additive manufacturing layer")
    v_unrelated = embedder.embed_text("spindle current chatter in five axis cnc milling")
    v_empty = embedder.embed_text("")

    assert len(v1) == TEXT_DIM == 1536
    assert len(v_empty) == TEXT_DIM
    assert math.isclose(_l2_norm(v1), 1.0, rel_tol=1e-6)
    assert math.isclose(_l2_norm(v_empty), 1.0, rel_tol=1e-6)
    assert v1 == v2
    assert _cosine(v1, v_similar) > _cosine(v1, v_unrelated)

    # HashEmbedder ignores role and returns identical vectors for query and document.
    q_vec = embedder.embed_text("additive manufacturing flow rate", role="query")
    d_vec = embedder.embed_text("additive manufacturing flow rate", role="document")
    assert q_vec == d_vec

    zh_a = embedder.embed_text("積層製造溢料異常與流量過高檢驗")
    zh_b = embedder.embed_text("積層製造溢料瑕疵流量異常檢查")
    zh_c = embedder.embed_text("主軸震動刀具磨耗電流監控")
    assert _cosine(zh_a, zh_b) > _cosine(zh_a, zh_c)


@pytest.mark.parametrize("bad_role", ["passage", "", "QUERY", "doc"])
def test_embed_text_invalid_role_raises_validation_error(bad_role: str) -> None:
    hash_embedder = HashEmbedder()
    with pytest.raises(ValidationError, match="Invalid embedding role"):
        hash_embedder.embed_text("hello", role=bad_role)  # type: ignore[arg-type]

    requests_sent = 0

    def handler(_req: httpx.Request) -> httpx.Response:
        nonlocal requests_sent
        requests_sent += 1
        return httpx.Response(200, json={"data": [{"embedding": _mock_raw_vec()}]})

    openai_embedder = OpenAIEmbedder(
        api_key="test-key",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    with pytest.raises(ValidationError, match="Invalid embedding role"):
        openai_embedder.embed_text("hello", role=bad_role)  # type: ignore[arg-type]
    assert requests_sent == 0


def test_hash_embedder_image_properties(tmp_path: Path) -> None:
    embedder = HashEmbedder()

    img_a = tmp_path / "a.png"
    img_b = tmp_path / "b.png"
    img_black = tmp_path / "black.png"
    Image.new("RGB", (64, 64), color=(200, 40, 20)).save(img_a)
    Image.new("RGB", (64, 64), color=(190, 50, 25)).save(img_b)
    Image.new("RGB", (32, 32), color=(0, 0, 0)).save(img_black)

    va1 = embedder.embed_image(img_a)
    va2 = embedder.embed_image(img_a)
    vb = embedder.embed_image(img_b)
    vblack = embedder.embed_image(img_black)

    assert len(va1) == IMAGE_DIM == 768
    assert len(vblack) == IMAGE_DIM
    assert math.isclose(_l2_norm(va1), 1.0, rel_tol=1e-6)
    assert math.isclose(_l2_norm(vblack), 1.0, rel_tol=1e-6)
    assert va1 == va2
    assert _cosine(va1, vb) > 0.99

    with pytest.raises(NotFoundError):
        embedder.embed_image(tmp_path / "missing.png")

    corrupt = tmp_path / "corrupt.png"
    corrupt.write_bytes(b"not-a-valid-image")
    with pytest.raises(ValidationError):
        embedder.embed_image(corrupt)


def test_openai_embedder_with_mock_transport(tmp_path: Path) -> None:
    captured: list[dict[str, object]] = []
    raw_vec = _mock_raw_vec()

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(
            {
                "method": request.method,
                "url": str(request.url),
                "auth": request.headers.get("authorization"),
                "body": json.loads(request.content.decode("utf-8")),
            }
        )
        return httpx.Response(
            200,
            json={"data": [{"index": 0, "embedding": raw_vec}]},
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    embedder = OpenAIEmbedder(
        api_key="test-secret-key",
        base_url="https://api.example.test/v1",
        model="text-embedding-3-small",
        client=client,
    )

    result_q = embedder.embed_text("check extrusion flow rate")
    result_d = embedder.embed_text("extrusion troubleshooting passage", role="document")

    assert len(captured) == 2
    assert captured[0]["method"] == "POST"
    assert captured[0]["url"] == "https://api.example.test/v1/embeddings"
    assert captured[0]["auth"] == "Bearer test-secret-key"
    assert captured[0]["body"] == {
        "model": "text-embedding-3-small",
        "input": "check extrusion flow rate",
        "dimensions": TEXT_DIM,
    }
    assert "input_type" not in captured[0]["body"]  # type: ignore[operator]
    assert captured[1]["body"] == {
        "model": "text-embedding-3-small",
        "input": "extrusion troubleshooting passage",
        "dimensions": TEXT_DIM,
    }
    assert "input_type" not in captured[1]["body"]  # type: ignore[operator]

    assert len(result_q) == TEXT_DIM
    assert math.isclose(_l2_norm(result_q), 1.0, rel_tol=1e-6)
    assert len(result_d) == TEXT_DIM
    assert math.isclose(_l2_norm(result_d), 1.0, rel_tol=1e-6)

    # Image embedding delegates to HashEmbedder
    sample_img = tmp_path / "sample.png"
    Image.new("RGB", (32, 32), color=(40, 120, 220)).save(sample_img)
    img_vec = embedder.embed_image(sample_img)
    assert len(img_vec) == IMAGE_DIM
    assert math.isclose(_l2_norm(img_vec), 1.0, rel_tol=1e-6)
    assert img_vec == HashEmbedder().embed_image(sample_img)


def test_openai_embedder_asymmetric_input_type_options() -> None:
    raw_vec = _mock_raw_vec()

    def _make_recorder() -> tuple[list[dict[str, Any]], httpx.Client]:
        bodies: list[dict[str, Any]] = []

        def handler(request: httpx.Request) -> httpx.Response:
            bodies.append(json.loads(request.content.decode("utf-8")))
            return httpx.Response(200, json={"data": [{"embedding": raw_vec}]})

        return bodies, httpx.Client(transport=httpx.MockTransport(handler))

    # 1. Both query_type and document_type configured (NVIDIA asymmetric model pattern)
    bodies, client = _make_recorder()
    both = OpenAIEmbedder(
        api_key="k",
        base_url="https://integrate.api.nvidia.com/v1",
        model="nvidia/nemotron-3.5-embed-1b",
        client=client,
        query_type="query",
        document_type="passage",
    )
    both.embed_text("find over-extrusion", role="query")
    both.embed_text("over-extrusion occurs above 110%", role="document")
    assert bodies == [
        {
            "model": "nvidia/nemotron-3.5-embed-1b",
            "input": "find over-extrusion",
            "dimensions": TEXT_DIM,
            "input_type": "query",
        },
        {
            "model": "nvidia/nemotron-3.5-embed-1b",
            "input": "over-extrusion occurs above 110%",
            "dimensions": TEXT_DIM,
            "input_type": "passage",
        },
    ]

    # 2. Only query_type configured -> document role omits input_type
    bodies_q, client_q = _make_recorder()
    query_only = OpenAIEmbedder(
        api_key="k",
        client=client_q,
        query_type="query",
        document_type=None,
    )
    query_only.embed_text("q", role="query")
    query_only.embed_text("d", role="document")
    assert bodies_q[0]["dimensions"] == TEXT_DIM
    assert bodies_q[0]["input_type"] == "query"
    assert bodies_q[1]["dimensions"] == TEXT_DIM
    assert "input_type" not in bodies_q[1]

    # 3. Only document_type configured -> query role omits input_type
    bodies_d, client_d = _make_recorder()
    doc_only = OpenAIEmbedder(
        api_key="k",
        client=client_d,
        query_type=None,
        document_type="passage",
    )
    doc_only.embed_text("q", role="query")
    doc_only.embed_text("d", role="document")
    assert bodies_d[0]["dimensions"] == TEXT_DIM
    assert "input_type" not in bodies_d[0]
    assert bodies_d[1]["dimensions"] == TEXT_DIM
    assert bodies_d[1]["input_type"] == "passage"

    # 4. Empty/whitespace input types are treated as unset
    bodies_blank, client_blank = _make_recorder()
    blank = OpenAIEmbedder(
        api_key="k",
        client=client_blank,
        query_type="   ",
        document_type="",
    )
    blank.embed_text("q", role="query")
    blank.embed_text("d", role="document")
    assert "input_type" not in bodies_blank[0]
    assert "input_type" not in bodies_blank[1]


def test_openai_embedder_dimension_and_http_errors() -> None:
    for wrong_vec in ([0.1, 0.2, 0.3], [0.1] * 2048):
        wrong_dim_client = httpx.Client(
            transport=httpx.MockTransport(
                lambda _req, vec=wrong_vec: httpx.Response(
                    200,
                    json={"data": [{"embedding": vec}]},
                )
            )
        )
        embedder_bad_dim = OpenAIEmbedder(api_key="k", client=wrong_dim_client)
        with pytest.raises(BackendError, match="dimension mismatch"):
            embedder_bad_dim.embed_text("hello")

    http_err_client = httpx.Client(
        transport=httpx.MockTransport(
            lambda _req: httpx.Response(401, json={"error": "invalid api key"})
        )
    )
    embedder_http_err = OpenAIEmbedder(api_key="k", client=http_err_client)
    with pytest.raises(BackendError, match="HTTP 401"):
        embedder_http_err.embed_text("hello")


def test_openai_embedder_retries_502_twice_then_succeeds() -> None:
    raw_vec = _mock_raw_vec()
    statuses = [502, 502, 200]
    calls = 0
    sleeps: list[float] = []

    def handler(_req: httpx.Request) -> httpx.Response:
        nonlocal calls
        status = statuses[calls]
        calls += 1
        if status == 200:
            return httpx.Response(200, json={"data": [{"embedding": raw_vec}]})
        return httpx.Response(status, text="Upstream request failed")

    embedder = OpenAIEmbedder(
        api_key="k",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
        sleep=sleeps.append,
    )
    vec = embedder.embed_text("over-extrusion flow rate")

    assert len(vec) == TEXT_DIM
    assert math.isclose(_l2_norm(vec), 1.0, rel_tol=1e-6)
    assert calls == 3
    assert sleeps == [0.5, 1.0]


def test_openai_embedder_exhausts_503_retries_and_raises_backend_error() -> None:
    calls = 0
    sleeps: list[float] = []

    def handler(_req: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(503, text="Service unavailable")

    embedder = OpenAIEmbedder(
        api_key="k",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
        sleep=sleeps.append,
    )
    with pytest.raises(BackendError, match="HTTP 503"):
        embedder.embed_text("transient outage")

    assert calls == 4
    assert sleeps == [0.5, 1.0, 2.0]


@pytest.mark.parametrize("retry_status", [429, 500, 502, 503, 504])
def test_openai_embedder_retries_transient_http_statuses(retry_status: int) -> None:
    raw_vec = _mock_raw_vec()
    calls = 0
    sleeps: list[float] = []

    def handler(_req: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(retry_status, text="transient error")
        return httpx.Response(200, json={"data": [{"embedding": raw_vec}]})

    embedder = OpenAIEmbedder(
        api_key="k",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
        sleep=sleeps.append,
    )
    vec = embedder.embed_text("retryable status check")

    assert len(vec) == TEXT_DIM
    assert calls == 2
    assert sleeps == [0.5]


@pytest.mark.parametrize("client_error_status", [400, 401, 403, 404, 422])
def test_openai_embedder_does_not_retry_non_429_4xx_errors(client_error_status: int) -> None:
    calls = 0
    sleeps: list[float] = []

    def handler(_req: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(client_error_status, text="client error")

    embedder = OpenAIEmbedder(
        api_key="k",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
        sleep=sleeps.append,
    )
    with pytest.raises(BackendError, match=f"HTTP {client_error_status}"):
        embedder.embed_text("bad request")

    assert calls == 1
    assert sleeps == []


def test_openai_embedder_retries_connection_errors() -> None:
    raw_vec = _mock_raw_vec()
    calls = 0
    sleeps: list[float] = []

    def handler(req: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls <= 2:
            raise httpx.ConnectError("connection reset by peer", request=req)
        return httpx.Response(200, json={"data": [{"embedding": raw_vec}]})

    embedder = OpenAIEmbedder(
        api_key="k",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
        sleep=sleeps.append,
    )
    vec = embedder.embed_text("connection retry")
    assert len(vec) == TEXT_DIM
    assert calls == 3
    assert sleeps == [0.5, 1.0]

    # Exhausted connection errors raise BackendError after 4 attempts.
    fail_calls = 0
    fail_sleeps: list[float] = []

    def always_fail(req: httpx.Request) -> httpx.Response:
        nonlocal fail_calls
        fail_calls += 1
        raise httpx.ConnectError("network unreachable", request=req)

    failing_embedder = OpenAIEmbedder(
        api_key="k",
        client=httpx.Client(transport=httpx.MockTransport(always_fail)),
        sleep=fail_sleeps.append,
    )
    with pytest.raises(BackendError, match="Embedding API request failed"):
        failing_embedder.embed_text("connection failure")
    assert fail_calls == 4
    assert fail_sleeps == [0.5, 1.0, 2.0]


def test_openai_embedder_validates_retry_configuration() -> None:
    with pytest.raises(ValidationError, match="max_attempts"):
        OpenAIEmbedder(api_key="k", max_attempts=0)
    with pytest.raises(ValidationError, match="backoff_base_s"):
        OpenAIEmbedder(api_key="k", backoff_base_s=-0.1)


@pytest.mark.parametrize(
    "bad_embedding",
    [
        [[0.1, 0.2]] * TEXT_DIM,
        [[0.1]] * TEXT_DIM,
        [[0.1] * TEXT_DIM],
        ["0.5"] * TEXT_DIM,
        [True] * TEXT_DIM,
    ],
)
def test_openai_embedder_rejects_nested_or_non_numeric_vectors(
    bad_embedding: list[object],
) -> None:
    client = httpx.Client(
        transport=httpx.MockTransport(
            lambda _req: httpx.Response(
                200,
                json={"data": [{"embedding": bad_embedding}]},
            )
        )
    )
    embedder = OpenAIEmbedder(api_key="k", client=client)
    with pytest.raises(BackendError):
        embedder.embed_text("nested array check")


def test_get_embedder_factory(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in (
        "EVOSKILL_EMBEDDER",
        "EVOSKILL_EMBEDDING_API_KEY",
        "EVOSKILL_EMBEDDING_URL",
        "EVOSKILL_EMBEDDING_MODEL",
        "EVOSKILL_EMBEDDING_QUERY_TYPE",
        "EVOSKILL_EMBEDDING_DOCUMENT_TYPE",
    ):
        monkeypatch.delenv(var, raising=False)

    hash_emb = get_embedder(Settings(embedder="hash", _env_file=None))
    assert isinstance(hash_emb, HashEmbedder)

    captured_bodies: list[dict[str, Any]] = []
    raw_vec = _mock_raw_vec()

    def _mock_handler(request: httpx.Request) -> httpx.Response:
        captured_bodies.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(200, json={"data": [{"embedding": raw_vec}]})

    real_client_cls = httpx.Client
    monkeypatch.setattr(
        httpx,
        "Client",
        lambda **_kw: real_client_cls(transport=httpx.MockTransport(_mock_handler)),
    )

    openai_emb = get_embedder(
        Settings(
            embedder="openai",
            embedding_api_key="sk-mock",
            embedding_url="https://integrate.api.nvidia.com/v1",
            embedding_model="nvidia/nemotron-3.5-embed-1b",
            embedding_query_type="query",
            embedding_document_type="passage",
            _env_file=None,
        )
    )
    assert isinstance(openai_emb, OpenAIEmbedder)
    openai_emb.embed_text("inspect flow", role="query")
    openai_emb.embed_text("flow rate guide", role="document")
    assert captured_bodies == [
        {
            "model": "nvidia/nemotron-3.5-embed-1b",
            "input": "inspect flow",
            "dimensions": TEXT_DIM,
            "input_type": "query",
        },
        {
            "model": "nvidia/nemotron-3.5-embed-1b",
            "input": "flow rate guide",
            "dimensions": TEXT_DIM,
            "input_type": "passage",
        },
    ]

    captured_bodies.clear()
    openai_default = get_embedder(
        Settings(
            embedder="openai",
            embedding_api_key="sk-mock",
            embedding_url="https://api.example.test/v1",
            embedding_model="text-embedding-3-small",
            _env_file=None,
        )
    )
    openai_default.embed_text("plain query", role="query")
    openai_default.embed_text("plain doc", role="document")
    assert "input_type" not in captured_bodies[0]
    assert "input_type" not in captured_bodies[1]

    with pytest.raises(ValidationError):
        get_embedder(Settings(embedder="openai", embedding_api_key=None, _env_file=None))


# --- Call-site role propagation tests (recording fake Embedder, no DB required) ---


class _RecordingEmbedder:
    """Fake Embedder delegating to HashEmbedder while recording (text, role) calls."""

    def __init__(self) -> None:
        self._inner = HashEmbedder()
        self.text_calls: list[tuple[str, EmbedRole]] = []

    def embed_text(self, text: str, role: EmbedRole = "query") -> list[float]:
        vec = self._inner.embed_text(text, role=role)
        self.text_calls.append((text, role))
        return vec

    def embed_image(self, path: Path) -> list[float]:
        return self._inner.embed_image(path)


class _InMemoryRepo:
    """Minimal in-memory Repository double for verifying embed_text roles without PostgreSQL."""

    def __init__(self) -> None:
        self.sessions: dict[UUID, InspectionSession] = {}
        self.readings: dict[UUID, list[SensorReading]] = {}
        self.exemplars: dict[UUID, Exemplar] = {}
        self.chunks: list[tuple[RagChunk, list[float]]] = []
        self.skills: dict[str, tuple[Skill, list[float]]] = {}
        self.audit_logs: list[AuditLog] = []

    def reset(self) -> None:
        self.sessions.clear()
        self.readings.clear()
        self.exemplars.clear()
        self.chunks.clear()
        self.skills.clear()
        self.audit_logs.clear()

    def create_session(self, session: InspectionSession) -> InspectionSession:
        self.sessions[session.session_id] = session
        return session

    def get_session(self, session_id: UUID) -> InspectionSession:
        if session_id not in self.sessions:
            raise NotFoundError(f"Session not found: {session_id}")
        return self.sessions[session_id]

    def add_readings(self, readings: list[SensorReading]) -> None:
        for reading in readings:
            self.readings.setdefault(reading.session_id, []).append(reading)

    def list_readings(self, session_id: UUID) -> list[SensorReading]:
        return list(self.readings.get(session_id, []))

    def reference_ranges(self, _process_type: str) -> dict[Metric, tuple[float, float]]:
        return {}

    def get_exemplar(self, exemplar_id: UUID) -> Exemplar:
        if exemplar_id not in self.exemplars:
            raise NotFoundError(f"Exemplar not found: {exemplar_id}")
        return self.exemplars[exemplar_id]

    def add_chunks(self, items: list[tuple[RagChunk, list[float]]]) -> None:
        self.chunks.extend(items)

    def search_chunks(
        self,
        query_emb: list[float],
        top_k: int = 3,
        query_text: str | None = None,
    ) -> list[RagHit]:
        del query_text
        scored = [
            RagHit(chunk=chunk, similarity=_cosine(query_emb, emb))
            for chunk, emb in self.chunks
        ]
        scored.sort(key=lambda hit: hit.similarity, reverse=True)
        return scored[:top_k]

    def publish_skill(self, skill: Skill, desc_emb: list[float]) -> Skill:
        self.skills[skill.spec.name] = (skill, desc_emb)
        return skill

    def get_skill(self, name: str) -> Skill:
        if name not in self.skills:
            raise NotFoundError(f"Skill not found: {name}")
        return self.skills[name][0]

    def search_skills(self, query_emb: list[float], top_k: int = 3) -> list[tuple[Skill, float]]:
        scored = [
            (skill, _cosine(query_emb, emb)) for skill, emb in self.skills.values()
        ]
        scored.sort(key=lambda pair: pair[1], reverse=True)
        return scored[:top_k]

    def add_audit_log(self, log: AuditLog) -> AuditLog:
        self.audit_logs.append(log)
        return log


def test_seed_embeds_rag_chunks_and_base_skill_with_document_role(tmp_path: Path) -> None:
    storage_dir = tmp_path / "storage"
    caxton_cache = storage_dir / "datasets" / "tl-caxton"
    caxton_cache.mkdir(parents=True)
    shutil.copyfile(FIXTURE_PARQUET, caxton_cache / "tl_caxton_sample.parquet")

    docs_dir = tmp_path / "docs"
    docs_dir.mkdir()
    chunk_texts = [
        "Over-extrusion occurs when volumetric flow exceeds nominal calibration.",
        "Reference telemetry ranges use mean plus or minus three standard deviations.",
    ]
    (docs_dir / "guide.txt").write_text("\f".join(chunk_texts), encoding="utf-8")

    settings = Settings(storage_dir=storage_dir, _env_file=None)
    repo = _InMemoryRepo()
    recorder = _RecordingEmbedder()

    counts = seed(
        settings,
        repo,  # type: ignore[arg-type]
        recorder,
        sources=[TlCaxtonSource(seed=42)],
        docs_dir=docs_dir,
    )

    assert counts["rag_chunks"] == 2
    assert counts["skill_registry"] == 1
    assert len(recorder.text_calls) == 3
    assert all(role == "document" for _text, role in recorder.text_calls)

    embedded_texts = [text for text, _role in recorder.text_calls]
    for expected_chunk in chunk_texts:
        assert expected_chunk in embedded_texts
    base_skill = repo.get_skill("general-inspection")
    assert base_skill.spec.description in embedded_texts


@pytest.mark.asyncio
async def test_mcp_server_and_harness_embed_roles(tmp_path: Path) -> None:
    storage_dir = tmp_path / "storage"
    storage_dir.mkdir(parents=True)
    settings = Settings(storage_dir=storage_dir, embedder="hash", _env_file=None)
    repo = _InMemoryRepo()
    now = datetime.now(UTC)

    session = repo.create_session(
        InspectionSession(
            session_id=uuid4(),
            asset_code="am-role-01",
            process_type="am",
            image_uri=storage_uri("images/sample.jpg"),
            status=SessionStatus.PENDING,
            created_at=now,
        )
    )
    exemplar_id = uuid4()
    repo.exemplars[exemplar_id] = Exemplar(
        exemplar_id=exemplar_id,
        defect_name="over-extrusion",
        crop_uri=storage_uri(f"exemplars/{exemplar_id}.png"),
        created_at=now,
    )

    seed_embedder = HashEmbedder()
    chunk = RagChunk(
        chunk_id=uuid4(),
        doc_title="NIST.AMS.300-1",
        page_no=1,
        content_text="Flow rate drift causes over-extrusion blobs.",
    )
    repo.add_chunks([(chunk, seed_embedder.embed_text(chunk.content_text, role="document"))])

    base_spec = SkillSpec(
        name="general-inspection",
        description="Baseline manufacturing inspection skill.",
        version="1.0.0",
        requires=[],
        risk_level=RiskLevel.L0,
        process_type=None,
        rag_query="additive manufacturing flow rate quality guidance",
    )
    base_md = render_skill_md(base_spec, "# General Inspection\n\nCheck telemetry and RAG.")
    repo.publish_skill(
        Skill(
            skill_id=uuid4(),
            spec=base_spec,
            mcp_uri=skill_uri(base_spec.name),
            body_md=base_md,
            cp_score=cp_score(base_spec, base_md),
            created_at=now,
        ),
        seed_embedder.embed_text(base_spec.description, role="document"),
    )

    recorder = _RecordingEmbedder()
    server = build_server(settings, repo, recorder)  # type: ignore[arg-type]

    async def _accept_elicitation(
        _ctx: Any, _params: types.ElicitRequestParams
    ) -> types.ElicitResult:
        return types.ElicitResult(action="accept", content={"approved": True})

    # 1. MCP query_sensor_and_rag uses role="query"; distill_and_publish_skill uses role="document"
    async with create_connected_server_and_client_session(
        server, elicitation_callback=_accept_elicitation
    ) as client:
        rag_call = await client.call_tool(
            "query_sensor_and_rag",
            {
                "session_id": str(session.session_id),
                "query_text": "check extrusion flow drift",
                "top_k": 1,
            },
        )
        assert rag_call.isError is False
        assert isinstance(rag_call.content[0], types.TextContent)
        SensorRagResult.model_validate_json(rag_call.content[0].text)
        assert recorder.text_calls == [("check extrusion flow drift", "query")]

        recorder.text_calls.clear()
        new_spec = SkillSpec(
            name="over-extrusion",
            description="Detect over-extrusion using flow rate and visual exemplar.",
            version="1.0.0",
            requires=["general-inspection"],
            risk_level=RiskLevel.L0,
            process_type="am",
            exemplar_id=exemplar_id,
            threshold=0.6,
            rag_query="over-extrusion troubleshooting",
        )
        rule_md = render_skill_md(new_spec, "# Over Extrusion\n\nInspect nozzle area.")
        pub_call = await client.call_tool(
            "distill_and_publish_skill",
            {
                "defect_name": "over-extrusion",
                "exemplar_id": str(exemplar_id),
                "rule_md": rule_md,
                "requires": ["general-inspection"],
                "session_id": str(session.session_id),
            },
        )
        assert pub_call.isError is False
        assert isinstance(pub_call.content[0], types.TextContent)
        pub_res = PublishResult.model_validate_json(pub_call.content[0].text)
        assert pub_res.published is True
        assert recorder.text_calls == [(new_spec.description, "document")]

    # 2. Harness.inspect selects skills with role="query" (and MCP RAG query uses role="query")
    recorder.text_calls.clear()
    # Keep only general-inspection so inspect does not invoke oneshot_visual_locate
    repo.skills.pop("over-extrusion", None)

    @asynccontextmanager
    async def _in_memory_connect(
        elicitation_callback: ElicitationFn | None,
        client_info: types.Implementation,
    ) -> AsyncIterator[ClientSession]:
        async with create_connected_server_and_client_session(
            server,
            elicitation_callback=elicitation_callback,
            client_info=client_info,
        ) as mcp_client:
            yield mcp_client

    harness = Harness(
        settings,
        repo,  # type: ignore[arg-type]
        RuleReasoner(),
        recorder,
        connect=_in_memory_connect,
    )
    events: list[RunEvent] = []

    async def _collect(event: RunEvent) -> None:
        events.append(event)

    question = "Inspect workpiece for extrusion anomalies."
    await harness.inspect(session.session_id, question, _collect)

    assert recorder.text_calls == [
        (question, "query"),
        (base_spec.rag_query, "query"),
    ]
