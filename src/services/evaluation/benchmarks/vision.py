"""Benchmark few-shot visual anomaly detection backends on public datasets."""

from __future__ import annotations

import argparse
import logging
import time
from collections.abc import Callable, Sequence
from dataclasses import asdict
from pathlib import Path
from typing import Any

from src.core.errors import ValidationError
from src.services.evaluation.benchmarks.base import (
    DEFAULT_DATASETS_DIR,
    DEFAULT_RESULTS_DIR,
    Benchmark,
    compute_auroc,
    verify_auroc_self_check,
)
from src.services.evaluation.benchmarks.vision_datasets import (
    SPLIT_SEED,
    DatasetSlice,
    load_all_slices,
    load_tl_caxton_slices,
)
from src.services.evaluation.benchmarks.vision_dinov2 import (
    ContrastiveDefectGoodMethod,
    DinoV2PatchKNNMethod,
    _SharedDinoV2Extractor,
)
from src.services.evaluation.benchmarks.vision_methods import (
    ALL_METHODS,
    IMAGENET_MEAN,
    IMAGENET_STD,
    NEURAL_INPUT_SIZE,
    TOP_PATCH_FRACTION,
    BenchmarkRow,
    PatchCoreWRN50Method,
    TemplateMatchMethod,
    VisionMethod,
)
from src.services.seeding._io import DEFAULT_HTTP_TIMEOUT
from src.services.vision.dinov2 import DINOV2_MODEL_ID

logger = logging.getLogger(__name__)

DEFAULT_SEEDS: tuple[int, ...] = (42, 43, 44, 45, 46)
DEFAULT_KS: tuple[int, ...] = (1, 4, 8, 16)
DEFAULT_OUTPUT_PATH = DEFAULT_RESULTS_DIR / "vision_backends.json"

ALL_SLICES: tuple[str, ...] = (
    "tl_caxton_over_all",
    "tl_caxton_over_150",
    "mvtec_loco_splicing_logical",
    "mvtec_loco_splicing_structural",
    "mvtec_loco_pushpins_structural",
)


def build_methods(method_names: Sequence[str], device: str) -> list[VisionMethod]:
    """Factory instantiating requested methods with shared DINOv2 extractor where applicable."""
    shared_dino = _SharedDinoV2Extractor(device=device)
    registry: dict[str, Callable[[], VisionMethod]] = {
        "template_match": lambda: TemplateMatchMethod(device=device),
        "patchcore_wrn50": lambda: PatchCoreWRN50Method(device=device),
        "dinov2_patch_knn": lambda: DinoV2PatchKNNMethod(shared_dino),
        "contrastive_dinov2": lambda: ContrastiveDefectGoodMethod(shared_dino),
    }
    methods: list[VisionMethod] = []
    for name in method_names:
        factory = registry.get(name)
        if factory is None:
            raise ValueError(f"Unknown method: {name!r}. Valid choices: {', '.join(ALL_METHODS)}")
        methods.append(factory())
    return methods


def _format_table(rows: Sequence[BenchmarkRow]) -> str:
    header = (
        f"{'Slice':<31} | {'Method':<18} | {'k':>2} | "
        f"{'AUROC mean±std':<15} | {'Good':>4} | {'Anom':>4} | {'Sec/img':>7} | {'Status/Note'}"
    )
    lines = [header, "-" * len(header)]
    for r in rows:
        auroc_str = (
            f"{r.auroc_mean:.4f} ± {r.auroc_std:.4f}"
            if r.auroc_mean is not None and r.auroc_std is not None
            else "N/A"
        )
        sec_str = f"{r.sec_per_image:.4f}" if r.sec_per_image is not None else "N/A"
        status_note = r.status if not r.note else f"{r.status}: {r.note}"
        lines.append(
            f"{r.slice:<31} | {r.method:<18} | {r.k:>2} | "
            f"{auroc_str:<15} | {r.n_good:>4} | {r.n_anomalous:>4} | {sec_str:>7} | {status_note}"
        )
    return "\n".join(lines)


class VisionBenchmark(Benchmark[dict[str, DatasetSlice], list[BenchmarkRow]]):
    """Template-method benchmark evaluating visual anomaly backends across slices."""

    def __init__(
        self,
        *,
        slices: Sequence[str] = ALL_SLICES,
        methods: Sequence[str] = ALL_METHODS,
        ks: Sequence[int] = DEFAULT_KS,
        seeds: Sequence[int] = DEFAULT_SEEDS,
        device: str = "cpu",
        datasets_dir: Path = DEFAULT_DATASETS_DIR,
        output: Path | None = DEFAULT_OUTPUT_PATH,
        allow_download: bool = True,
        http_timeout: float = DEFAULT_HTTP_TIMEOUT,
    ) -> None:
        self._slice_names = tuple(slices)
        self._method_names = tuple(methods)
        self._ks = tuple(ks)
        self._seeds = tuple(seeds)
        self._device = device
        self._datasets_dir = Path(datasets_dir)
        self._output = output
        self._allow_download = allow_download
        self._http_timeout = http_timeout
        self._table_text = ""

    @property
    def output_path(self) -> Path | None:
        return self._output

    def load(self) -> dict[str, DatasetSlice]:
        return load_all_slices(
            self._datasets_dir,
            self._slice_names,
            allow_download=self._allow_download,
            timeout=self._http_timeout,
        )

    def score(self, loaded: dict[str, DatasetSlice]) -> list[BenchmarkRow]:
        methods = build_methods(self._method_names, device=self._device)
        all_rows: list[BenchmarkRow] = []
        for slice_name in self._slice_names:
            ds = loaded[slice_name]
            logger.info(
                "Evaluating slice %s (test_good=%d, test_anomalous=%d, ref_pool=%d, ex_pool=%d)",
                ds.name,
                len(ds.test_good),
                len(ds.test_anomalous),
                len(ds.good_ref_pool),
                len(ds.defect_exemplar_pool),
            )
            for method in methods:
                t_m0 = time.perf_counter()
                all_rows.extend(method.evaluate_slice(ds, self._ks, self._seeds))
                logger.info(
                    "  Finished %s on %s in %.2fs", method.name, ds.name, time.perf_counter() - t_m0
                )
        return all_rows

    def report(self, payload: dict[str, Any]) -> None:
        print("\n" + self._table_text + "\n")
        print(
            f"Total elapsed time: {payload['metadata']['total_wall_sec']:.2f}s "
            f"(device={self._device}, seeds={list(self._seeds)})"
        )

    def aggregate(
        self,
        loaded: dict[str, DatasetSlice],
        scored: list[BenchmarkRow],
        elapsed_sec: float,
    ) -> dict[str, Any]:
        self._table_text = _format_table(scored)
        return {
            "metadata": {
                "device": self._device,
                "seeds": list(self._seeds),
                "ks": list(self._ks),
                "slices": list(self._slice_names),
                "methods": list(self._method_names),
                "split_seed": SPLIT_SEED,
                "neural_input_size": NEURAL_INPUT_SIZE,
                "dinov2_model_id": DINOV2_MODEL_ID,
                "patchcore_backbone": "wide_resnet50_2 (IMAGENET1K_V1, layer2+layer3 AvgPool3x3)",
                "implementation_choice": (
                    "Direct PyTorch/torchvision/transformers implementation (chosen over anomalib "
                    "for minimal dependency footprint, exact deterministic control over k-shot "
                    "memory banks, and clean CPU latency measurement)."
                ),
                "total_wall_sec": round(elapsed_sec, 3),
                "slice_details": {
                    name: {
                        "description": loaded[name].description,
                        "good_ref_pool_size": len(loaded[name].good_ref_pool),
                        "defect_exemplar_pool_size": len(loaded[name].defect_exemplar_pool),
                        "n_good": len(loaded[name].test_good),
                        "n_anomalous": len(loaded[name].test_anomalous),
                        "notes": loaded[name].notes,
                    }
                    for name in self._slice_names
                },
            },
            "results": [
                {**asdict(r), "seed_aurocs": list(r.seed_aurocs)} for r in scored
            ],
        }


def configure_parser(parser: argparse.ArgumentParser) -> None:
    """Attach vision-benchmark arguments to an argparse parser."""
    parser.add_argument("--slices", nargs="+", choices=ALL_SLICES, default=list(ALL_SLICES))
    parser.add_argument("--methods", nargs="+", choices=ALL_METHODS, default=list(ALL_METHODS))
    parser.add_argument("--ks", nargs="+", type=int, default=list(DEFAULT_KS))
    parser.add_argument("--seeds", nargs="+", type=int, default=list(DEFAULT_SEEDS))
    parser.add_argument("--device", choices=("cpu", "mps"), default="cpu")
    parser.add_argument("--datasets-dir", type=Path, default=DEFAULT_DATASETS_DIR)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT_PATH)
    parser.add_argument("--http-timeout", type=float, default=DEFAULT_HTTP_TIMEOUT)
    parser.add_argument("--download-only", action="store_true")
    parser.add_argument("--no-download", action="store_true")
    parser.add_argument("--self-check-only", action="store_true")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Benchmark few-shot visual anomaly detection backends on public datasets."
    )
    configure_parser(parser)
    return parser


def run_cli(args: argparse.Namespace) -> int:
    """Execute vision benchmark from parsed CLI arguments."""
    verify_auroc_self_check()
    logger.info("AUROC self-check passed (perfect=1.0, reversed=0.0, constant=0.5, ties=0.875).")
    if args.self_check_only:
        return 0
    if any(k <= 0 for k in args.ks):
        raise ValidationError("--ks values must all be positive integers")
    if len(args.seeds) < 1:
        raise ValidationError("--seeds must contain at least one seed")

    bench = VisionBenchmark(
        slices=args.slices,
        methods=args.methods,
        ks=args.ks,
        seeds=args.seeds,
        device=args.device,
        datasets_dir=args.datasets_dir,
        output=args.output,
        allow_download=not args.no_download,
        http_timeout=args.http_timeout,
    )
    if args.download_only:
        loaded = bench.load()
        for name in args.slices:
            ds = loaded[name]
            logger.info(
                "Cached slice %-31s | ref_pool=%d | ex_pool=%d | test_good=%d | test_anom=%d",
                ds.name,
                len(ds.good_ref_pool),
                len(ds.defect_exemplar_pool),
                len(ds.test_good),
                len(ds.test_anomalous),
            )
        return 0

    bench.run()
    logger.info("Wrote benchmark results to %s", args.output)
    return 0


__all__ = [
    "ALL_METHODS",
    "ALL_SLICES",
    "DEFAULT_KS",
    "DEFAULT_OUTPUT_PATH",
    "DEFAULT_SEEDS",
    "DINOV2_MODEL_ID",
    "IMAGENET_MEAN",
    "IMAGENET_STD",
    "NEURAL_INPUT_SIZE",
    "TOP_PATCH_FRACTION",
    "BenchmarkRow",
    "ContrastiveDefectGoodMethod",
    "DatasetSlice",
    "DinoV2PatchKNNMethod",
    "PatchCoreWRN50Method",
    "TemplateMatchMethod",
    "VisionBenchmark",
    "VisionMethod",
    "build_methods",
    "build_parser",
    "compute_auroc",
    "configure_parser",
    "load_all_slices",
    "load_tl_caxton_slices",
    "run_cli",
    "verify_auroc_self_check",
]
