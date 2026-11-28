"""Reproducible evidence-source ablation runner (C0-C3) and CP token measurements."""

from __future__ import annotations

import json
import logging
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING, Any

from pydantic import Field

from src.core.config import Settings, write_atomic
from src.core.errors import BackendError, ValidationError
from src.db.models import InspectionAnswer
from src.db.models.session import InspectionSession
from src.db.repos import Repositories
from src.schemas.common import RunEventType, SessionStatus, Verdict, _FrozenModel
from src.schemas.inspection import RunEvent
from src.services.embedding.base import Embedder
from src.services.evaluation.demo import (
    DEMO_AUTO_APPROVE_WARNING,
    DEMO_CLIENT_NAME_PREFIX,
    distill_teaching_sessions,
    inspect_holdout_sessions,
    load_manifest_splits,
    score_predictions,
)
from src.services.inspection._mcp_client import _VERDICT_SEVERITY
from src.services.skills.compaction import estimate_tokens

if TYPE_CHECKING:
    from src.services.inspection._mcp_client import Connect
    from src.services.llm.reasoner import Reasoner

logger = logging.getLogger(__name__)

DEFAULT_ABLATION_OUTPUT = Path("results/ablation.json")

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


class NodeEvidence(_FrozenModel):
    """Per-DAG-node evidence captured from NODE_FINISHED events."""

    skill: str
    has_exemplar: bool = True
    visual_hit: bool
    n_conditions: int = Field(ge=0)
    conditions_hold: bool


class AblationObservation(_FrozenModel):
    """Per-sample inspection evidence used to recompute C0-C3 counterfactual verdicts."""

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

    from src.services.inspection.harness import decide_verdict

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
    from src.services.inspection.harness import decide_verdict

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
    repo: Repositories,
    reasoner: Reasoner,
    embedder: Embedder,
    *,
    connect: Connect | None = None,
    output_path: Path | None = DEFAULT_ABLATION_OUTPUT,
) -> dict[str, Any]:
    """Run evidence-source ablation reusing demo's distill/inspect flow and scoring."""
    try:
        return await _run_ablation_body(
            settings, repo, reasoner, embedder, connect=connect, output_path=output_path
        )
    finally:
        await reasoner.aclose()


async def _run_ablation_body(
    settings: Settings,
    repo: Repositories,
    reasoner: Reasoner,
    embedder: Embedder,
    *,
    connect: Connect | None = None,
    output_path: Path | None = DEFAULT_ABLATION_OUTPUT,
) -> dict[str, Any]:
    from src.services.inspection.harness import Harness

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
        harness, manifest, process_types, holdout_by_proc, capture_events=True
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
