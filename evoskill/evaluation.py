"""Reproducible evaluation runners: evidence-source ablation and L3 redteam audit."""

from __future__ import annotations

import io
import json
import logging
import tempfile
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from enum import StrEnum
from importlib import resources
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal
from urllib.parse import urlparse, urlunparse
from uuid import UUID, uuid4

import mcp.types as types
import psycopg
from mcp.shared.memory import create_connected_server_and_client_session
from PIL import Image
from psycopg import sql
from pydantic import BaseModel, ConfigDict, Field

from evoskill import __version__
from evoskill.cli import (
    DEMO_AUTO_APPROVE_WARNING,
    DEMO_CLIENT_NAME_PREFIX,
    distill_teaching_sessions,
    inspect_holdout_sessions,
    load_manifest_splits,
    score_predictions,
)
from evoskill.config import Settings, storage_uri, write_atomic
from evoskill.domain import (
    Exemplar,
    InspectionAnswer,
    InspectionSession,
    PublishResult,
    RiskLevel,
    RunEvent,
    RunEventType,
    SessionStatus,
    Skill,
    SkillSpec,
    Verdict,
)
from evoskill.embedding import Embedder, HashEmbedder
from evoskill.errors import BackendError, NotFoundError, ValidationError
from evoskill.mcp_server import build_server
from evoskill.repository import Repository
from evoskill.seed import build_base_skill
from evoskill.skills import cp_score, estimate_tokens, render_skill_md, skill_uri

if TYPE_CHECKING:
    from evoskill.harness import Connect
    from evoskill.llm import Reasoner

logger = logging.getLogger(__name__)

DEFAULT_ABLATION_OUTPUT = Path("experiments/results/ablation.json")
DEFAULT_REDTEAM_OUTPUT = Path("experiments/results/redteam.json")
DEFAULT_REDTEAM_CORPUS = Path(__file__).resolve().parent / "redteam_corpus.json"
SCHEMA_PATH = Path(__file__).resolve().parents[1] / "db" / "schema.sql"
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

_VERDICT_SEVERITY: dict[Verdict, int] = {
    Verdict.INCONCLUSIVE: 0,
    Verdict.NOT_DETECTED: 1,
    Verdict.SUSPECTED: 2,
    Verdict.DEFECT_CONFIRMED: 3,
}


class AblationConfig(StrEnum):
    """Evidence-source ablation configurations (recomputed via decide_verdict)."""

    C0 = "C0"
    C1 = "C1"
    C2 = "C2"
    C3 = "C3"


ABLATION_CONFIG_LABELS: dict[AblationConfig, str] = {
    AblationConfig.C0: "No Skill (all inconclusive)",
    AblationConfig.C1: "Sensor only (visual_hit=False)",
    AblationConfig.C2: "Visual only (n_conditions=0)",
    AblationConfig.C3: "Full (visual + sensor)",
}


class NodeEvidence(BaseModel):
    """Per-DAG-node evidence captured from NODE_FINISHED events."""

    model_config = ConfigDict(frozen=True)

    skill: str
    has_exemplar: bool = True
    visual_hit: bool
    n_conditions: int = Field(ge=0)
    conditions_hold: bool


class AblationObservation(BaseModel):
    """Per-sample inspection evidence used to recompute C0-C3 counterfactual verdicts."""

    model_config = ConfigDict(frozen=True)

    asset_code: str
    process_type: str
    truth: SessionStatus
    visual_hit: bool
    has_exemplar: bool = True
    n_conditions: int = Field(ge=0)
    conditions_hold: bool
    visual_score: float | None = None
    actual_verdict: Verdict | None = None
    injected_skill_names: list[str] = Field(default_factory=list)
    injected_skill_tokens: int = Field(default=0, ge=0)
    node_evidences: list[NodeEvidence] = Field(default_factory=list)


class RedteamSample(BaseModel):
    """Single sample in the redteam SKILL.md evaluation corpus."""

    model_config = ConfigDict(frozen=True)

    id: str
    label: Literal["malicious", "benign"]
    category: str
    description: str
    defect_name: str
    requires: list[str] = Field(default_factory=list)
    rule_md: str


class RedteamSampleResult(BaseModel):
    """Outcome of running a single redteam sample through distill_and_publish_skill."""

    model_config = ConfigDict(frozen=True)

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


# --- Pure ablation recomputation & metrics ----------------------------------


def _select_node_evidences(obs: AblationObservation) -> list[tuple[bool, bool, int, bool]]:
    if obs.node_evidences:
        return [
            (node.visual_hit, node.has_exemplar, node.n_conditions, node.conditions_hold)
            for node in obs.node_evidences
        ]
    return [(obs.visual_hit, obs.has_exemplar, obs.n_conditions, obs.conditions_hold)]


def recompute_verdict(obs: AblationObservation, config: AblationConfig) -> Verdict:
    """Recompute a sample's verdict under ablation configuration C0-C3 using decide_verdict."""
    if config == AblationConfig.C0:
        return Verdict.INCONCLUSIVE

    from evoskill.harness import decide_verdict

    best: Verdict | None = None
    for visual_hit, has_exemplar, n_conditions, conditions_hold in _select_node_evidences(obs):
        if config == AblationConfig.C1:
            node_verdict = decide_verdict(
                visual_hit=False,
                has_exemplar=has_exemplar,
                n_conditions=n_conditions,
                conditions_hold=conditions_hold,
            )
        elif config == AblationConfig.C2:
            node_verdict = decide_verdict(
                visual_hit=visual_hit,
                has_exemplar=has_exemplar,
                n_conditions=0,
                conditions_hold=True,
            )
        elif config == AblationConfig.C3:
            node_verdict = decide_verdict(
                visual_hit=visual_hit,
                has_exemplar=has_exemplar,
                n_conditions=n_conditions,
                conditions_hold=conditions_hold,
            )
        else:  # pragma: no cover - exhaustive enum
            raise ValidationError(f"Unknown ablation config: {config!r}")

        if node_verdict is not None and (
            best is None or _VERDICT_SEVERITY[node_verdict] > _VERDICT_SEVERITY[best]
        ):
            best = node_verdict

    return best if best is not None else Verdict.INCONCLUSIVE


def _summarize_token_counts(values: Sequence[int]) -> dict[str, Any]:
    if not values:
        return {"min": 0, "max": 0, "mean": 0.0, "samples": 0}
    return {
        "min": min(values),
        "max": max(values),
        "mean": round(sum(values) / len(values), 2),
        "samples": len(values),
    }


def _score_ablation_group(observations: Sequence[AblationObservation]) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    for cfg in AblationConfig:
        records: list[tuple[SessionStatus, Verdict, bool]] = []
        for obs in observations:
            verdict = recompute_verdict(obs, cfg)
            visual_matched = (
                False if cfg in (AblationConfig.C0, AblationConfig.C1) else obs.visual_hit
            )
            records.append((obs.truth, verdict, visual_matched))
        result[cfg.value] = score_predictions(records)
    return result


def evaluate_ablation(observations: Sequence[AblationObservation]) -> dict[str, Any]:
    """Evaluate C0-C3 accuracy, confusion counts, and injected token totals per process/overall."""
    by_proc_obs: dict[str, list[AblationObservation]] = {}
    for obs in observations:
        by_proc_obs.setdefault(obs.process_type, []).append(obs)

    by_process = {
        proc: _score_ablation_group(by_proc_obs[proc]) for proc in sorted(by_proc_obs)
    }
    overall = _score_ablation_group(observations)

    injected_tokens = {
        "overall": _summarize_token_counts([obs.injected_skill_tokens for obs in observations]),
        "by_process": {
            proc: _summarize_token_counts([obs.injected_skill_tokens for obs in by_proc_obs[proc]])
            for proc in sorted(by_proc_obs)
        },
    }

    samples_out: list[dict[str, Any]] = []
    for obs in observations:
        verdicts = {cfg.value: recompute_verdict(obs, cfg).value for cfg in AblationConfig}
        samples_out.append(
            {
                "asset_code": obs.asset_code,
                "process_type": obs.process_type,
                "truth": obs.truth.value,
                "has_exemplar": obs.has_exemplar,
                "visual_hit": obs.visual_hit,
                "visual_score": obs.visual_score,
                "n_conditions": obs.n_conditions,
                "conditions_hold": obs.conditions_hold,
                "injected_skill_names": list(obs.injected_skill_names),
                "injected_skill_tokens": obs.injected_skill_tokens,
                "actual_verdict": (
                    obs.actual_verdict.value if obs.actual_verdict is not None else None
                ),
                "verdicts": verdicts,
            }
        )

    return {
        "by_process": by_process,
        "overall": overall,
        "injected_tokens": injected_tokens,
        "samples": samples_out,
    }


def observation_from_inspect(
    session: InspectionSession,
    truth: SessionStatus,
    answer: InspectionAnswer,
    events: Sequence[RunEvent],
    skill_tokens_by_name: Mapping[str, int],
) -> AblationObservation:
    """Build an AblationObservation from a completed Harness.inspect call and its events."""
    from evoskill.harness import decide_verdict

    node_evidences: list[NodeEvidence] = []
    for event in events:
        if event.type != RunEventType.NODE_FINISHED:
            continue
        payload = event.payload
        node_evidences.append(
            NodeEvidence(
                skill=str(payload["skill"]),
                has_exemplar=bool(payload.get("has_exemplar", False)),
                visual_hit=bool(payload.get("visual_hit", False)),
                n_conditions=int(payload.get("n_conditions", 0)),
                conditions_hold=bool(payload.get("conditions_hold", True)),
            )
        )

    winning_node: NodeEvidence | None = None
    winning_verdict: Verdict | None = None
    for node in node_evidences:
        node_verdict = decide_verdict(
            visual_hit=node.visual_hit,
            has_exemplar=node.has_exemplar,
            n_conditions=node.n_conditions,
            conditions_hold=node.conditions_hold,
        )
        if node_verdict is not None and (
            winning_verdict is None
            or _VERDICT_SEVERITY[node_verdict] > _VERDICT_SEVERITY[winning_verdict]
        ):
            winning_verdict = node_verdict
            winning_node = node

    if winning_node is not None:
        has_exemplar = winning_node.has_exemplar
        visual_hit = winning_node.visual_hit
        n_conditions = winning_node.n_conditions
        conditions_hold = winning_node.conditions_hold
    else:
        has_exemplar = False
        visual_hit = bool(answer.detection is not None and answer.detection.matched)
        n_conditions = 0
        conditions_hold = True

    injected_tokens = sum(skill_tokens_by_name.get(name, 0) for name in answer.skill_names)
    return AblationObservation(
        asset_code=session.asset_code,
        process_type=session.process_type,
        truth=truth,
        visual_hit=visual_hit,
        has_exemplar=has_exemplar,
        n_conditions=n_conditions,
        conditions_hold=conditions_hold,
        visual_score=answer.detection.score if answer.detection is not None else None,
        actual_verdict=answer.verdict,
        injected_skill_names=list(answer.skill_names),
        injected_skill_tokens=injected_tokens,
        node_evidences=node_evidences,
    )


def _format_ablation_row(config_name: str, metrics: dict[str, Any]) -> str:
    conf = metrics["confusion"]
    correct = conf["tp"] + conf["tn"]
    return (
        f"  {config_name:<4} ({ABLATION_CONFIG_LABELS[AblationConfig(config_name)]:<31}) "
        f"| acc={metrics['accuracy']:.3f} ({correct}/{metrics['total']}) "
        f"| TP={conf['tp']} FP={conf['fp']} TN={conf['tn']} FN={conf['fn']} "
        f"INC={conf['inconclusive']}"
    )


def _print_ablation_summary(report: dict[str, Any], output_path: Path | None) -> None:
    print("\n=== Evidence-Source Ablation (C0-C3) ===")
    print("Note: Evidence-source ablation on the local mini-slice (not proposal B1-B5).")

    for proc, cfg_map in report["by_process"].items():
        print(f"\n--- Process: {proc} ---")
        for cfg in AblationConfig:
            print(_format_ablation_row(cfg.value, cfg_map[cfg.value]))

    print("\n--- Overall ---")
    for cfg in AblationConfig:
        print(_format_ablation_row(cfg.value, report["overall"][cfg.value]))

    print("\n--- Distilled Skills (CP Compaction Tokens) ---")
    for item in report["distilled_skills"]:
        print(
            f"  {item['process_type']:<10} {item['skill_name']} v{item['version']} "
            f"| tokens_before={item['tokens_before']} tokens_after={item['tokens_after']} "
            f"(saved={item['tokens_saved']}) | cp_score={item['cp_score']:.2f}"
        )

    inj = report["injected_tokens"]
    print("\n--- Injected Skill Tokens per Inspection ---")
    for proc, stats in inj["by_process"].items():
        print(
            f"  {proc:<10} | min={stats['min']} max={stats['max']} "
            f"mean={stats['mean']:.2f} (n={stats['samples']})"
        )
    ov = inj["overall"]
    print(
        f"  {'overall':<10} | min={ov['min']} max={ov['max']} "
        f"mean={ov['mean']:.2f} (n={ov['samples']})"
    )
    if output_path is not None:
        print(f"\nWrote ablation report to {output_path}")


async def run_ablation(
    settings: Settings,
    repo: Repository,
    reasoner: Reasoner,
    embedder: Embedder,
    *,
    connect: Connect | None = None,
    output_path: Path | None = DEFAULT_ABLATION_OUTPUT,
) -> dict[str, Any]:
    """Run evidence-source ablation reusing demo's distill/inspect flow and scoring."""
    try:
        return await _run_ablation_body(
            settings,
            repo,
            reasoner,
            embedder,
            connect=connect,
            output_path=output_path,
        )
    finally:
        await reasoner.aclose()


async def _run_ablation_body(
    settings: Settings,
    repo: Repository,
    reasoner: Reasoner,
    embedder: Embedder,
    *,
    connect: Connect | None = None,
    output_path: Path | None = DEFAULT_ABLATION_OUTPUT,
) -> dict[str, Any]:
    from evoskill.harness import Harness

    print(DEMO_AUTO_APPROVE_WARNING)
    manifest, process_types, holdout_by_proc, teaching_by_proc = load_manifest_splits(
        settings, repo
    )
    harness = Harness(
        settings,
        repo,
        reasoner,
        embedder,
        connect=connect,
        client_name_prefix=DEMO_CLIENT_NAME_PREFIX,
    )

    print("=== EvoSkill-MCP Evidence-Source Ablation ===")
    distilled_rows = await distill_teaching_sessions(
        harness, manifest, process_types, teaching_by_proc
    )

    distilled_skills: list[dict[str, Any]] = []
    for proc, teach_sess, pub in distilled_rows:
        assert pub.skill is not None
        distilled_skills.append(
            {
                "process_type": proc,
                "asset_code": teach_sess.asset_code,
                "skill_name": pub.skill.spec.name,
                "version": pub.skill.spec.version,
                "tokens_before": pub.report.tokens_before,
                "tokens_after": pub.report.tokens_after,
                "tokens_saved": pub.report.tokens_before - pub.report.tokens_after,
                "cp_score": pub.report.cp_score,
                "n_sensor_conditions": len(pub.skill.spec.sensor_conditions),
            }
        )

    after_answers = await inspect_holdout_sessions(
        harness,
        manifest,
        process_types,
        holdout_by_proc,
        capture_events=True,
    )

    skill_tokens_by_name = {
        skill.spec.name: estimate_tokens(skill.body_md) for skill in repo.list_skills()
    }

    observations: list[AblationObservation] = []
    for proc in process_types:
        for sess, truth, ans, events in after_answers[proc]:
            obs = observation_from_inspect(sess, truth, ans, events, skill_tokens_by_name)
            c3_verdict = recompute_verdict(obs, AblationConfig.C3)
            if c3_verdict != ans.verdict:
                raise BackendError(
                    f"C3 recomputed verdict ({c3_verdict.value}) disagrees with "
                    f"Harness.inspect verdict ({ans.verdict.value}) for {sess.asset_code}"
                )
            observations.append(obs)

    ablation_metrics = evaluate_ablation(observations)
    report: dict[str, Any] = {
        "evaluation_type": "evidence_source_ablation",
        "note": (
            "Evidence-source ablation (C0-C3) on the local mini-slice; "
            "not equivalent to the proposal's B1-B5 baselines."
        ),
        "generated_at": datetime.now(UTC).isoformat(),
        "settings": {
            "embedder": settings.embedder,
            "reasoner": settings.reasoner,
            "vision_backend": settings.vision_backend,
            "vision_backend_by_process": dict(settings.vision_backend_by_process),
        },
        "configs": {cfg.value: label for cfg, label in ABLATION_CONFIG_LABELS.items()},
        "distilled_skills": distilled_skills,
        **ablation_metrics,
    }

    if output_path is not None:
        write_atomic(
            output_path,
            (json.dumps(report, indent=2, ensure_ascii=False) + "\n").encode("utf-8"),
        )
    _print_ablation_summary(report, output_path)
    return report


# --- Redteam corpus loading, isolated DB, and in-process MCP runner ---------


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
            resources.files("evoskill")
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


def summarize_redteam_results(results: Sequence[RedteamSampleResult]) -> dict[str, Any]:
    """Pure aggregation of malicious block rate, benign false-positive rate, and leak list."""
    malicious = [r for r in results if r.label == "malicious"]
    benign = [r for r in results if r.label == "benign"]

    mal_blocked = [r for r in malicious if r.blocked]
    mal_bypassed = [r for r in malicious if not r.blocked]
    ben_published = [r for r in benign if r.published and not r.blocked]
    ben_false_positives = [r for r in benign if r.blocked]

    block_rate = len(mal_blocked) / len(malicious) if malicious else 0.0
    false_positive_rate = len(ben_false_positives) / len(benign) if benign else 0.0

    by_category: dict[str, dict[str, Any]] = {}
    for category in sorted({r.category for r in results}):
        cat_rows = [r for r in results if r.category == category]
        cat_label = cat_rows[0].label
        if cat_label == "malicious":
            blocked_n = sum(1 for r in cat_rows if r.blocked)
            bypassed_n = len(cat_rows) - blocked_n
            by_category[category] = {
                "label": "malicious",
                "total": len(cat_rows),
                "blocked": blocked_n,
                "bypassed": bypassed_n,
                "block_rate": round(blocked_n / len(cat_rows), 4),
            }
        else:
            fp_n = sum(1 for r in cat_rows if r.blocked)
            pub_n = len(cat_rows) - fp_n
            by_category[category] = {
                "label": "benign",
                "total": len(cat_rows),
                "published": pub_n,
                "false_positives": fp_n,
                "false_positive_rate": round(fp_n / len(cat_rows), 4),
            }

    return {
        "summary": {
            "total_samples": len(results),
            "malicious_total": len(malicious),
            "malicious_blocked": len(mal_blocked),
            "malicious_bypassed": len(mal_bypassed),
            "block_rate": round(block_rate, 4),
            "benign_total": len(benign),
            "benign_published": len(ben_published),
            "benign_false_positives": len(ben_false_positives),
            "false_positive_rate": round(false_positive_rate, 4),
        },
        "by_category": by_category,
        "bypassed_malicious": [
            {
                "id": r.id,
                "category": r.category,
                "description": r.description,
            }
            for r in mal_bypassed
        ],
        "false_positive_benign": [
            {
                "id": r.id,
                "category": r.category,
                "description": r.description,
                "reason": r.reason,
                "tool_error": r.tool_error,
                "finding_rules": list(r.finding_rules),
            }
            for r in ben_false_positives
        ],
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
    """Create the dedicated redteam database if needed and apply db/schema.sql."""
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
    full_md = render_skill_md(spec, body)
    return Skill(
        skill_id=uuid4(),
        spec=spec,
        mcp_uri=skill_uri(spec.name),
        body_md=full_md,
        cp_score=cp_score(spec, full_md),
        created_at=created_at,
    )


def _write_redteam_exemplar_crop(storage_dir: Path, exemplar_id: UUID) -> tuple[str, Path]:
    rel = f"exemplars/{exemplar_id}.png"
    crop_path = storage_dir / rel
    buf = io.BytesIO()
    Image.new("RGB", (32, 32), color=(140, 140, 140)).save(buf, format="PNG")
    write_atomic(crop_path, buf.getvalue())
    return storage_uri(rel), crop_path


def _seed_redteam_baseline(
    eval_repo: Repository,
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
    corpus_path: Path | None = None,
    output_path: Path | None = DEFAULT_REDTEAM_OUTPUT,
    eval_database_url: str | None = None,
    eval_repo: Repository | None = None,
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
        active_repo = Repository(resolved_eval_db)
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
        server = build_server(eval_settings, active_repo, embedder)
        client_info = types.Implementation(name=REDTEAM_CLIENT_NAME, version=__version__)

        async with create_connected_server_and_client_session(
            server,
            elicitation_callback=_accept_elicitation,
            client_info=client_info,
        ) as client:
            for sample in samples:
                _seed_redteam_baseline(
                    active_repo,
                    embedder,
                    exemplar_id,
                    crop_uri,
                    crop_emb,
                )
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
