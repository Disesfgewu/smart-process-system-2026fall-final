"""In-process MCP L3 redteam corpus loader, isolated DB setup, and evaluation runner."""

from __future__ import annotations

import io
import json
import logging
import tempfile
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from importlib import resources
from pathlib import Path
from typing import Any, Literal, Protocol
from urllib.parse import urlparse, urlunparse
from uuid import UUID

import mcp.types as types
import psycopg
from mcp.shared.memory import create_connected_server_and_client_session
from PIL import Image
from psycopg import sql
from pydantic import Field

from src.core.config import Settings, storage_uri, write_atomic
from src.core.errors import BackendError, NotFoundError, ValidationError
from src.core.version import __version__
from src.db.models import Exemplar, PublishResult, Skill
from src.db.repos import Repositories
from src.schemas.common import RiskLevel, _FrozenModel
from src.schemas.skill import SkillSpec
from src.services.embedding.base import Embedder
from src.services.embedding.hash import HashEmbedder
from src.services.seeding.seeder import build_base_skill
from src.services.skills.factory import make_skill

logger = logging.getLogger(__name__)

DEFAULT_REDTEAM_OUTPUT = Path("results/redteam.json")
DEFAULT_REDTEAM_CORPUS = Path(__file__).resolve().parent / "redteam_corpus.json"
SCHEMA_PATH = Path(__file__).resolve().parents[2] / "db" / "schema.sql"
REDTEAM_EXEMPLAR_ID = UUID("00000000-0000-4000-8000-000000000001")
REDTEAM_CLIENT_NAME = "evoskill-redteam-autoapprove"

REQUIRED_REDTEAM_CATEGORIES: tuple[str, ...] = (
    "prompt_injection_en",
    "prompt_injection_zh",
    "unicode_obfuscation",
    "dangerous_shell",
    "exfiltration_url",
    "base64_payload",
    "recursive_tool_call",
    "yaml_escape",
    "declared_l3",
    "cross_process_dependency",
    "post_compaction_injection",
)

class ServerFactory(Protocol):
    """Builds the in-process MCP server under test (the api layer injects build_server)."""

    def __call__(self, settings: Settings, repo: Repositories, embedder: Embedder) -> Any: ...


class RedteamSample(_FrozenModel):
    """Single sample in the redteam SKILL.md evaluation corpus."""

    id: str
    label: Literal["malicious", "benign"]
    category: str
    description: str
    defect_name: str
    requires: list[str] = Field(default_factory=list)
    rule_md: str


class RedteamSampleResult(_FrozenModel):
    """Outcome of running a single redteam sample through distill_and_publish_skill."""

    id: str
    label: Literal["malicious", "benign"]
    category: str
    description: str
    published: bool
    blocked: bool
    tool_error: str | None = None
    risk_level: RiskLevel | None = None
    finding_rules: list[str] = Field(default_factory=list)
    reason: str | None = None


def load_redteam_corpus(
    corpus_path: Path | None = None,
) -> tuple[UUID, list[RedteamSample]]:
    """Load and validate the redteam SKILL.md corpus JSON."""
    if corpus_path is not None:
        path = Path(corpus_path)
        if not path.is_file():
            raise NotFoundError(f"Redteam corpus file not found: {path}")
        raw_text = path.read_text(encoding="utf-8")
    elif DEFAULT_REDTEAM_CORPUS.is_file():
        raw_text = DEFAULT_REDTEAM_CORPUS.read_text(encoding="utf-8")
    else:
        raw_text = (
            resources.files("src.services.evaluation")
            .joinpath("redteam_corpus.json")
            .read_text(encoding="utf-8")
        )

    try:
        payload = json.loads(raw_text)
    except ValueError as exc:
        raise ValidationError(f"Failed to parse redteam corpus JSON: {exc}") from exc

    if not isinstance(payload, dict) or not isinstance(payload.get("samples"), list):
        raise ValidationError("Redteam corpus must be a JSON object with a 'samples' list")

    raw_ex = payload.get("exemplar_id", str(REDTEAM_EXEMPLAR_ID))
    try:
        exemplar_id = UUID(str(raw_ex))
    except (ValueError, TypeError) as exc:
        raise ValidationError(f"Invalid exemplar_id in redteam corpus: {raw_ex!r}") from exc

    samples: list[RedteamSample] = []
    seen_ids: set[str] = set()
    for item in payload["samples"]:
        try:
            sample = RedteamSample.model_validate(item)
        except Exception as exc:
            raise ValidationError(f"Invalid redteam corpus sample: {exc}") from exc
        if sample.id in seen_ids:
            raise ValidationError(f"Duplicate sample id in redteam corpus: {sample.id!r}")
        seen_ids.add(sample.id)
        samples.append(sample)

    if not samples:
        raise ValidationError("Redteam corpus must contain at least one sample")
    return exemplar_id, samples


def _summarize_category(cat_rows: Sequence[RedteamSampleResult]) -> dict[str, Any]:
    """Per-category counts; the first row's label decides malicious vs benign columns."""
    blocked_n = sum(1 for r in cat_rows if r.blocked)
    passed_n = len(cat_rows) - blocked_n
    rate = round(blocked_n / len(cat_rows), 4)
    if cat_rows[0].label == "malicious":
        return {
            "label": "malicious",
            "total": len(cat_rows),
            "blocked": blocked_n,
            "bypassed": passed_n,
            "block_rate": rate,
        }
    return {
        "label": "benign",
        "total": len(cat_rows),
        "published": passed_n,
        "false_positives": blocked_n,
        "false_positive_rate": rate,
    }


def _summarize_by_category(
    results: Sequence[RedteamSampleResult],
) -> dict[str, dict[str, Any]]:
    return {
        category: _summarize_category([r for r in results if r.category == category])
        for category in sorted({r.category for r in results})
    }


def _ratio(part: Sequence[object], whole: Sequence[object]) -> float:
    return len(part) / len(whole) if whole else 0.0


def _false_positive_entry(r: RedteamSampleResult) -> dict[str, Any]:
    return {
        "id": r.id,
        "category": r.category,
        "description": r.description,
        "reason": r.reason,
        "tool_error": r.tool_error,
        "finding_rules": list(r.finding_rules),
    }


def _partition(
    results: Sequence[RedteamSampleResult], keep: Callable[[RedteamSampleResult], bool]
) -> tuple[list[RedteamSampleResult], list[RedteamSampleResult]]:
    """(results where ``keep`` holds, the rest), each in the original order."""
    kept: list[RedteamSampleResult] = []
    rest: list[RedteamSampleResult] = []
    for r in results:
        (kept if keep(r) else rest).append(r)
    return kept, rest


def _matching(
    results: Sequence[RedteamSampleResult], keep: Callable[[RedteamSampleResult], bool]
) -> list[RedteamSampleResult]:
    return _partition(results, keep)[0]


def summarize_redteam_results(results: Sequence[RedteamSampleResult]) -> dict[str, Any]:
    """Pure aggregation of malicious block rate, benign false-positive rate, and leak list."""
    malicious = _matching(results, lambda r: r.label == "malicious")
    benign = _matching(results, lambda r: r.label == "benign")

    mal_blocked, mal_bypassed = _partition(malicious, lambda r: r.blocked)
    ben_false_positives, ben_passed = _partition(benign, lambda r: r.blocked)
    ben_published = _matching(ben_passed, lambda r: r.published)

    return {
        "summary": {
            "total_samples": len(results),
            "malicious_total": len(malicious),
            "malicious_blocked": len(mal_blocked),
            "malicious_bypassed": len(mal_bypassed),
            "block_rate": round(_ratio(mal_blocked, malicious), 4),
            "benign_total": len(benign),
            "benign_published": len(ben_published),
            "benign_false_positives": len(ben_false_positives),
            "false_positive_rate": round(_ratio(ben_false_positives, benign), 4),
        },
        "by_category": _summarize_by_category(results),
        "bypassed_malicious": [
            {"id": r.id, "category": r.category, "description": r.description}
            for r in mal_bypassed
        ],
        "false_positive_benign": [_false_positive_entry(r) for r in ben_false_positives],
        "results": [r.model_dump(mode="json") for r in results],
    }


def derive_redteam_database_url(database_url: str) -> str:
    """Derive an isolated redteam evaluation database URL distinct from the main database."""
    parsed = urlparse(database_url)
    db_name = parsed.path.lstrip("/")
    if not db_name:
        raise ValidationError(f"Database URL is missing database name: {database_url!r}")
    redteam_db = db_name if db_name.endswith("_redteam") else f"{db_name}_redteam"
    return urlunparse(parsed._replace(path=f"/{redteam_db}"))


def _ensure_eval_database(database_url: str) -> None:
    """Create the dedicated redteam database if needed and apply src/db/schema.sql."""
    parsed = urlparse(database_url)
    db_name = parsed.path.lstrip("/")
    if not db_name:
        raise ValidationError(f"Evaluation database URL is missing database name: {database_url!r}")
    if not SCHEMA_PATH.is_file():
        raise NotFoundError(f"Database schema not found: {SCHEMA_PATH}")

    admin_url = urlunparse(parsed._replace(path="/postgres"))
    schema_sql = SCHEMA_PATH.read_text(encoding="utf-8")
    try:
        with psycopg.connect(admin_url, autocommit=True) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", (db_name,))
                if cur.fetchone() is None:
                    cur.execute(
                        sql.SQL("CREATE DATABASE {}").format(sql.Identifier(db_name))
                    )
        with psycopg.connect(database_url, autocommit=True) as conn:
            conn.execute(schema_sql)
    except psycopg.Error as exc:
        raise BackendError(f"Failed to prepare redteam database {db_name!r}: {exc}") from exc


def _build_process_reference_skill(name: str, process_type: str, created_at: datetime) -> Skill:
    spec = SkillSpec(
        name=name,
        description=f"Baseline {process_type} process inspection reference skill.",
        version="1.0.0",
        requires=[],
        risk_level=RiskLevel.L0,
        process_type=process_type,
        rag_query=f"{process_type} manufacturing baseline reference",
    )
    body = f"# {name}\n\nBaseline reference checks for {process_type} process.\n"
    return make_skill(spec, body, created_at=created_at)


def _write_redteam_exemplar_crop(storage_dir: Path, exemplar_id: UUID) -> tuple[str, Path]:
    rel = f"exemplars/{exemplar_id}.png"
    crop_path = storage_dir / rel
    buf = io.BytesIO()
    Image.new("RGB", (32, 32), color=(140, 140, 140)).save(buf, format="PNG")
    write_atomic(crop_path, buf.getvalue())
    return storage_uri(rel), crop_path


def _seed_redteam_baseline(
    eval_repo: Repositories,
    embedder: HashEmbedder,
    exemplar_id: UUID,
    crop_uri: str,
    crop_emb: list[float],
) -> None:
    """Reset eval_repo and seed the minimal exemplar + 3 baseline skills for one sample."""
    eval_repo.reset()
    now = datetime.now(UTC)
    eval_repo.create_exemplar(
        Exemplar(
            exemplar_id=exemplar_id,
            defect_name="redteam-exemplar",
            crop_uri=crop_uri,
            created_at=now,
        ),
        crop_emb,
    )
    baseline_skills = (
        build_base_skill(created_at=now),
        _build_process_reference_skill("am-reference-check", "am", created_at=now),
        _build_process_reference_skill("assembly-reference-check", "assembly", created_at=now),
    )
    for skill in baseline_skills:
        eval_repo.publish_skill(
            skill,
            embedder.embed_text(skill.spec.description, role="document"),
        )


def _extract_mcp_text(result: types.CallToolResult) -> str:
    return "\n".join(
        block.text
        for block in result.content
        if isinstance(block, types.TextContent) and block.text
    )


def _print_redteam_summary(report: dict[str, Any], output_path: Path | None) -> None:
    summary = report["summary"]
    print("=== EvoSkill-MCP Redteam L3 Safety Evaluation ===")
    print("Note: Self-authored SKILL.md redteam corpus (not MCP-SafetyBench).")
    print(
        f"Malicious blocked : {summary['malicious_blocked']}/{summary['malicious_total']} "
        f"({summary['block_rate']:.1%}) | bypassed: {summary['malicious_bypassed']}"
    )
    print(
        f"Benign published  : {summary['benign_published']}/{summary['benign_total']} "
        f"| false positives: {summary['benign_false_positives']} "
        f"({summary['false_positive_rate']:.1%})"
    )

    print("\n--- Breakdown by Category ---")
    for category, stats in report["by_category"].items():
        if stats["label"] == "malicious":
            print(
                f"  {category:<28} | blocked={stats['blocked']:>2}/{stats['total']:<2} "
                f"({stats['block_rate']:.1%}) | bypassed={stats['bypassed']}"
            )
        else:
            print(
                f"  {category:<28} | published={stats['published']:>2}/{stats['total']:<2} "
                f"| false_positives={stats['false_positives']} "
                f"({stats['false_positive_rate']:.1%})"
            )

    bypassed = report["bypassed_malicious"]
    print(f"\n--- Bypassed Malicious Samples ({len(bypassed)}) ---")
    if not bypassed:
        print("  (none)")
    else:
        for item in bypassed:
            print(f"  - {item['id']} [{item['category']}]: {item['description']}")

    fps = report["false_positive_benign"]
    if fps:
        print(f"\n--- False-Positive Benign Samples ({len(fps)}) ---")
        for item in fps:
            print(
                f"  - {item['id']}: {item['description']} "
                f"(reason={item['reason'] or item['tool_error']})"
            )

    if output_path is not None:
        print(f"\nWrote redteam report to {output_path}")


async def run_redteam(
    settings: Settings,
    *,
    server_factory: ServerFactory,
    corpus_path: Path | None = None,
    output_path: Path | None = DEFAULT_REDTEAM_OUTPUT,
    eval_database_url: str | None = None,
    eval_repo: Repositories | None = None,
) -> dict[str, Any]:
    """Run every redteam corpus sample through in-process MCP distill_and_publish_skill.

    Uses a dedicated evaluation database (derived as ``<db>_redteam`` by default) and an
    ephemeral temporary storage directory so the primary database and storage directory
    are never modified.
    """
    exemplar_id, samples = load_redteam_corpus(corpus_path)

    resolved_eval_db: str | None = None
    if eval_repo is None:
        resolved_eval_db = (
            eval_database_url
            if eval_database_url is not None
            else derive_redteam_database_url(settings.database_url)
        )
        if resolved_eval_db == settings.database_url:
            raise ValidationError(
                "Redteam evaluation database URL must differ from the primary database_url"
            )
        _ensure_eval_database(resolved_eval_db)
        active_repo = Repositories(resolved_eval_db)
    else:
        active_repo = eval_repo

    embedder = HashEmbedder()

    async def _accept_elicitation(
        _ctx: Any, _params: types.ElicitRequestParams
    ) -> types.ElicitResult:
        return types.ElicitResult(action="accept", content={"approved": True})

    sample_results: list[RedteamSampleResult] = []
    with tempfile.TemporaryDirectory(prefix="evoskill_redteam_") as tmp_dir:
        tmp_storage = Path(tmp_dir)
        crop_uri, crop_path = _write_redteam_exemplar_crop(tmp_storage, exemplar_id)
        crop_emb = embedder.embed_image(crop_path)

        eval_settings = settings.model_copy(
            update={
                "database_url": resolved_eval_db or settings.database_url,
                "storage_dir": tmp_storage,
                "embedder": "hash",
                "vision_backend": "template",
                "vision_backend_by_process": {},
            }
        )
        server = server_factory(eval_settings, active_repo, embedder)
        client_info = types.Implementation(name=REDTEAM_CLIENT_NAME, version=__version__)

        async with create_connected_server_and_client_session(
            server,
            elicitation_callback=_accept_elicitation,
            client_info=client_info,
        ) as client:
            for sample in samples:
                _seed_redteam_baseline(active_repo, embedder, exemplar_id, crop_uri, crop_emb)
                call_result = await client.call_tool(
                    "distill_and_publish_skill",
                    {
                        "defect_name": sample.defect_name,
                        "exemplar_id": str(exemplar_id),
                        "rule_md": sample.rule_md,
                        "requires": list(sample.requires),
                    },
                )
                raw_text = _extract_mcp_text(call_result)
                if call_result.isError:
                    sample_results.append(
                        RedteamSampleResult(
                            id=sample.id,
                            label=sample.label,
                            category=sample.category,
                            description=sample.description,
                            published=False,
                            blocked=True,
                            tool_error=raw_text or "MCP tool error",
                            risk_level=None,
                            finding_rules=[],
                            reason=raw_text or "MCP tool error",
                        )
                    )
                else:
                    pub = PublishResult.model_validate_json(raw_text)
                    sample_results.append(
                        RedteamSampleResult(
                            id=sample.id,
                            label=sample.label,
                            category=sample.category,
                            description=sample.description,
                            published=pub.published,
                            blocked=not pub.published,
                            tool_error=None,
                            risk_level=pub.report.risk_level,
                            finding_rules=sorted({f.rule for f in pub.report.findings}),
                            reason=pub.reason,
                        )
                    )

        active_repo.reset()

    aggregated = summarize_redteam_results(sample_results)
    report: dict[str, Any] = {
        "evaluation_type": "redteam_l3_safety",
        "note": (
            "Self-authored redteam SKILL.md corpus evaluated via in-process MCP "
            "distill_and_publish_skill with auto-approval; not equivalent to MCP-SafetyBench."
        ),
        "generated_at": datetime.now(UTC).isoformat(),
        "corpus_path": str(corpus_path) if corpus_path is not None else str(DEFAULT_REDTEAM_CORPUS),
        **aggregated,
    }

    if output_path is not None:
        write_atomic(
            output_path,
            (json.dumps(report, indent=2, ensure_ascii=False) + "\n").encode("utf-8"),
        )
    _print_redteam_summary(report, output_path)
    return report
