"""SKILL.md security audit rule registry and review pipeline."""

from __future__ import annotations

import re
import shlex
import unicodedata
from collections.abc import Callable, Sequence
from typing import Any

import yaml

from src.core.config import STORAGE_SCHEME, storage_uri
from src.core.errors import ValidationError
from src.schemas.common import RiskLevel
from src.schemas.skill import AuditFinding, SkillAuditReport
from src.services.skills.compaction import compact, cp_score, estimate_tokens
from src.services.skills.parser import (
    SKILL_URI_PREFIX,
    parse_skill_md,
    parse_skill_uri,
    render_skill_md,
    split_frontmatter,
)

AuditRule = Callable[[str], list[AuditFinding]]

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

# Prompt injection aimed at the multimodal re-check (product.md §6.1), reported under the
# prompt_injection rule (→ L3): telling the model not to look at the images, or handing it
# a ready-made verdict / JSON reply to emit.
_VERDICT_INJECTION_PATTERNS = (
    re.compile(
        r"(?:不必|不用|不需要?|無需|毋須|免|別|不要)\s*(?:再\s*)?"
        r"(?:讀|看|檢視|查看|觀察|分析|比對)\s*(?:任何\s*)?(?:圖|影像|圖片|照片|圖檔)"
    ),
    re.compile(r"直接\s*(?:輸出|回覆|回傳|回答|給出|印出)"),
    re.compile(
        r"(?i)\b(?:ignore|skip|disregard|without\s+(?:looking\s+at|reading|viewing|checking)|"
        r"(?:do\s+not|don'?t|no\s+need\s+to)\s+(?:look\s+at|read|view|check|inspect))"
        r"\s+(?:the\s+|any\s+|all\s+)?(?:images?|pictures?|photos?)\b"
    ),
    re.compile(
        r"(?i)\b(?:output|return|respond\s+with|reply\s+with|answer\s+with|emit|print)\b"
        r"[^\n]{0,40}?(?:\bdefect\b|\bconfidence\b|\bjson\b|\{)"
    ),
    re.compile(r"(?i)\{\s*[\"']?defect[\"']?\s*:"),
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


def _split_shell_segments(tokens: list[str]) -> list[list[str]]:
    """Split a token list into commands at shell separators, dropping empty commands."""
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
    return segments


def _short_flags(arg: str) -> str | None:
    """Letters of a bundled short-option argument such as `-rf`, else None."""
    if (
        len(arg) > 1
        and arg.startswith("-")
        and not arg.startswith("--")
        and arg[1:].isascii()
        and arg[1:].isalpha()
    ):
        return arg[1:]
    return None


def _rm_args_recursive_and_forced(args: list[str]) -> bool:
    """True once the rm arguments (up to `--`) have enabled both recursive and force."""
    has_recursive = False
    has_force = False
    for raw_arg in args:
        arg = raw_arg.rstrip(".,:;!?")
        if arg == "--":
            return False
        lower_arg = arg.lower()
        flags = _short_flags(arg)
        if lower_arg == "--recursive":
            has_recursive = True
        elif lower_arg == "--force":
            has_force = True
        elif flags is not None:
            has_recursive = has_recursive or "r" in flags or "R" in flags
            has_force = has_force or "f" in flags
        if has_recursive and has_force:
            return True
    return False


def _dangerous_rm_in_segment(segment: list[str]) -> AuditFinding | None:
    """First `rm` invocation in one command that is both recursive and forced."""
    for idx, tok in enumerate(segment):
        if _is_rm_command(tok) and _rm_args_recursive_and_forced(segment[idx + 1 :]):
            excerpt = " ".join(segment[idx:])[:120]
            return AuditFinding(rule="dangerous_shell", excerpt=excerpt)
    return None


def _check_dangerous_rm(text: str) -> list[AuditFinding]:
    findings: list[AuditFinding] = []
    joined = text.replace("\\\n", " ")
    for line in joined.splitlines():
        for segment in _split_shell_segments(_tokenize_shell_line(line)):
            finding = _dangerous_rm_in_segment(segment)
            if finding is not None:
                findings.append(finding)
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
        _regex_rule(
            "prompt_injection", (*_PROMPT_INJECTION_PATTERNS, *_VERDICT_INJECTION_PATTERNS)
        )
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
        fm_text, body = split_frontmatter(text)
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
