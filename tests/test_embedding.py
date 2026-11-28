"""Unit tests for HashEmbedder, OpenAIEmbedder, and get_embedder factory."""

from __future__ import annotations

import json
import math
from pathlib import Path

import httpx
import numpy as np
import pytest
from PIL import Image

from evoskill.config import Settings
from evoskill.embedding import (
    IMAGE_DIM,
    TEXT_DIM,
    HashEmbedder,
    OpenAIEmbedder,
    get_embedder,
)
from evoskill.errors import BackendError, NotFoundError, ValidationError


def _cosine(a: list[float], b: list[float]) -> float:
    return float(np.dot(np.asarray(a), np.asarray(b)))


def _l2_norm(vec: list[float]) -> float:
    return float(np.linalg.norm(np.asarray(vec)))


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

    zh_a = embedder.embed_text("積層製造溢料異常與流量過高檢驗")
    zh_b = embedder.embed_text("積層製造溢料瑕疵流量異常檢查")
    zh_c = embedder.embed_text("主軸震動刀具磨耗電流監控")
    assert _cosine(zh_a, zh_b) > _cosine(zh_a, zh_c)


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
    captured: dict[str, object] = {}
    raw_vec = [float((i % 7) + 1) for i in range(TEXT_DIM)]

    def handler(request: httpx.Request) -> httpx.Response:
        captured["method"] = request.method
        captured["url"] = str(request.url)
        captured["auth"] = request.headers.get("authorization")
        captured["body"] = json.loads(request.content.decode("utf-8"))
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

    result = embedder.embed_text("check extrusion flow rate")
    assert captured["method"] == "POST"
    assert captured["url"] == "https://api.example.test/v1/embeddings"
    assert captured["auth"] == "Bearer test-secret-key"
    assert captured["body"] == {
        "model": "text-embedding-3-small",
        "input": "check extrusion flow rate",
    }
    assert len(result) == TEXT_DIM
    assert math.isclose(_l2_norm(result), 1.0, rel_tol=1e-6)

    # Image embedding delegates to HashEmbedder
    sample_img = tmp_path / "sample.png"
    Image.new("RGB", (32, 32), color=(40, 120, 220)).save(sample_img)
    img_vec = embedder.embed_image(sample_img)
    assert len(img_vec) == IMAGE_DIM
    assert math.isclose(_l2_norm(img_vec), 1.0, rel_tol=1e-6)
    assert img_vec == HashEmbedder().embed_image(sample_img)


def test_openai_embedder_dimension_and_http_errors() -> None:
    wrong_dim_client = httpx.Client(
        transport=httpx.MockTransport(
            lambda _req: httpx.Response(
                200,
                json={"data": [{"embedding": [0.1, 0.2, 0.3]}]},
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


def test_get_embedder_factory() -> None:
    hash_emb = get_embedder(Settings(embedder="hash"))
    assert isinstance(hash_emb, HashEmbedder)

    openai_emb = get_embedder(
        Settings(
            embedder="openai",
            embedding_api_key="sk-mock",
            embedding_url="https://api.example.test/v1",
            embedding_model="text-embedding-3-small",
        )
    )
    assert isinstance(openai_emb, OpenAIEmbedder)

    with pytest.raises(ValidationError):
        get_embedder(Settings(embedder="openai", embedding_api_key=None))
