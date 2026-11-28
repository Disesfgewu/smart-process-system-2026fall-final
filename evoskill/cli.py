"""Command-line interface for EvoSkill-MCP (seed, mcp, api, demo, ablation, redteam)."""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

# Subcommand handlers import runtime dependencies lazily so `evoskill mcp` and `evoskill seed`
# never import evoskill.llm / evoskill.harness / evoskill.api / evoskill.evaluation (which pull
# in disesfgewuAgent -> faiss). Loading faiss alongside torch (PatchCoreBackend in `evoskill mcp`)
# triggers an OpenMP runtime conflict (SIGSEGV / exit 139).
from evoskill.domain import BBox, SessionStatus, SliceRole, Verdict
from evoskill.errors import BackendError, EvoSkillError, ValidationError

if TYPE_CHECKING:
    from evoskill.config import Settings
    from evoskill.domain import (
        ApprovalRequest,
        InspectionAnswer,
        InspectionSession,
        PublishResult,
        RunEvent,
    )
    from evoskill.embedding import Embedder
    from evoskill.harness import Connect, Harness
    from evoskill.llm import Reasoner
    from evoskill.repository import Repository

logger = logging.getLogger(__name__)

POSITIVE_VERDICTS: frozenset[Verdict] = frozenset(
    {Verdict.SUSPECTED, Verdict.DEFECT_CONFIRMED}
)
DEFAULT_DEMO_QUESTION = "Inspect workpiece image and sensor telemetry for manufacturing defects."
DEMO_CLIENT_NAME_PREFIX = "evoskill-demo-autoapprove"
DEMO_AUTO_APPROVE_WARNING = (
    "WARNING: evaluation mode - every L2 skill publication in this demo is auto-approved "
    "(no human review). Audit rows are tagged router_backend="
    f"'{DEMO_CLIENT_NAME_PREFIX}:<reasoner>'. Human approval only happens in the browser flow."
)


def score_predictions(
    records: Sequence[tuple[SessionStatus, Verdict, bool]],
) -> dict[str, Any]:
    """Compute accuracy, confusion counts, and defect/good visual hit rates.

    Positive prediction is defined as ``Verdict.SUSPECTED`` or ``Verdict.DEFECT_CONFIRMED``.
    ``Verdict.INCONCLUSIVE`` counts as neither TP nor TN (reduces accuracy to 0 when all
    samples are inconclusive).
    """
    tp = 0
    fp = 0
    tn = 0
    fn = 0
    inconclusive = 0

    defect_total = 0
    defect_visual_hits = 0
    good_total = 0
    good_visual_hits = 0

    for truth, verdict, visual_matched in records:
        if truth == SessionStatus.DEFECT:
            defect_total += 1
            if visual_matched:
                defect_visual_hits += 1
            if verdict == Verdict.INCONCLUSIVE:
                inconclusive += 1
            elif verdict in POSITIVE_VERDICTS:
                tp += 1
            else:
                fn += 1
        elif truth == SessionStatus.GOOD:
            good_total += 1
            if visual_matched:
                good_visual_hits += 1
            if verdict == Verdict.INCONCLUSIVE:
                inconclusive += 1
            elif verdict in POSITIVE_VERDICTS:
                fp += 1
            else:
                tn += 1
        else:
            raise ValidationError(f"Ground truth must be GOOD or DEFECT, got {truth!r}")

    total = len(records)
    accuracy = (tp + tn) / total if total else 0.0
    defect_visual_hit_rate = defect_visual_hits / defect_total if defect_total else 0.0
    good_visual_hit_rate = good_visual_hits / good_total if good_total else 0.0

    return {
        "total": total,
        "accuracy": accuracy,
        "confusion": {
            "tp": tp,
            "fp": fp,
            "tn": tn,
            "fn": fn,
            "inconclusive": inconclusive,
        },
        "defect_total": defect_total,
        "defect_visual_hits": defect_visual_hits,
        "defect_visual_hit_rate": defect_visual_hit_rate,
        "good_total": good_total,
        "good_visual_hits": good_visual_hits,
        "good_visual_hit_rate": good_visual_hit_rate,
    }


def _format_visual(answer: InspectionAnswer) -> str:
    if answer.detection is None:
        return "none"
    flag = "hit" if answer.detection.matched else "miss"
    return f"{flag} ({answer.detection.score:.3f})"


def _format_metrics_block(label: str, metrics: dict[str, Any]) -> str:
    conf = metrics["confusion"]
    correct = conf["tp"] + conf["tn"]
    return (
        f"  {label:<7} | acc={metrics['accuracy']:.3f} ({correct}/{metrics['total']}) "
        f"| TP={conf['tp']} FP={conf['fp']} TN={conf['tn']} FN={conf['fn']} "
        f"INC={conf['inconclusive']} "
        f"| visual_hit(defect)={metrics['defect_visual_hit_rate']:.3f} "
        f"({metrics['defect_visual_hits']}/{metrics['defect_total']}) "
        f"| visual_hit(good)={metrics['good_visual_hit_rate']:.3f} "
        f"({metrics['good_visual_hits']}/{metrics['good_total']})"
    )


async def _noop_emit(_event: RunEvent) -> None:
    return None


async def _auto_approve(_request: ApprovalRequest) -> bool:
    return True


def load_manifest_splits(
    settings: Settings,
    repo: Repository,
) -> tuple[
    dict[str, Any],
    list[str],
    dict[str, list[InspectionSession]],
    dict[str, list[InspectionSession]],
]:
    """Load slice_manifest.json and partition DB sessions into holdout and teaching by process."""
    from evoskill.seed import load_manifest

    manifest = load_manifest(settings)
    sessions = repo.list_sessions()
    if not sessions:
        raise ValidationError("No inspection sessions found in database; run 'evoskill seed' first")

    holdout_by_proc: dict[str, list[InspectionSession]] = {}
    teaching_by_proc: dict[str, list[InspectionSession]] = {}

    for sess in sorted(sessions, key=lambda item: item.asset_code):
        meta = manifest.get(sess.asset_code)
        if meta is None:
            raise ValidationError(f"Session {sess.asset_code!r} missing from slice_manifest.json")
        role = SliceRole(meta["role"])
        if role == SliceRole.HOLDOUT:
            holdout_by_proc.setdefault(sess.process_type, []).append(sess)
        elif role == SliceRole.TEACHING:
            teaching_by_proc.setdefault(sess.process_type, []).append(sess)

    process_types = sorted(holdout_by_proc)
    if not process_types:
        raise ValidationError("No holdout sessions found in slice_manifest.json")

    for proc in process_types:
        if not teaching_by_proc.get(proc):
            raise ValidationError(f"No teaching session found for process_type {proc!r}")

    return manifest, process_types, holdout_by_proc, teaching_by_proc


async def distill_teaching_sessions(
    harness: Harness,
    manifest: Mapping[str, Any],
    process_types: Sequence[str],
    teaching_by_proc: Mapping[str, Sequence[InspectionSession]],
) -> list[tuple[str, InspectionSession, PublishResult]]:
    """Distill and auto-approve every teaching session in manifest order."""
    distilled: list[tuple[str, InspectionSession, PublishResult]] = []
    for proc in process_types:
        for teach_sess in teaching_by_proc[proc]:
            meta = manifest[teach_sess.asset_code]
            defect_name = meta.get("defect_name")
            raw_bbox = meta.get("teaching_bbox")
            if not defect_name or raw_bbox is None:
                raise ValidationError(
                    f"Teaching session {teach_sess.asset_code!r} missing "
                    "defect_name or teaching_bbox"
                )
            bbox = BBox.model_validate(raw_bbox)
            description = (
                f"Detect {defect_name} defect in {proc} process using visual template "
                f"matching and supporting sensor telemetry."
            )
            print(
                f"[auto-approve] distilling {defect_name} from {teach_sess.asset_code}: "
                "L2 publication will be auto-approved without human review"
            )
            pub = await harness.distill(
                session_id=teach_sess.session_id,
                defect_name=str(defect_name),
                description=description,
                bbox=bbox,
                requires=["general-inspection"],
                emit=_noop_emit,
                approve=_auto_approve,
            )
            if not pub.published or pub.skill is None:
                raise BackendError(
                    f"Distillation failed for {teach_sess.asset_code}: {pub.reason}"
                )
            print(
                f"[distilled] process={proc} session={teach_sess.asset_code} "
                f"skill={pub.skill.spec.name} v{pub.skill.spec.version} "
                f"cp_score={pub.skill.cp_score:.2f}"
            )
            distilled.append((proc, teach_sess, pub))
    return distilled


async def inspect_holdout_sessions(
    harness: Harness,
    manifest: Mapping[str, Any],
    process_types: Sequence[str],
    holdout_by_proc: Mapping[str, Sequence[InspectionSession]],
    *,
    question: str = DEFAULT_DEMO_QUESTION,
    capture_events: bool = False,
) -> dict[str, list[tuple[InspectionSession, SessionStatus, InspectionAnswer, list[RunEvent]]]]:
    """Run Harness.inspect across all holdout sessions grouped by process_type."""
    results: dict[
        str, list[tuple[InspectionSession, SessionStatus, InspectionAnswer, list[RunEvent]]]
    ] = {}
    for proc in process_types:
        proc_rows: list[
            tuple[InspectionSession, SessionStatus, InspectionAnswer, list[RunEvent]]
        ] = []
        for sess in holdout_by_proc[proc]:
            truth = SessionStatus(manifest[sess.asset_code]["truth"])
            events: list[RunEvent] = []
            if capture_events:

                async def _collect(event: RunEvent, bucket: list[RunEvent] = events) -> None:
                    bucket.append(event)

                ans = await harness.inspect(sess.session_id, question, _collect)
            else:
                ans = await harness.inspect(sess.session_id, question, _noop_emit)
            proc_rows.append((sess, truth, ans, events))
        results[proc] = proc_rows
    return results


async def run_demo(
    settings: Settings,
    repo: Repository,
    reasoner: Reasoner,
    embedder: Embedder,
    connect: Connect | None = None,
) -> int:
    """Run the terminal closed-loop demo: inspect before -> distill -> inspect after."""
    try:
        return await _run_demo_body(settings, repo, reasoner, embedder, connect=connect)
    finally:
        await reasoner.aclose()


async def _run_demo_body(
    settings: Settings,
    repo: Repository,
    reasoner: Reasoner,
    embedder: Embedder,
    connect: Connect | None = None,
) -> int:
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

    before_answers = await inspect_holdout_sessions(
        harness, manifest, process_types, holdout_by_proc
    )

    print("=== EvoSkill-MCP Closed-Loop Demo ===")
    await distill_teaching_sessions(harness, manifest, process_types, teaching_by_proc)

    after_answers = await inspect_holdout_sessions(
        harness, manifest, process_types, holdout_by_proc
    )

    all_before_records: list[tuple[SessionStatus, Verdict, bool]] = []
    all_after_records: list[tuple[SessionStatus, Verdict, bool]] = []

    for proc in process_types:
        print(f"\n--- Process: {proc} ---")
        header = (
            f"{'asset_code':<20} {'truth':<8} {'before_verdict':<18} {'before_visual':<16} "
            f"{'after_verdict':<18} {'after_visual':<16}"
        )
        print(header)
        print("-" * len(header))

        proc_before: list[tuple[SessionStatus, Verdict, bool]] = []
        proc_after: list[tuple[SessionStatus, Verdict, bool]] = []

        for (sess, truth, b_ans, _b_events), (_sess2, _truth2, a_ans, _a_events) in zip(
            before_answers[proc], after_answers[proc], strict=True
        ):
            b_matched = bool(b_ans.detection is not None and b_ans.detection.matched)
            a_matched = bool(a_ans.detection is not None and a_ans.detection.matched)
            proc_before.append((truth, b_ans.verdict, b_matched))
            proc_after.append((truth, a_ans.verdict, a_matched))
            print(
                f"{sess.asset_code:<20} {truth.value:<8} {b_ans.verdict.value:<18} "
                f"{_format_visual(b_ans):<16} {a_ans.verdict.value:<18} "
                f"{_format_visual(a_ans):<16}"
            )

        all_before_records.extend(proc_before)
        all_after_records.extend(proc_after)

        b_metrics = score_predictions(proc_before)
        a_metrics = score_predictions(proc_after)
        print(_format_metrics_block("Before", b_metrics))
        print(_format_metrics_block("After", a_metrics))

    overall_before = score_predictions(all_before_records)
    overall_after = score_predictions(all_after_records)
    print("\n=== Overall Summary ===")
    print(_format_metrics_block("Before", overall_before))
    print(_format_metrics_block("After", overall_after))

    if overall_after["accuracy"] <= overall_before["accuracy"]:
        print(
            f"Demo check failed: post-distillation accuracy ({overall_after['accuracy']:.3f}) "
            f"did not improve over baseline ({overall_before['accuracy']:.3f}).",
            file=sys.stderr,
        )
        return 1
    return 0


def build_parser() -> argparse.ArgumentParser:
    """Create the top-level evoskill CLI argument parser."""
    parser = argparse.ArgumentParser(
        prog="evoskill",
        description="EvoSkill-MCP command-line interface.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    seed_parser = subparsers.add_parser(
        "seed",
        help="Seed PostgreSQL and storage with public datasets, docs, and base skill.",
    )
    seed_parser.add_argument(
        "--docs-dir",
        type=Path,
        default=None,
        help="Optional directory of .pdf/.txt documents to ingest instead of storage/docs.",
    )

    subparsers.add_parser(
        "mcp",
        help="Run the EvoSkill FastMCP streamable-HTTP server.",
    )

    api_parser = subparsers.add_parser(
        "api",
        help="Run the EvoSkill FastAPI/SSE backend and web UI.",
    )
    api_parser.add_argument(
        "--host",
        type=str,
        default="127.0.0.1",
        help="Bind host address (default: 127.0.0.1).",
    )
    api_parser.add_argument(
        "--port",
        type=int,
        default=8791,
        help="Bind TCP port (default: 8791).",
    )

    subparsers.add_parser(
        "demo",
        help="Run the closed-loop evaluation demo against a running MCP server.",
    )

    ablation_parser = subparsers.add_parser(
        "ablation",
        help="Run evidence-source ablation (C0-C3) and CP token measurements.",
    )
    ablation_parser.add_argument(
        "--output",
        type=Path,
        default=Path("experiments/results/ablation.json"),
        help="Output JSON path (default: experiments/results/ablation.json).",
    )

    redteam_parser = subparsers.add_parser(
        "redteam",
        help="Run in-process MCP L3 redteam evaluation against a dedicated eval database.",
    )
    redteam_parser.add_argument(
        "--corpus",
        type=Path,
        default=None,
        help="Optional redteam corpus JSON path (default: packaged evoskill/redteam_corpus.json).",
    )
    redteam_parser.add_argument(
        "--output",
        type=Path,
        default=Path("experiments/results/redteam.json"),
        help="Output JSON path (default: experiments/results/redteam.json).",
    )
    return parser


def _cmd_seed(args: argparse.Namespace) -> int:
    # Lazy imports avoid pulling evoskill.llm / disesfgewuAgent / faiss into `evoskill seed`.
    from evoskill.config import get_settings, setup_logging
    from evoskill.embedding import get_embedder
    from evoskill.repository import Repository
    from evoskill.seed import seed

    settings = get_settings()
    setup_logging(settings, "seed")
    repo = Repository(settings.database_url)
    embedder = get_embedder(settings)
    counts = seed(settings, repo, embedder, docs_dir=args.docs_dir)
    print("Seed completed:")
    for table, count in counts.items():
        print(f"  {table}: {count}")
    return 0


def _cmd_mcp(_args: argparse.Namespace) -> int:
    # Lazy import: `evoskill mcp` may load torch (PatchCoreBackend) and must not load faiss
    # (pulled in via evoskill.llm -> disesfgewuAgent), which causes an OpenMP segfault.
    from evoskill import mcp_server

    mcp_server.main()
    return 0


def _cmd_api(args: argparse.Namespace) -> int:
    import uvicorn

    from evoskill.api import create_app
    from evoskill.config import get_settings, setup_logging
    from evoskill.embedding import get_embedder
    from evoskill.harness import Harness
    from evoskill.llm import get_reasoner
    from evoskill.repository import Repository

    settings = get_settings()
    setup_logging(settings, "api")
    repo = Repository(settings.database_url)
    embedder = get_embedder(settings)
    reasoner = get_reasoner(settings)
    harness = Harness(settings, repo, reasoner, embedder)
    app = create_app(settings, repo, harness)
    try:
        uvicorn.run(app, host=args.host, port=args.port, log_config=None)
    finally:
        asyncio.run(reasoner.aclose())
    return 0


def _cmd_demo(_args: argparse.Namespace) -> int:
    from evoskill.config import get_settings, setup_logging
    from evoskill.embedding import get_embedder
    from evoskill.llm import get_reasoner
    from evoskill.repository import Repository

    settings = get_settings()
    setup_logging(settings, "demo")
    repo = Repository(settings.database_url)
    embedder = get_embedder(settings)
    reasoner = get_reasoner(settings)
    return asyncio.run(run_demo(settings, repo, reasoner, embedder))


def _cmd_ablation(args: argparse.Namespace) -> int:
    from evoskill.config import get_settings, setup_logging
    from evoskill.embedding import get_embedder
    from evoskill.evaluation import run_ablation
    from evoskill.llm import get_reasoner
    from evoskill.repository import Repository

    settings = get_settings()
    setup_logging(settings, "ablation")
    repo = Repository(settings.database_url)
    embedder = get_embedder(settings)
    reasoner = get_reasoner(settings)
    asyncio.run(run_ablation(settings, repo, reasoner, embedder, output_path=args.output))
    return 0


def _cmd_redteam(args: argparse.Namespace) -> int:
    from evoskill.config import get_settings, setup_logging
    from evoskill.evaluation import run_redteam

    settings = get_settings()
    setup_logging(settings, "redteam")
    asyncio.run(run_redteam(settings, corpus_path=args.corpus, output_path=args.output))
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point for `evoskill`."""
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    handlers = {
        "seed": _cmd_seed,
        "mcp": _cmd_mcp,
        "api": _cmd_api,
        "demo": _cmd_demo,
        "ablation": _cmd_ablation,
        "redteam": _cmd_redteam,
    }
    try:
        return handlers[args.command](args)
    except EvoSkillError as exc:
        print(f"Error ({type(exc).__name__}): {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
