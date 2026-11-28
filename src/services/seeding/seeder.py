"""Document ingestion, base skill construction, manifest loading, and DB seeding."""

from __future__ import annotations

import json
import logging
import re
import shutil
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
from pypdf import PdfReader

from src.core.config import Settings, storage_uri, write_atomic
from src.core.errors import NotFoundError, ValidationError
from src.db.models import InspectionSession, RagChunk, SensorReading, Skill
from src.db.repos import Repositories
from src.schemas.common import RiskLevel, SessionStatus, SliceRole
from src.schemas.inspection import SliceRecord
from src.schemas.skill import SkillSpec
from src.services.embedding.base import Embedder
from src.services.seeding._io import (
    DEFAULT_HTTP_TIMEOUT,
    _copy_file_atomic,
    _download_file,
    _http_client,
)
from src.services.seeding.sources import SOURCES, DatasetSource
from src.services.skills.factory import make_skill

logger = logging.getLogger(__name__)

DEFAULT_CHUNK_SIZE = 800
MANIFEST_FILENAME = "slice_manifest.json"

DEFAULT_DOC_URLS: dict[str, str] = {
    "NIST.AMS.300-1.pdf": "https://nvlpubs.nist.gov/nistpubs/ams/NIST.AMS.300-1.pdf",
    "NIST.AMS.200-2.pdf": "https://nvlpubs.nist.gov/nistpubs/ams/NIST.AMS.200-2.pdf",
}

_GENERATED_STORAGE_SUBDIRS = ("images", "exemplars", "overlays", "skills")
_MULTI_SPACE_RE = re.compile(r"[ \t]+")
_MULTI_NEWLINE_RE = re.compile(r"\n{3,}")


def _normalize_text(text: str) -> str:
    cleaned = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = [_MULTI_SPACE_RE.sub(" ", line).strip() for line in cleaned.split("\n")]
    joined = "\n".join(lines).strip()
    return _MULTI_NEWLINE_RE.sub("\n\n", joined)


def split_text_chunks(text: str, chunk_size: int = DEFAULT_CHUNK_SIZE) -> list[str]:
    """Split normalized text into chunks of roughly chunk_size characters."""
    if chunk_size <= 0:
        raise ValidationError("chunk_size must be positive")
    normalized = _normalize_text(text)
    if not normalized:
        return []

    chunks: list[str] = []
    start = 0
    total = len(normalized)
    min_cut_offset = max(1, int(chunk_size * 0.6))

    while start < total:
        end = min(total, start + chunk_size)
        if end < total:
            window = normalized[start:end]
            cut: int | None = None
            for sep in ("\n\n", "\n", ". ", " "):
                pos = window.rfind(sep)
                if pos >= min_cut_offset:
                    cut = start + pos + len(sep)
                    break
            if cut is not None and cut > start:
                end = cut

        piece = normalized[start:end].strip()
        if piece:
            chunks.append(piece)
        start = end

    return chunks


def fetch_default_docs(
    docs_dir: Path,
    *,
    transport: httpx.BaseTransport | None = None,
    timeout: float = DEFAULT_HTTP_TIMEOUT,
) -> list[Path]:
    """Download public-domain NIST AMS PDFs into docs_dir, skipping existing files."""
    docs_dir.mkdir(parents=True, exist_ok=True)
    downloaded: list[Path] = []
    with _http_client(transport, timeout) as client:
        for filename, url in DEFAULT_DOC_URLS.items():
            dest = docs_dir / filename
            _download_file(url, dest, client)
            downloaded.append(dest)
    return downloaded


def chunk_document(path: Path, chunk_size: int = DEFAULT_CHUNK_SIZE) -> list[RagChunk]:
    """Chunk a single .pdf or .txt document page-by-page into RagChunk records."""
    doc_path = Path(path)
    if not doc_path.is_file():
        raise NotFoundError(f"Document not found: {doc_path}")

    suffix = doc_path.suffix.lower()
    doc_title = doc_path.stem
    pages: list[tuple[int, str]] = []

    if suffix == ".pdf":
        try:
            reader = PdfReader(str(doc_path))
            for page_no, page in enumerate(reader.pages, start=1):
                pages.append((page_no, page.extract_text() or ""))
        except Exception as exc:
            raise ValidationError(f"Failed to read PDF {doc_path}: {exc}") from exc
    elif suffix == ".txt":
        try:
            raw_text = doc_path.read_text(encoding="utf-8")
        except OSError as exc:
            raise ValidationError(f"Failed to read text document {doc_path}: {exc}") from exc
        for page_no, page_text in enumerate(raw_text.split("\f"), start=1):
            pages.append((page_no, page_text))
    else:
        raise ValidationError(f"Unsupported document extension: {doc_path.name!r}")

    chunks: list[RagChunk] = []
    seen_keys: set[tuple[str, int, str]] = set()
    for page_no, page_text in pages:
        for piece in split_text_chunks(page_text, chunk_size=chunk_size):
            key = (doc_title, page_no, piece)
            if key in seen_keys:
                continue
            seen_keys.add(key)
            chunks.append(
                RagChunk(
                    chunk_id=uuid4(),
                    doc_title=doc_title,
                    page_no=page_no,
                    content_text=piece,
                )
            )
    return chunks


def load_doc_chunks(
    docs_dir: Path,
    *,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    transport: httpx.BaseTransport | None = None,
    timeout: float = DEFAULT_HTTP_TIMEOUT,
) -> list[RagChunk]:
    """Load and chunk all .pdf/.txt docs from docs_dir, fetching NIST PDFs if empty."""
    docs_dir.mkdir(parents=True, exist_ok=True)
    doc_files = sorted(
        p for p in docs_dir.iterdir() if p.is_file() and p.suffix.lower() in {".pdf", ".txt"}
    )
    if not doc_files:
        fetch_default_docs(docs_dir, transport=transport, timeout=timeout)
        doc_files = sorted(
            p for p in docs_dir.iterdir() if p.is_file() and p.suffix.lower() in {".pdf", ".txt"}
        )

    all_chunks: list[RagChunk] = []
    seen_keys: set[tuple[str, int, str]] = set()
    for doc_file in doc_files:
        for chunk in chunk_document(doc_file, chunk_size=chunk_size):
            key = (chunk.doc_title, chunk.page_no, chunk.content_text)
            if key in seen_keys:
                continue
            seen_keys.add(key)
            all_chunks.append(chunk)
    return all_chunks


def build_base_skill(created_at: datetime | None = None) -> Skill:
    """Build the baseline L0 general-inspection Skill."""
    spec = SkillSpec(
        name="general-inspection",
        description=(
            "General manufacturing inspection baseline for additive manufacturing "
            "and assembly quality verification using telemetry ranges and NIST guidance."
        ),
        version="1.0.0",
        requires=[],
        risk_level=RiskLevel.L0,
        process_type=None,
        exemplar_id=None,
        threshold=None,
        sensor_conditions=[],
        rag_query=(
            "additive manufacturing extrusion flow rate quality monitoring "
            "and assembly inspection guidelines"
        ),
    )
    body = (
        "# General Inspection\n\n"
        "Baseline manufacturing inspection workflow applied across process types.\n\n"
        "## Procedure\n"
        "1. Query session sensor telemetry and compare readings against reference bounds "
        "from verified good sessions.\n"
        "2. Retrieve relevant NIST manufacturing quality guidelines for the inspection context.\n"
        "3. Combine findings with defect-specific visual skills when available.\n"
    )
    return make_skill(spec, body, created_at=created_at)


def manifest_path(settings: Settings) -> Path:
    """Return the path to storage/slice_manifest.json."""
    return settings.storage_dir / MANIFEST_FILENAME


def load_manifest(settings: Settings) -> dict[str, Any]:
    """Load and validate storage/slice_manifest.json."""
    path = manifest_path(settings)
    if not path.is_file():
        raise NotFoundError(f"Slice manifest not found: {path}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValidationError(f"Failed to parse slice manifest {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise ValidationError(f"Slice manifest must be a JSON object: {path}")
    return data


def _clear_generated_storage(storage_dir: Path) -> None:
    """Remove generated files under storage_dir while preserving datasets/ and docs/ caches."""
    storage_dir.mkdir(parents=True, exist_ok=True)
    for subdir in _GENERATED_STORAGE_SUBDIRS:
        target = storage_dir / subdir
        if target.exists():
            shutil.rmtree(target)
        target.mkdir(parents=True, exist_ok=True)
    m_path = storage_dir / MANIFEST_FILENAME
    m_path.unlink(missing_ok=True)


def _resolve_sources(
    sources: Sequence[DatasetSource | str] | None,
) -> list[DatasetSource]:
    if sources is None:
        return list(SOURCES.values())
    resolved: list[DatasetSource] = []
    for item in sources:
        if isinstance(item, str):
            source = SOURCES.get(item)
            if source is None:
                raise ValidationError(f"Unknown dataset source: {item!r}")
            resolved.append(source)
        else:
            resolved.append(item)
    return resolved


def seed(
    settings: Settings,
    repo: Repositories,
    embedder: Embedder,
    sources: Sequence[DatasetSource | str] | None = None,
    docs_dir: Path | None = None,
) -> dict[str, int]:
    """Fetch, clean, sample, and load public datasets, docs, and base skill into PostgreSQL.

    Idempotent: resets all 7 database tables and generated storage artifacts while keeping
    downloaded caches under storage/datasets/ and storage/docs/.
    """
    active_sources = _resolve_sources(sources)
    datasets_root = settings.storage_dir / "datasets"
    datasets_root.mkdir(parents=True, exist_ok=True)

    staged_records: list[tuple[str, SliceRecord]] = []
    seen_assets: set[str] = set()
    for source in active_sources:
        cache_dir = datasets_root / source.name
        source.fetch(cache_dir)
        for rec in source.records(cache_dir):
            if rec.asset_code in seen_assets:
                raise ValidationError(f"Duplicate asset_code across sources: {rec.asset_code!r}")
            seen_assets.add(rec.asset_code)
            staged_records.append((source.name, rec))

    target_docs_dir = docs_dir if docs_dir is not None else settings.storage_dir / "docs"
    chunks = load_doc_chunks(target_docs_dir)

    embedded_chunks = [
        (chunk, embedder.embed_text(chunk.content_text, role="document")) for chunk in chunks
    ]
    now = datetime.now(UTC)
    base_skill = build_base_skill(created_at=now)
    base_skill_emb = embedder.embed_text(base_skill.spec.description, role="document")

    repo.reset()
    _clear_generated_storage(settings.storage_dir)

    images_dir = settings.storage_dir / "images"
    manifest: dict[str, dict[str, Any]] = {}
    reading_count = 0

    for idx, (source_name, rec) in enumerate(staged_records):
        suffix = rec.image_path.suffix.lower() or ".png"
        image_filename = f"{rec.asset_code}{suffix}"
        _copy_file_atomic(rec.image_path, images_dir / image_filename)

        status = SessionStatus.GOOD if rec.role == SliceRole.REFERENCE else SessionStatus.PENDING
        created_at = now + timedelta(seconds=idx)
        session = InspectionSession(
            session_id=uuid4(),
            asset_code=rec.asset_code,
            process_type=rec.process_type,
            image_uri=storage_uri(f"images/{image_filename}"),
            status=status,
            created_at=created_at,
        )
        repo.create_session(session)

        if rec.flow_rate_pct is not None:
            repo.add_readings(
                [
                    SensorReading(
                        reading_id=uuid4(),
                        session_id=session.session_id,
                        ts=created_at,
                        bed_temp_c=None,
                        flow_rate_pct=rec.flow_rate_pct,
                        z_offset_mm=None,
                        spindle_amp=None,
                    )
                ]
            )
            reading_count += 1

        manifest[rec.asset_code] = {
            "truth": rec.truth.value,
            "role": rec.role.value,
            "defect_name": rec.defect_name,
            "source": source_name,
            "teaching_bbox": (
                rec.teaching_bbox.model_dump(mode="json")
                if rec.teaching_bbox is not None
                else None
            ),
        }

    if embedded_chunks:
        repo.add_chunks(embedded_chunks)

    repo.publish_skill(base_skill, base_skill_emb)
    skill_md_path = settings.storage_dir / "skills" / base_skill.spec.name / "SKILL.md"
    write_atomic(skill_md_path, base_skill.body_md.encode("utf-8"))

    write_atomic(
        manifest_path(settings),
        (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode("utf-8"),
    )

    counts = {
        "inspection_sessions": len(staged_records),
        "sensor_telemetry": reading_count,
        "fewshot_exemplars": 0,
        "anomaly_detections": 0,
        "rag_chunks": len(embedded_chunks),
        "skill_registry": 1,
        "action_audit_logs": 0,
    }
    logger.info("Seed completed: %s", counts)
    return counts
