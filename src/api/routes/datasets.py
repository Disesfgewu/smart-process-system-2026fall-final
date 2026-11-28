"""Dataset catalog routes: summaries, filtered sample pages, safe image serving, and import."""

from __future__ import annotations

import asyncio
import io
import re
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse

from src.api.deps import RepoDep, SettingsDep
from src.api.routes.sessions import create_session
from src.db.models.session import InspectionSession
from src.schemas.dataset import (
    SAMPLE_ID_PATTERN,
    AnomalyKind,
    DatasetSummary,
    SampleLabel,
    SamplePage,
    SampleSplit,
)
from src.services.datasets import DatasetCatalog, ImageVariant

MAX_PAGE_LIMIT = 200
DEFAULT_PAGE_LIMIT = 48
IMPORT_ASSET_PREFIX = "dataset"

_SAMPLE_ID_RE = re.compile(SAMPLE_ID_PATTERN)

router = APIRouter()


def get_dataset_catalog(request: Request) -> DatasetCatalog:
    return request.app.state.dataset_catalog


CatalogDep = Annotated[DatasetCatalog, Depends(get_dataset_catalog)]


def _checked_sample_id(sample_id: str) -> str:
    if not _SAMPLE_ID_RE.fullmatch(sample_id) or ".." in sample_id:
        raise HTTPException(status_code=400, detail=f"Invalid sample id: {sample_id!r}")
    return sample_id


def import_asset_code(dataset: str, sample_id: str) -> str:
    """Stable asset_code marking a session imported from a catalog sample."""
    return f"{IMPORT_ASSET_PREFIX}:{dataset}:{sample_id}"


@router.get("/api/datasets", response_model=list[DatasetSummary])
def list_datasets(catalog: CatalogDep) -> list[DatasetSummary]:
    return catalog.summaries()


@router.get("/api/datasets/{name}/samples", response_model=SamplePage)
def list_dataset_samples(
    name: str,
    catalog: CatalogDep,
    category: str | None = None,
    split: SampleSplit | None = None,
    label: SampleLabel | None = None,
    anomaly_kind: AnomalyKind | None = None,
    limit: int = Query(default=DEFAULT_PAGE_LIMIT, ge=1, le=MAX_PAGE_LIMIT),
    offset: int = Query(default=0, ge=0),
) -> SamplePage:
    matched = catalog.filter(
        name,
        category=category,
        split=split,
        label=label,
        anomaly_kind=anomaly_kind,
    )
    return SamplePage(
        items=matched[offset : offset + limit],
        total=len(matched),
        limit=limit,
        offset=offset,
    )


@router.get("/api/datasets/{name}/samples/{sample_id}/image", include_in_schema=False)
def get_dataset_sample_image(
    name: str,
    sample_id: str,
    catalog: CatalogDep,
    variant: ImageVariant = ImageVariant.ORIGINAL,
) -> FileResponse:
    # The path is looked up from the catalog record; the adapter re-checks it stays in the root.
    path = catalog.image_path(name, _checked_sample_id(sample_id), variant)
    return FileResponse(path)


@router.post("/api/datasets/{name}/samples/{sample_id}/import", response_model=InspectionSession)
async def import_dataset_sample(
    name: str,
    sample_id: str,
    catalog: CatalogDep,
    settings: SettingsDep,
    repo: RepoDep,
    request: Request,
) -> InspectionSession:
    """Create a pending inspection session for a sample; re-importing returns the same session."""
    record = await asyncio.to_thread(catalog.get, name, _checked_sample_id(sample_id))
    asset_code = import_asset_code(name, record.sample_id)
    async with request.app.state.dataset_import_lock:
        sessions = await asyncio.to_thread(repo.list_sessions)
        for existing in sessions:
            if existing.asset_code == asset_code:
                return existing
        path = catalog.image_path(name, record.sample_id, ImageVariant.ORIGINAL)
        raw = await asyncio.to_thread(path.read_bytes)
        upload = UploadFile(file=io.BytesIO(raw), filename=path.name)
        try:
            return await create_session(
                settings,
                repo,
                image=upload,
                asset_code=asset_code,
                process_type=catalog.process_type(record),
                telemetry_csv=None,
            )
        finally:
            await upload.close()


__all__ = ["MAX_PAGE_LIMIT", "get_dataset_catalog", "import_asset_code", "router"]
