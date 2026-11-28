"""Dataset catalog API: summaries, paging/filters, safe image serving, idempotent import."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from src.api.app import create_app
from src.api.routes.datasets import import_asset_code
from src.core.config import storage_path
from src.db.repos import Repositories
from src.schemas.common import SessionStatus
from src.schemas.dataset import SamplePage
from src.services.embedding import HashEmbedder
from src.services.inspection import Harness
from src.services.llm import RuleReasoner
from tests.helpers import build_fake_mvtec_loco, in_memory_connect, make_settings

SEED_FILES = ("splicing_connectors/test/good/000.png",)


def _app(repo: Repositories, database_url: str, tmp_path: Path):
    settings = make_settings(tmp_path, database_url)
    build_fake_mvtec_loco(settings.storage_dir, seed_files=SEED_FILES)
    embedder = HashEmbedder()
    harness = Harness(
        settings,
        repo,
        RuleReasoner(),
        embedder,
        connect=in_memory_connect(settings, repo, embedder),
    )
    return create_app(settings, repo, harness), settings


@pytest.mark.asyncio
async def test_dataset_summary_pagination_and_filters(
    repo: Repositories, test_database_url: str, tmp_path: Path
) -> None:
    app, settings = _app(repo, test_database_url, tmp_path)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        resp = await client.get("/api/datasets")
        assert resp.status_code == 200
        [summary] = resp.json()
        assert summary["name"] == "mvtec-loco"
        assert summary["total"] == 40
        assert summary["in_seed_slice"] == 1
        assert (settings.dataset_splits_dir / "mvtec-loco.json").is_file()

        first = SamplePage.model_validate(
            (await client.get("/api/datasets/mvtec-loco/samples?limit=15")).json()
        )
        second = SamplePage.model_validate(
            (await client.get("/api/datasets/mvtec-loco/samples?limit=15&offset=15")).json()
        )
        tail = SamplePage.model_validate(
            (await client.get("/api/datasets/mvtec-loco/samples?limit=15&offset=30")).json()
        )
        assert (first.total, len(first.items), len(second.items), len(tail.items)) == (
            40,
            15,
            15,
            10,
        )
        ids = [s.sample_id for page in (first, second, tail) for s in page.items]
        assert len(set(ids)) == 40

        resp = await client.get(
            "/api/datasets/mvtec-loco/samples",
            params={
                "category": "splicing_connectors",
                "label": "defect",
                "anomaly_kind": "logical",
            },
        )
        page = SamplePage.model_validate(resp.json())
        assert page.total == 6
        assert all(s.anomaly_kind == "logical" and s.label == "defect" for s in page.items)

        page = SamplePage.model_validate(
            (await client.get("/api/datasets/mvtec-loco/samples?split=dev")).json()
        )
        assert page.total > 0 and all(s.split == "dev" for s in page.items)
        assert not any(s.in_seed_slice for s in page.items)

        assert (await client.get("/api/datasets/mvtec-loco/samples?limit=201")).status_code == 422
        assert (await client.get("/api/datasets/mvtec-loco/samples?limit=0")).status_code == 422
        assert (await client.get("/api/datasets/mvtec-loco/samples?split=bogus")).status_code == 422
        assert (await client.get("/api/datasets/nope/samples")).status_code == 404


@pytest.mark.asyncio
async def test_dataset_image_serving_rejects_traversal(
    repo: Repositories, test_database_url: str, tmp_path: Path
) -> None:
    app, settings = _app(repo, test_database_url, tmp_path)
    secret = settings.storage_dir / "slice_manifest.json"
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        base = "/api/datasets/mvtec-loco/samples"
        resp = await client.get(f"{base}/pushpins-test-good-000/image")
        assert resp.status_code == 200
        root = settings.storage_dir / "datasets" / "mvtec-loco-full"
        assert resp.content == (root / "pushpins/test/good/000.png").read_bytes()
        resp = await client.get(f"{base}/pushpins-test-good-000/image?variant=thumb")
        assert resp.status_code == 200

        for bad in (
            f"{base}/..%2F..%2Fslice_manifest.json/image",
            f"{base}/%2E%2E/image",
            f"{base}/..%5C..%5Cslice_manifest.json/image",
            f"{base}/pushpins-test-good-000..x/image",
            f"{base}/does-not-exist/image",
            f"{base}/pushpins-test-good-000/image?variant=../../x",
            "/api/datasets/..%2F..%2F/samples/pushpins-test-good-000/image",
        ):
            resp = await client.get(bad)
            assert resp.status_code in (400, 404, 422), (bad, resp.status_code)
            assert resp.content != secret.read_bytes()


@pytest.mark.asyncio
async def test_import_creates_pending_session_and_is_idempotent(
    repo: Repositories, test_database_url: str, tmp_path: Path
) -> None:
    app, settings = _app(repo, test_database_url, tmp_path)
    url = "/api/datasets/mvtec-loco/samples/splicing_connectors-test-logical_anomalies-002/import"
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        resp = await client.post(url)
        assert resp.status_code == 200, resp.text
        created = resp.json()
        assert created["asset_code"] == import_asset_code(
            "mvtec-loco", "splicing_connectors-test-logical_anomalies-002"
        )
        assert created["process_type"] == "assembly"
        assert created["status"] == SessionStatus.PENDING.value
        stored = storage_path(created["image_uri"], settings)
        root = settings.storage_dir / "datasets" / "mvtec-loco-full"
        assert (
            stored.read_bytes()
            == (root / "splicing_connectors/test/logical_anomalies/002.png").read_bytes()
        )

        again = await client.post(url)
        assert again.status_code == 200
        assert again.json()["session_id"] == created["session_id"]
        assert len(repo.list_sessions()) == 1

        other = await client.post("/api/datasets/mvtec-loco/samples/pushpins-test-good-001/import")
        assert other.status_code == 200
        assert other.json()["session_id"] != created["session_id"]
        assert len(repo.list_sessions()) == 2

        missing = await client.post("/api/datasets/mvtec-loco/samples/nope/import")
        assert missing.status_code == 404
        bad = await client.post("/api/datasets/mvtec-loco/samples/..%2Fx/import")
        assert bad.status_code in (400, 404)
        assert len(repo.list_sessions()) == 2
