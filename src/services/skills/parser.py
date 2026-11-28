"""SKILL.md URI helpers, slug/version utilities, and frontmatter parse/render."""

from __future__ import annotations

import re
from typing import Any

import yaml

from src.core.errors import ValidationError
from src.schemas.common import SEMVER_PATTERN, SKILL_NAME_PATTERN
from src.schemas.skill import SkillSpec, parse_skill_md, split_frontmatter

SKILL_URI_PREFIX = "skill://machining/"
SKILL_URI_SUFFIX = "/SKILL.md"

_SKILL_NAME_RE = re.compile(SKILL_NAME_PATTERN)
_SEMVER_RE = re.compile(SEMVER_PATTERN)


def skill_uri(name: str) -> str:
    """Build a canonical skill://machining/{name}/SKILL.md URI."""
    if not isinstance(name, str) or not _SKILL_NAME_RE.match(name):
        raise ValidationError(f"Invalid skill name for URI: {name!r}")
    return f"{SKILL_URI_PREFIX}{name}{SKILL_URI_SUFFIX}"


def parse_skill_uri(uri: str) -> str:
    """Extract and validate the skill name from a skill://machining/{name}/SKILL.md URI."""
    if (
        not isinstance(uri, str)
        or not uri.startswith(SKILL_URI_PREFIX)
        or not uri.endswith(SKILL_URI_SUFFIX)
    ):
        raise ValidationError(f"Invalid skill URI: {uri!r}")
    name = uri[len(SKILL_URI_PREFIX) : -len(SKILL_URI_SUFFIX)]
    if not _SKILL_NAME_RE.match(name):
        raise ValidationError(f"Invalid skill name in URI: {uri!r}")
    return name


def slugify(defect_name: str) -> str:
    """Convert a defect name into a canonical kebab-case skill name."""
    if not isinstance(defect_name, str):
        raise ValidationError(
            f"Cannot derive valid skill name from defect_name: {defect_name!r}"
        )
    slug = re.sub(r"[^a-z0-9]+", "-", defect_name.strip().lower()).strip("-")
    if not slug or not _SKILL_NAME_RE.match(slug):
        raise ValidationError(
            f"Cannot derive valid skill name from defect_name: {defect_name!r}"
        )
    return slug


def version_key(version: str) -> tuple[int, int, int]:
    """Parse a strict major.minor.patch semver string into a comparable 3-tuple."""
    if not isinstance(version, str) or not _SEMVER_RE.match(version):
        raise ValidationError(f"Invalid semver version: {version!r}")
    major, minor, patch = (int(part) for part in version.split("."))
    return (major, minor, patch)


def next_version(current: str | None) -> str:
    """Return '1.0.0' if current is None, otherwise increment the patch version by 1."""
    if current is None:
        return "1.0.0"
    major, minor, patch = version_key(current)
    candidate = f"{major}.{minor}.{patch + 1}"
    version_key(candidate)
    return candidate


def render_skill_md(spec: SkillSpec, body: str) -> str:
    """Render a (SkillSpec, body) pair into SEP-2640 SKILL.md text."""
    metadata: dict[str, Any] = {
        "version": spec.version,
        "requires": list(spec.requires),
        "risk_level": spec.risk_level.value,
    }
    if spec.process_type is not None:
        metadata["process_type"] = spec.process_type
    if spec.exemplar_id is not None:
        metadata["exemplar_id"] = str(spec.exemplar_id)
    if spec.threshold is not None:
        metadata["threshold"] = spec.threshold
    if spec.sensor_conditions:
        metadata["sensor_conditions"] = [
            cond.model_dump(mode="json") for cond in spec.sensor_conditions
        ]
    if spec.rag_query is not None:
        metadata["rag_query"] = spec.rag_query

    frontmatter: dict[str, Any] = {
        "name": spec.name,
        "description": spec.description,
        "metadata": metadata,
    }
    fm_yaml = yaml.safe_dump(frontmatter, sort_keys=False, allow_unicode=True).rstrip("\n")
    normalized_body = body.replace("\r\n", "\n")
    return f"---\n{fm_yaml}\n---\n{normalized_body}"


__all__ = [
    "SKILL_URI_PREFIX",
    "SKILL_URI_SUFFIX",
    "next_version",
    "parse_skill_md",
    "parse_skill_uri",
    "render_skill_md",
    "skill_uri",
    "slugify",
    "split_frontmatter",
    "version_key",
]
