"""Benchmark runners built on the shared Benchmark template."""

from __future__ import annotations

from src.services.datasets.base import sha256_file
from src.services.evaluation.benchmarks.base import (
    DEFAULT_DATASETS_DIR,
    DEFAULT_RESULTS_DIR,
    MVTEC_LOCO_FULL_SUBDIR,
    AsyncBenchmark,
    Benchmark,
    compute_auroc,
    dedupe_by_content,
    deterministic_seed,
    loco_catalog,
    select_patchcore_references,
    verify_auroc_self_check,
    write_benchmark_json,
)

__all__ = [
    "DEFAULT_DATASETS_DIR",
    "DEFAULT_RESULTS_DIR",
    "MVTEC_LOCO_FULL_SUBDIR",
    "AsyncBenchmark",
    "Benchmark",
    "compute_auroc",
    "dedupe_by_content",
    "deterministic_seed",
    "loco_catalog",
    "select_patchcore_references",
    "sha256_file",
    "verify_auroc_self_check",
    "write_benchmark_json",
]
