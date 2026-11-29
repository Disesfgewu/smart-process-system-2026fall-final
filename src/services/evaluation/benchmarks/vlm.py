"""Evaluate VLM inspection configs (V1/V2/V3) vs PatchCore on MVTec LOCO."""

from __future__ import annotations

import argparse
import asyncio
import logging
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from src.core.errors import ValidationError
from src.schemas.common import AnomalyKind
from src.services.evaluation.benchmarks.base import verify_auroc_self_check
from src.services.evaluation.benchmarks.vlm_benchmark import VlmBenchmark
from src.services.evaluation.benchmarks.vlm_clients import (
    AgyCliVlmClient,
    CallableVlmClient,
    VlmCallable,
    VlmClient,
    build_agy_router_config,
    compute_metrics,
    evaluate_vlm_sample,
    format_summary_table,
)
from src.services.evaluation.benchmarks.vlm_patchcore import (
    build_patchcore_baseline_records,
    prepare_v3_crop,
    run_patchcore_for_split,
)
from src.services.evaluation.benchmarks.vlm_prompts import (
    AGY_PRINT_TIMEOUT,
    CATEGORY_CHECKLISTS,
    CONFIG_STRATEGIES,
    DEFAULT_CATEGORIES,
    DEFAULT_CLI_TIMEOUT,
    DEFAULT_CONFIGS,
    DEFAULT_MODEL,
    DEFAULT_MVTEC_LOCO_DIR,
    DEFAULT_N_PER_CLASS,
    DEFAULT_OUTPUT_PATH,
    DEFAULT_PROVIDERS_CONFIG_PATH,
    DEFAULT_SEED,
    DEFAULT_TMP_DIR,
    PATCHCORE_NUM_REFERENCES,
    PATCHCORE_THRESHOLD,
    UNPARSED_AUROC_SCORE,
    V3_CROP_MAX_SCALE,
    V3_CROP_TARGET_LONG_SIDE,
    CategorySplit,
    EvalConfigName,
    MetricsSummary,
    PatchCoreObservation,
    PatchCoreVlmStrategy,
    PromptStrategy,
    PureVlmStrategy,
    SampleEvalRecord,
    SkillChecklistVlmStrategy,
    render_dry_run,
)
from src.services.evaluation.benchmarks.vlm_sampling import (
    sample_category_split,
    validate_split_disjointness,
)
from src.services.llm.vlm_response import (
    JSON_FORMAT_INSTRUCTION,
    RETRY_FORMAT_SUFFIX,
    parse_vlm_response,
)
from src.services.vision.base import VisionBackend

logger = logging.getLogger(__name__)

async def run_evaluation(
    *,
    categories: Sequence[str] = DEFAULT_CATEGORIES,
    n_per_class: int = DEFAULT_N_PER_CLASS,
    configs: Sequence[EvalConfigName] = DEFAULT_CONFIGS,
    model_name: str = DEFAULT_MODEL,
    seed: int = DEFAULT_SEED,
    output_path: Path | None = DEFAULT_OUTPUT_PATH,
    datasets_root: Path = DEFAULT_MVTEC_LOCO_DIR,
    providers_config_path: Path = DEFAULT_PROVIDERS_CONFIG_PATH,
    tmp_dir: Path = DEFAULT_TMP_DIR,
    vlm_client: VlmClient | VlmCallable | None = None,
    patchcore_backend: VisionBackend | None = None,
) -> dict[str, Any]:
    """Execute the full MVTec LOCO VLM evaluation and optionally write JSON output."""
    bench = VlmBenchmark(
        categories=categories,
        n_per_class=n_per_class,
        configs=configs,
        model_name=model_name,
        seed=seed,
        output_path=output_path,
        datasets_root=datasets_root,
        providers_config_path=providers_config_path,
        tmp_dir=tmp_dir,
        vlm_client=vlm_client,
        patchcore_backend=patchcore_backend,
    )
    payload = await bench.arun()
    if output_path is not None:
        logger.info(
            "Wrote VLM evaluation results to %s (total %.2fs)",
            output_path,
            payload["metadata"]["total_wall_sec"],
        )
    return payload


def configure_parser(parser: argparse.ArgumentParser) -> None:
    """Attach VLM benchmark arguments to an argparse parser."""
    parser.add_argument(
        "--categories",
        nargs="+",
        choices=DEFAULT_CATEGORIES,
        default=list(DEFAULT_CATEGORIES),
        help="MVTec LOCO categories to evaluate (default: splicing_connectors pushpins).",
    )
    parser.add_argument(
        "--n-per-class",
        type=int,
        default=DEFAULT_N_PER_CLASS,
        help="Test images per class (good vs anomalous, anomalies split 50/50; default: 10).",
    )
    parser.add_argument(
        "--configs",
        nargs="+",
        choices=[c.value for c in DEFAULT_CONFIGS],
        default=[c.value for c in DEFAULT_CONFIGS],
        help="VLM configurations to run (default: V1 V2 V3).",
    )
    parser.add_argument(
        "--model",
        type=str,
        default=DEFAULT_MODEL,
        help=f"CLI model name passed to agy (default: {DEFAULT_MODEL}).",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=DEFAULT_SEED,
        help=f"Deterministic random seed for sampling (default: {DEFAULT_SEED}).",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT_PATH,
        help=f"Output JSON path (default: {DEFAULT_OUTPUT_PATH}).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print sampled files, references, checklists, and full prompts without model calls.",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Evaluate VLM configurations (V1 pure, V2 + checklist, V3 + PatchCore crop) "
            "and standalone PatchCore on MVTec LOCO."
        )
    )
    configure_parser(parser)
    return parser


def run_cli(args: argparse.Namespace) -> int:
    """Execute VLM benchmark (or dry-run) from parsed CLI arguments."""
    if args.n_per_class < 1:
        raise ValidationError("--n-per-class must be >= 1")

    selected_configs = tuple(EvalConfigName(c) for c in args.configs)

    if args.dry_run:
        verify_auroc_self_check()
        splits = [
            sample_category_split(
                DEFAULT_MVTEC_LOCO_DIR,
                cat,
                n_per_class=args.n_per_class,
                seed=args.seed,
            )
            for cat in args.categories
        ]
        print(
            render_dry_run(
                splits,
                selected_configs,
                model_name=args.model,
                seed=args.seed,
                n_per_class=args.n_per_class,
            )
        )
        return 0

    asyncio.run(
        run_evaluation(
            categories=args.categories,
            n_per_class=args.n_per_class,
            configs=selected_configs,
            model_name=args.model,
            seed=args.seed,
            output_path=args.output,
        )
    )
    return 0


__all__ = [
    "AGY_PRINT_TIMEOUT",
    "CATEGORY_CHECKLISTS",
    "CONFIG_STRATEGIES",
    "DEFAULT_CATEGORIES",
    "DEFAULT_CLI_TIMEOUT",
    "DEFAULT_CONFIGS",
    "DEFAULT_MODEL",
    "DEFAULT_PROVIDERS_CONFIG_PATH",
    "DEFAULT_MVTEC_LOCO_DIR",
    "DEFAULT_N_PER_CLASS",
    "DEFAULT_OUTPUT_PATH",
    "DEFAULT_SEED",
    "DEFAULT_TMP_DIR",
    "JSON_FORMAT_INSTRUCTION",
    "PATCHCORE_NUM_REFERENCES",
    "PATCHCORE_THRESHOLD",
    "RETRY_FORMAT_SUFFIX",
    "UNPARSED_AUROC_SCORE",
    "V3_CROP_MAX_SCALE",
    "V3_CROP_TARGET_LONG_SIDE",
    "AgyCliVlmClient",
    "AnomalyKind",
    "CallableVlmClient",
    "CategorySplit",
    "EvalConfigName",
    "MetricsSummary",
    "PatchCoreObservation",
    "PatchCoreVlmStrategy",
    "PromptStrategy",
    "PureVlmStrategy",
    "SampleEvalRecord",
    "SkillChecklistVlmStrategy",
    "VlmBenchmark",
    "VlmCallable",
    "VlmClient",
    "build_agy_router_config",
    "build_patchcore_baseline_records",
    "build_parser",
    "compute_metrics",
    "configure_parser",
    "evaluate_vlm_sample",
    "format_summary_table",
    "parse_vlm_response",
    "prepare_v3_crop",
    "render_dry_run",
    "run_cli",
    "run_evaluation",
    "run_patchcore_for_split",
    "sample_category_split",
    "validate_split_disjointness",
]
