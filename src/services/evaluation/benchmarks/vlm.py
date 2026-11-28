"""Evaluate VLM inspection configs (V1/V2/V3) vs PatchCore on MVTec LOCO."""

from __future__ import annotations

import argparse
import asyncio
import logging
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from src.core.errors import BackendError, ValidationError
from src.schemas.common import AnomalyKind, SampleLabel
from src.schemas.dataset import SampleRecord
from src.services.evaluation.benchmarks.base import AsyncBenchmark, verify_auroc_self_check
from src.services.evaluation.benchmarks.vlm_clients import (
    AgyCliVlmClient,
    CallableVlmClient,
    VlmCallable,
    VlmClient,
    _fmt_opt_float,
    build_agy_router_config,
    build_patchcore_baseline_records,
    compute_metrics,
    evaluate_vlm_sample,
    format_summary_table,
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
    sample_category_split,
    validate_split_disjointness,
)
from src.services.llm.vlm_response import (
    JSON_FORMAT_INSTRUCTION,
    RETRY_FORMAT_SUFFIX,
    parse_vlm_response,
)
from src.services.vision.base import VisionBackend
from src.services.vision.patchcore import PatchCoreBackend

logger = logging.getLogger(__name__)


def _serialize_sample(split: CategorySplit, item: SampleRecord) -> dict[str, Any]:
    return {
        "sample_id": item.sample_id,
        "image_path": str(split.image_path(item).resolve()),
        "is_anomalous": item.label is SampleLabel.DEFECT,
    }


def _serialize_record(rec: SampleEvalRecord) -> dict[str, Any]:
    data = asdict(rec)
    data["anomaly_kind"] = rec.anomaly_kind.value
    data["call_durations_sec"] = list(rec.call_durations_sec)
    data["raw_responses"] = list(rec.raw_responses)
    return data


@dataclass(frozen=True)
class _VlmScoreOutcome:
    summaries: list[MetricsSummary]
    results_by_category: dict[str, dict[str, list[dict[str, Any]]]]
    patchcore_baseline_status: dict[str, dict[str, str]]
    patchcore_notes: dict[str, str]


class VlmBenchmark(AsyncBenchmark[list[CategorySplit], _VlmScoreOutcome]):
    """Async Template Method benchmark comparing V1/V2/V3 VLM configs vs PatchCore."""

    def __init__(
        self,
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
    ) -> None:
        self._categories = tuple(categories)
        self._n_per_class = n_per_class
        self._configs = tuple(configs)
        self._model_name = model_name
        self._seed = seed
        self._output_path = output_path
        self._datasets_root = Path(datasets_root)
        self._providers_config_path = Path(providers_config_path)
        self._tmp_dir = Path(tmp_dir)
        self._vlm_client = vlm_client
        self._patchcore_backend = patchcore_backend

    @property
    def output_path(self) -> Path | None:
        return self._output_path

    def load(self) -> list[CategorySplit]:
        splits = [
            sample_category_split(
                self._datasets_root,
                cat,
                n_per_class=self._n_per_class,
                seed=self._seed,
            )
            for cat in self._categories
        ]
        for split in splits:
            for warn in split.warnings:
                logger.warning("%s", warn)
        return splits

    def _resolve_patchcore_backend(self, needs_v3: bool) -> tuple[VisionBackend | None, str | None]:
        """Injected or freshly built PatchCore backend, or (None, reason) when V3 can skip it."""
        if self._patchcore_backend is not None:
            return self._patchcore_backend, None
        try:
            return PatchCoreBackend(), None
        except BackendError as exc:
            if needs_v3:
                raise
            logger.warning(
                "PatchCore standalone baseline skipped (not required for %s): %s",
                [c.value for c in self._configs],
                exc,
            )
            return None, str(exc)

    def _score_patchcore_split(
        self,
        split: CategorySplit,
        backend: VisionBackend,
        *,
        save_crops: bool,
    ) -> tuple[dict[str, PatchCoreObservation], MetricsSummary, list[SampleEvalRecord]]:
        """PatchCore observations, baseline summary and records for one split."""
        pc_observations = run_patchcore_for_split(
            split,
            backend,
            tmp_dir=self._tmp_dir,
            save_crops=save_crops,
        )
        pc_records = build_patchcore_baseline_records(
            split,
            pc_observations,
            threshold=PATCHCORE_THRESHOLD,
        )
        pc_summary = compute_metrics(split.category, "PatchCore", pc_records)
        logger.info(
            "%s [PatchCore t=%.1f] acc=%.4f auroc=%s tp/fp/tn/fn=%d/%d/%d/%d",
            split.category,
            PATCHCORE_THRESHOLD,
            pc_summary.accuracy,
            _fmt_opt_float(pc_summary.auroc),
            pc_summary.tp,
            pc_summary.fp,
            pc_summary.tn,
            pc_summary.fn,
        )
        return pc_observations, pc_summary, pc_records

    def _resolve_vlm_client(self) -> VlmClient:
        if self._vlm_client is None:
            return AgyCliVlmClient(
                self._model_name,
                providers_config_path=self._providers_config_path,
            )
        if callable(self._vlm_client):
            return CallableVlmClient(self._vlm_client)
        return self._vlm_client

    async def _score_vlm_config(
        self,
        split: CategorySplit,
        cfg: EvalConfigName,
        client: VlmClient,
        pc_observations: dict[str, PatchCoreObservation] | None,
    ) -> list[SampleEvalRecord]:
        """Evaluate every test sample of one split under one VLM config."""
        strategy = CONFIG_STRATEGIES[cfg]
        cfg_records: list[SampleEvalRecord] = []
        for item, kind in split.test_samples:
            obs = (
                pc_observations[item.sample_id]
                if strategy.requires_patchcore and pc_observations is not None
                else None
            )
            rec = await evaluate_vlm_sample(
                item,
                kind,
                split,
                strategy,
                client,
                patchcore_obs=obs,
            )
            cfg_records.append(rec)
            logger.info(
                "%s [%s] %s (%s) -> defect=%s conf=%s unparsed=%s (%.2fs)",
                split.category,
                cfg.value,
                item.sample_id,
                kind.value,
                rec.predicted_defect,
                rec.confidence,
                rec.unparsed,
                sum(rec.call_durations_sec),
            )
        return cfg_records

    async def score(self, loaded: list[CategorySplit]) -> _VlmScoreOutcome:
        needs_v3 = EvalConfigName.V3 in self._configs
        resolved_pc_backend, patchcore_unavailable_reason = self._resolve_patchcore_backend(
            needs_v3
        )

        summaries: list[MetricsSummary] = []
        results_by_category: dict[str, dict[str, list[dict[str, Any]]]] = {
            split.category: {} for split in loaded
        }
        patchcore_baseline_status: dict[str, dict[str, str]] = {}
        patchcore_notes: dict[str, str] = {}
        pc_obs_by_category: dict[str, dict[str, PatchCoreObservation]] = {}

        # Phase 1: Run PatchCore across all splits before initializing CliLlmRouter
        # (prevents native dylib load-order conflicts between PyTorch and CLI router deps).
        for split in loaded:
            if resolved_pc_backend is None:
                reason = patchcore_unavailable_reason or "PatchCore backend unavailable"
                patchcore_baseline_status[split.category] = {
                    "status": "unavailable",
                    "reason": reason,
                }
                patchcore_notes[split.category] = reason
                continue
            pc_observations, pc_summary, pc_records = self._score_patchcore_split(
                split, resolved_pc_backend, save_crops=needs_v3
            )
            pc_obs_by_category[split.category] = pc_observations
            summaries.append(pc_summary)
            results_by_category[split.category]["PatchCore"] = [
                _serialize_record(r) for r in pc_records
            ]
            patchcore_baseline_status[split.category] = {"status": "ok"}

        owns_vlm_client = self._vlm_client is None
        client = self._resolve_vlm_client()

        # Phase 2: Run VLM configurations across all splits.
        try:
            for split in loaded:
                pc_observations = pc_obs_by_category.get(split.category)
                for cfg in self._configs:
                    cfg_records = await self._score_vlm_config(
                        split, cfg, client, pc_observations
                    )
                    summaries.append(compute_metrics(split.category, cfg.value, cfg_records))
                    results_by_category[split.category][cfg.value] = [
                        _serialize_record(r) for r in cfg_records
                    ]
        finally:
            if owns_vlm_client:
                await client.aclose()

        return _VlmScoreOutcome(
            summaries=summaries,
            results_by_category=results_by_category,
            patchcore_baseline_status=patchcore_baseline_status,
            patchcore_notes=patchcore_notes,
        )

    def report(self, payload: dict[str, Any]) -> None:
        print(payload["table"])

    def aggregate(
        self,
        loaded: list[CategorySplit],
        scored: _VlmScoreOutcome,
        elapsed_sec: float,
    ) -> dict[str, Any]:
        table_text = format_summary_table(
            scored.summaries,
            patchcore_notes=scored.patchcore_notes or None,
        )
        return {
            "metadata": {
                "experiment": "WO-020_M12a_mvtec_loco_vlm_eval",
                "timestamp_utc": datetime.now(UTC).isoformat(),
                "model": self._model_name,
                "seed": self._seed,
                "n_per_class": self._n_per_class,
                "categories": list(self._categories),
                "configs": [c.value for c in self._configs],
                "patchcore_num_references": PATCHCORE_NUM_REFERENCES,
                "patchcore_threshold": PATCHCORE_THRESHOLD,
                "auroc_self_check": "passed",
                "unparsed_handling": (
                    "Retried once; remaining unparsed samples are kept (never dropped), "
                    "counted as incorrect (FP for good, FN for anomalous), and assigned "
                    f"neutral anomaly score {UNPARSED_AUROC_SCORE} for AUROC."
                ),
                "checklists": {cat: CATEGORY_CHECKLISTS[cat] for cat in self._categories},
                "total_wall_sec": round(elapsed_sec, 3),
            },
            "splits": {
                split.category: {
                    "good_exemplar": _serialize_sample(split, split.good_exemplar),
                    "patchcore_references": [
                        _serialize_sample(split, r) for r in split.patchcore_references
                    ],
                    "test_good": [_serialize_sample(split, x) for x in split.test_good],
                    "test_logical": [_serialize_sample(split, x) for x in split.test_logical],
                    "test_structural": [
                        _serialize_sample(split, x) for x in split.test_structural
                    ],
                    "warnings": list(split.warnings),
                }
                for split in loaded
            },
            "patchcore_baseline_status": scored.patchcore_baseline_status,
            "summary": [asdict(s) for s in scored.summaries],
            "table": table_text,
            "results": scored.results_by_category,
        }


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
