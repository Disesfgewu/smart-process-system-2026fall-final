"""SOP markdown ingestion: one RAG chunk series per ``## `` section, titles prefixed ``SOP-``.

Each SOP file starts with a ``# SOP-...`` title line; that title becomes the chunks'
``doc_title`` (the prefix lets ``search_sop`` filter to SOPs), the 1-based section number
becomes ``page_no``, and every chunk text starts with its ``## `` section heading so a hit
says which section it came from.
"""

from __future__ import annotations

from pathlib import Path
from uuid import uuid4

from src.core.errors import ValidationError
from src.db.models import RagChunk
from src.services.seeding.chunking import split_text_chunks

SOP_TITLE_PREFIX = "SOP-"
SOP_CHUNK_SIZE = 600
_TITLE_MARK = "# "
_SECTION_MARK = "## "


def _split_sections(text: str, source: Path) -> tuple[str, list[tuple[str, str]]]:
    """(title, [(heading, body)]) of one SOP; text before the first ``## `` is section 0."""
    lines = text.replace("\r\n", "\n").split("\n")
    title_idx = next((i for i, line in enumerate(lines) if line.startswith(_TITLE_MARK)), None)
    if title_idx is None:
        raise ValidationError(f"SOP {source.name} has no '# ' title line")
    title = lines[title_idx][len(_TITLE_MARK) :].strip()
    if not title.startswith(SOP_TITLE_PREFIX):
        raise ValidationError(f"SOP {source.name} title must start with {SOP_TITLE_PREFIX!r}")

    sections: list[tuple[str, list[str]]] = [("", [])]
    for idx, line in enumerate(lines):
        if idx == title_idx:
            continue
        if line.startswith(_SECTION_MARK):
            sections.append((line[len(_SECTION_MARK) :].strip(), []))
        else:
            sections[-1][1].append(line)
    return title, [(heading, "\n".join(body).strip()) for heading, body in sections]


def chunk_sop(path: Path, chunk_size: int = SOP_CHUNK_SIZE) -> list[RagChunk]:
    """Chunk one SOP markdown file section by section."""
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise ValidationError(f"Failed to read SOP {path}: {exc}") from exc
    title, sections = _split_sections(text, path)
    chunks: list[RagChunk] = []
    for section_no, (heading, body) in enumerate(sections):
        if not body:
            continue
        label = f"{_SECTION_MARK}{heading}\n" if heading else ""
        for piece in split_text_chunks(body, chunk_size=chunk_size):
            chunks.append(
                RagChunk(
                    chunk_id=uuid4(),
                    doc_title=title,
                    page_no=section_no,
                    content_text=f"{label}{piece}",
                )
            )
    return chunks


def load_sop_chunks(sop_dir: Path, chunk_size: int = SOP_CHUNK_SIZE) -> list[RagChunk]:
    """Chunk every ``*.md`` SOP in sop_dir (sorted); a missing directory yields no chunks."""
    if not sop_dir.is_dir():
        return []
    chunks: list[RagChunk] = []
    for path in sorted(sop_dir.glob("*.md")):
        chunks.extend(chunk_sop(path, chunk_size=chunk_size))
    return chunks


def section_of(content_text: str) -> str | None:
    """The ``## `` heading a SOP chunk starts with, if any."""
    first_line = content_text.split("\n", 1)[0]
    if not first_line.startswith(_SECTION_MARK):
        return None
    return first_line[len(_SECTION_MARK) :].strip()
