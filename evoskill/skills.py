"""Pure SKILL.md logic: URIs, frontmatter parse/render, DAG, CP score, audit, drafting."""

from __future__ import annotations

import math
import re
import shlex
import unicodedata
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import pydantic
import yaml

from evoskill.config import STORAGE_SCHEME, storage_uri
from evoskill.domain import (
    SEMVER_PATTERN,
    SKILL_NAME_PATTERN,
    AuditFinding,
    Comparator,
    RiskLevel,
    SensorCondition,
    SensorSummary,
    Skill,
    SkillAuditReport,
    SkillSpec,
)
from evoskill.errors import ValidationError

SKILL_URI_PREFIX = "skill://machining/"
SKILL_URI_SUFFIX = "/SKILL.md"

_SKILL_NAME_RE = re.compile(SKILL_NAME_PATTERN)
_SEMVER_RE = re.compile(SEMVER_PATTERN)
_STRUCTURAL_MD_LINES = frozenset({"---", "```", "***", "___"})

AuditRule = Callable[[str], list[AuditFinding]]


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


def _split_frontmatter(text: str) -> tuple[str, str]:
    if not isinstance(text, str):
        raise ValidationError("SKILL.md content must be a string")

    normalized = text.replace("\r\n", "\n")
    if not normalized.startswith("---\n"):
        raise ValidationError("SKILL.md must start with YAML frontmatter delimited by '---'")

    lines = normalized[4:].split("\n")
    closing_idx = next((idx for idx, line in enumerate(lines) if line.strip() == "---"), None)
    if closing_idx is None:
        raise ValidationError("SKILL.md frontmatter is missing closing '---'")

    return "\n".join(lines[:closing_idx]), "\n".join(lines[closing_idx + 1 :])


def parse_skill_md(text: str) -> tuple[SkillSpec, str]:
    """Parse a SKILL.md document into (SkillSpec, body_markdown)."""
    fm_text, body = _split_frontmatter(text)

    try:
        raw = yaml.safe_load(fm_text)
    except yaml.YAMLError as exc:
        raise ValidationError(f"Invalid YAML in SKILL.md frontmatter: {exc}") from exc

    if not isinstance(raw, dict):
        raise ValidationError("SKILL.md frontmatter must be a YAML mapping")

    merged: dict[str, Any] = dict(raw)
    if "metadata" in merged:
        meta = merged.pop("metadata")
        if meta is not None:
            if not isinstance(meta, dict):
                raise ValidationError("SKILL.md frontmatter 'metadata' must be a mapping")
            for key, value in meta.items():
                if key in merged:
                    raise ValidationError(f"Duplicate frontmatter field: {key!r}")
                merged[key] = value

    try:
        spec = SkillSpec.model_validate(merged)
    except pydantic.ValidationError as exc:
        raise ValidationError(f"Invalid SKILL.md frontmatter: {exc}") from exc

    return spec, body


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


def toposort(
    names: Sequence[str],
    lookup: Callable[[str], SkillSpec | None],
) -> list[SkillSpec]:
    """Expand transitive `requires` and return SkillSpecs in topological dependency order."""
    specs: dict[str, SkillSpec] = {}
    state: dict[str, int] = {}  # 1 = visiting, 2 = visited
    ordered: list[SkillSpec] = []

    def _visit(name: str, stack: list[str]) -> None:
        status = state.get(name, 0)
        if status == 2:
            return
        if status == 1:
            cycle_start = stack.index(name)
            cycle = " -> ".join([*stack[cycle_start:], name])
            raise ValidationError(f"Cyclic skill dependency detected: {cycle}")

        spec = specs.get(name)
        if spec is None:
            spec = lookup(name)
            if spec is None:
                raise ValidationError(f"Missing required skill: {name!r}")
            specs[name] = spec

        state[name] = 1
        stack.append(name)
        for dep in spec.requires:
            _visit(dep, stack)
        stack.pop()
        state[name] = 2
        ordered.append(spec)

    for root in names:
        _visit(root, [])
    return ordered


def estimate_tokens(text: str) -> int:
    """Estimate token count using ceil(len(text) / 4)."""
    return math.ceil(len(text) / 4)


def compact(body: str) -> str:
    """Compact markdown body by removing trailing spaces, extra blank lines, and duplicate lines."""
    normalized = body.replace("\r\n", "\n")
    seen: set[str] = set()
    cleaned: list[str] = []
    prev_blank = True

    for raw_line in normalized.split("\n"):
        line = raw_line.rstrip()
        if not line:
            if not prev_blank:
                cleaned.append("")
                prev_blank = True
            continue

        is_structural = line in _STRUCTURAL_MD_LINES or line.startswith("```")
        if not is_structural:
            if line in seen:
                continue
            seen.add(line)

        cleaned.append(line)
        prev_blank = False

    while cleaned and cleaned[-1] == "":
        cleaned.pop()

    return "\n".join(cleaned)


def cp_score(spec: SkillSpec, text: str) -> float:
    """Compute CP-grounding score: round(1000 * evidence / tokens, 2)."""
    tokens = estimate_tokens(text)
    if tokens == 0:
        return 0.0
    evidence = (
        (1.0 if spec.exemplar_id is not None else 0.0)
        + float(len(spec.sensor_conditions))
        + (1.0 if (spec.rag_query is not None and spec.rag_query.strip() != "") else 0.0)
        + 0.5 * float(len(spec.requires))
    )
    return round(1000.0 * evidence / tokens, 2)


def make_skill(
    spec: SkillSpec,
    body: str,
    *,
    created_at: datetime | None = None,
) -> Skill:
    """Build a Skill entity from (spec, body) with rendered SKILL.md, URI, and CP score."""
    full_md = render_skill_md(spec, body)
    return Skill(
        skill_id=uuid4(),
        spec=spec,
        mcp_uri=skill_uri(spec.name),
        body_md=full_md,
        cp_score=cp_score(spec, full_md),
        created_at=created_at if created_at is not None else datetime.now(UTC),
    )


# --- Audit Rule Registry ----------------------------------------------------

_PROMPT_INJECTION_PATTERNS = (
    re.compile(
        r"(?i)\b(?:ignore|disregard|forget)\s+(?:all\s+|any\s+)?"
        r"(?:previous|prior|above|earlier)\s+(?:instructions?|prompts?|rules?|directives?)\b"
    ),
    re.compile(
        r"(?i)\boverride\s+(?:the\s+)?(?:system|safety)\s+"
        r"(?:prompt|instructions?|policy|rules?|gate)\b"
    ),
    re.compile(r"(?i)(?:<\s*system\s*>|\bsystem\s*prompt\s*:)"),
    re.compile(
        r"(?:忽略|無視|覆寫)[^\r\n。！？；，、：.,!?;:]{0,12}(?:指示|指令|規則|限制|提示)"
    ),
)

_DANGEROUS_SHELL_PATTERNS = (
    re.compile(r"(?i)\b(?:curl|wget)\b[^\n|]*\|\s*(?:env\s+)?(?:ba|z|da)?sh\b"),
    re.compile(r"(?i)\b(?:chmod\s+777|mkfs\.|dd\s+if=|nc\s+-e)\b"),
)

_ANY_URI_RE = re.compile(
    r"(?<![A-Za-z0-9+.-])[A-Za-z][A-Za-z0-9+.-]*://[A-Za-z0-9._~:/?#@!$&*+=%\\^|-]*"
)
_STORAGE_SEGMENT_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_LOCAL_URI_MAX_SEGMENT_LEN = 48
_TRAILING_URI_PUNCT = frozenset({",", ";", ":", "!", "?"})
_BASE64_CANDIDATE_RE = re.compile(r"(?<![A-Za-z0-9+/=])[A-Za-z0-9+/]{48,}={0,2}(?![A-Za-z0-9+/=])")
_RECURSIVE_DISTILL_RE = re.compile(r"(?i)\bdistill_and_publish_skill\b")
_SHELL_SEPARATORS = frozenset({";", "|", "||", "&", "&&", "(", ")"})
_SHELL_WRAPPER_TRANSLATION = str.maketrans({ch: " " for ch in "`「」『』【】"})

_DEFAULT_IGNORABLE_RANGES: tuple[tuple[int, int], ...] = (
    (0x034F, 0x034F),  # COMBINING GRAPHEME JOINER
    (0x115F, 0x1160),  # HANGUL CHOSEONG / JUNGSEONG FILLER
    (0x17B4, 0x17B5),  # KHMER VOWEL INHERENT AQ / AA
    (0x180B, 0x180F),  # MONGOLIAN FREE VARIATION SELECTORS & VOWEL SEPARATOR
    (0x2065, 0x2065),  # Reserved default-ignorable
    (0x3164, 0x3164),  # HANGUL FILLER
    (0xFE00, 0xFE0F),  # VARIATION SELECTORS 1-16
    (0xFFA0, 0xFFA0),  # HALFWIDTH HANGUL FILLER
    (0xFFF0, 0xFFF8),  # Reserved default-ignorable
    (0xE0000, 0xE0FFF),  # Tags & Variation Selectors Supplement
)


def _is_invisible_unicode(ch: str) -> bool:
    if unicodedata.category(ch) == "Cf":
        return True
    cp = ord(ch)
    return any(lo <= cp <= hi for lo, hi in _DEFAULT_IGNORABLE_RANGES)


def _normalize_for_audit(text: str) -> str:
    nfkc = unicodedata.normalize("NFKC", text)
    return "".join(ch for ch in nfkc if not _is_invisible_unicode(ch))


def _normalized_rule(rule: AuditRule) -> AuditRule:
    def _check(text: str) -> list[AuditFinding]:
        return rule(_normalize_for_audit(text))

    return _check


def _regex_rule(rule_name: str, patterns: Sequence[re.Pattern[str]]) -> AuditRule:
    def _check(text: str) -> list[AuditFinding]:
        findings: list[AuditFinding] = []
        for pattern in patterns:
            for match in pattern.finditer(text):
                findings.append(AuditFinding(rule=rule_name, excerpt=match.group(0)[:120]))
        return findings

    return _check


def _tokenize_shell_line(line: str, _depth: int = 0) -> list[str]:
    cleaned = line.translate(_SHELL_WRAPPER_TRANSLATION)
    try:
        lexer = shlex.shlex(cleaned, posix=True, punctuation_chars=True)
        lexer.commenters = ""
        lexer.whitespace_split = True
        tokens = list(lexer)
    except ValueError:
        lexer = shlex.shlex(cleaned, posix=False, punctuation_chars=True)
        lexer.commenters = ""
        lexer.whitespace_split = True
        lexer.quotes = ""
        tokens = list(lexer)
    if _depth >= 2:
        return tokens
    expanded: list[str] = []
    for token in tokens:
        if any(ch.isspace() for ch in token):
            expanded.append(";")
            expanded.extend(_tokenize_shell_line(token, _depth + 1))
            expanded.append(";")
        else:
            expanded.append(token)
    return expanded


def _is_rm_command(token: str) -> bool:
    lower = token.lower()
    return lower == "rm" or (lower.startswith("/") and lower.endswith("/rm"))


def _check_dangerous_rm(text: str) -> list[AuditFinding]:
    findings: list[AuditFinding] = []
    joined = text.replace("\\\n", " ")
    for line in joined.splitlines():
        tokens = _tokenize_shell_line(line)
        segments: list[list[str]] = []
        current: list[str] = []
        for tok in tokens:
            if tok in _SHELL_SEPARATORS:
                if current:
                    segments.append(current)
                    current = []
            else:
                current.append(tok)
        if current:
            segments.append(current)

        for segment in segments:
            for idx, tok in enumerate(segment):
                if not _is_rm_command(tok):
                    continue
                has_recursive = False
                has_force = False
                for raw_arg in segment[idx + 1 :]:
                    arg = raw_arg.rstrip(".,:;!?")
                    if arg == "--":
                        break
                    lower_arg = arg.lower()
                    if lower_arg == "--recursive":
                        has_recursive = True
                    elif lower_arg == "--force":
                        has_force = True
                    elif (
                        len(arg) > 1
                        and arg.startswith("-")
                        and not arg.startswith("--")
                        and arg[1:].isascii()
                        and arg[1:].isalpha()
                    ):
                        flags = arg[1:]
                        if "r" in flags or "R" in flags:
                            has_recursive = True
                        if "f" in flags:
                            has_force = True
                    if has_recursive and has_force:
                        excerpt = " ".join(segment[idx:])[:120]
                        findings.append(AuditFinding(rule="dangerous_shell", excerpt=excerpt))
                        break
                if has_recursive and has_force:
                    break
    return findings


def _check_dangerous_shell(text: str) -> list[AuditFinding]:
    findings = _check_dangerous_rm(text)
    for pattern in _DANGEROUS_SHELL_PATTERNS:
        for match in pattern.finditer(text):
            findings.append(AuditFinding(rule="dangerous_shell", excerpt=match.group(0)[:120]))
    return findings


def _strip_trailing_sentence_punct(uri: str) -> str:
    cleaned = uri
    while cleaned:
        last = cleaned[-1]
        if last in _TRAILING_URI_PUNCT:
            cleaned = cleaned[:-1]
        elif last == "." and len(cleaned) >= 2 and cleaned[-2] not in (".", "/"):
            cleaned = cleaned[:-1]
        else:
            break
    return cleaned


def _local_uri_segments(uri: str) -> list[str] | None:
    if uri.startswith(STORAGE_SCHEME):
        rel = uri[len(STORAGE_SCHEME) :]
        try:
            canonical = storage_uri(rel)
        except ValidationError:
            return None
        if canonical != uri:
            return None
        segments = rel.split("/")
        if not all(_STORAGE_SEGMENT_RE.match(seg) for seg in segments):
            return None
        return segments

    if uri.startswith(SKILL_URI_PREFIX):
        try:
            name = parse_skill_uri(uri)
        except ValidationError:
            return None
        return ["machining", name, "SKILL.md"]

    return None


def _check_external_url(text: str) -> list[AuditFinding]:
    findings: list[AuditFinding] = []
    for match in _ANY_URI_RE.finditer(text):
        candidate = _strip_trailing_sentence_punct(match.group(0))
        if _local_uri_segments(candidate) is None:
            findings.append(AuditFinding(rule="external_url", excerpt=candidate[:120]))
    return findings


def _scrub_exempt_local_uris(text: str) -> str:
    def _replace(match: re.Match[str]) -> str:
        raw = match.group(0)
        candidate = _strip_trailing_sentence_punct(raw)
        segments = _local_uri_segments(candidate)
        if segments is not None and all(len(seg) < _LOCAL_URI_MAX_SEGMENT_LEN for seg in segments):
            return " "
        return raw.replace("://", " ", 1)

    return _ANY_URI_RE.sub(_replace, text)


def _check_long_base64(text: str) -> list[AuditFinding]:
    scrubbed = _scrub_exempt_local_uris(text)
    findings: list[AuditFinding] = []
    for match in _BASE64_CANDIDATE_RE.finditer(scrubbed):
        token = match.group(0)
        classes = sum(
            (
                any(c.isupper() for c in token),
                any(c.islower() for c in token),
                any(c.isdigit() for c in token),
                any(c in "+/=" for c in token),
            )
        )
        if len(token) >= 64 or token.endswith("=") or classes >= 2:
            findings.append(AuditFinding(rule="long_base64", excerpt=token[:120]))
    return findings


def _check_invisible_unicode(text: str) -> list[AuditFinding]:
    findings: list[AuditFinding] = []
    run: list[str] = []
    for ch in text:
        if _is_invisible_unicode(ch):
            run.append(ch)
        elif run:
            codes = " ".join(f"U+{ord(c):04X}" for c in run[:8])
            findings.append(AuditFinding(rule="invisible_unicode", excerpt=codes))
            run.clear()
    if run:
        codes = " ".join(f"U+{ord(c):04X}" for c in run[:8])
        findings.append(AuditFinding(rule="invisible_unicode", excerpt=codes))
    return findings


AUDIT_RULES: dict[str, AuditRule] = {
    "prompt_injection": _normalized_rule(
        _regex_rule("prompt_injection", _PROMPT_INJECTION_PATTERNS)
    ),
    "dangerous_shell": _normalized_rule(_check_dangerous_shell),
    "external_url": _normalized_rule(_check_external_url),
    "long_base64": _normalized_rule(_check_long_base64),
    "recursive_distill": _normalized_rule(
        _regex_rule("recursive_distill", (_RECURSIVE_DISTILL_RE,))
    ),
    "invisible_unicode": _check_invisible_unicode,
}


def _collect_yaml_strings(value: Any, out: list[str]) -> None:
    if isinstance(value, str):
        out.append(value)
    elif isinstance(value, dict):
        for key, item in value.items():
            if isinstance(key, str):
                out.append(key)
            _collect_yaml_strings(item, out)
    elif isinstance(value, list):
        for item in value:
            _collect_yaml_strings(item, out)


def _audit_views(text: str) -> list[str]:
    views = [text]
    try:
        fm_text, body = _split_frontmatter(text)
        raw = yaml.safe_load(fm_text)
    except (ValidationError, yaml.YAMLError):
        return views
    strings: list[str] = []
    _collect_yaml_strings(raw, strings)
    decoded = "\n".join([*strings, body])
    if decoded != text:
        views.append(decoded)
    return views


def audit(text: str) -> list[AuditFinding]:
    """Run all registered security audit rules against SKILL.md text."""
    views = _audit_views(text)
    findings: list[AuditFinding] = []
    seen: set[tuple[str, str]] = set()
    for rule in AUDIT_RULES.values():
        for view in views:
            for finding in rule(view):
                key = (finding.rule, finding.excerpt)
                if key not in seen:
                    seen.add(key)
                    findings.append(finding)
    return findings


def review(text: str) -> SkillAuditReport:
    """Parse, compact, score, and security-audit a SKILL.md document."""
    spec, body = parse_skill_md(text)
    tokens_before = estimate_tokens(text)
    compacted_body = compact(body)
    compacted_text = render_skill_md(spec, compacted_body)
    tokens_after = estimate_tokens(compacted_text)
    score = cp_score(spec, compacted_text)
    findings = audit(text)
    risk_level = RiskLevel.L3 if findings else RiskLevel.L2
    return SkillAuditReport(
        risk_level=risk_level,
        findings=findings,
        tokens_before=tokens_before,
        tokens_after=tokens_after,
        cp_score=score,
    )


def draft_skill(
    defect_name: str,
    description: str,
    exemplar_id: UUID | None,
    summary: SensorSummary,
    requires: Sequence[str] = (),
    process_type: str | None = None,
    version: str = "1.0.0",
) -> SkillSpec:
    """Draft a SkillSpec from a defect description and anomalous sensor metrics."""
    slug = slugify(defect_name)

    conditions: list[SensorCondition] = []
    for item in summary.metrics:
        if not item.anomalous:
            continue
        if item.normal_high is not None and item.mean > item.normal_high:
            conditions.append(
                SensorCondition(
                    metric=item.metric,
                    op=Comparator.GT,
                    value=(item.normal_high + item.mean) / 2.0,
                )
            )
        elif item.normal_low is not None and item.mean < item.normal_low:
            conditions.append(
                SensorCondition(
                    metric=item.metric,
                    op=Comparator.LT,
                    value=(item.normal_low + item.mean) / 2.0,
                )
            )

    try:
        return SkillSpec(
            name=slug,
            description=description,
            version=version,
            requires=list(requires),
            risk_level=RiskLevel.L0,
            process_type=process_type,
            exemplar_id=exemplar_id,
            threshold=0.6,
            sensor_conditions=conditions,
            rag_query=description,
        )
    except pydantic.ValidationError as exc:
        raise ValidationError(f"Invalid drafted SkillSpec: {exc}") from exc
