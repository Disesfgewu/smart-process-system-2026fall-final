"""VLM client adapters, PatchCore crop runner, sample evaluation, and metrics."""

from __future__ import annotations

import inspect
import io
import json
import logging
import time
from collections.abc import Awaitable, Callable, Sequence
from pathlib import Path
from typing import Any, Protocol

import numpy as np
from PIL import Image

from src.core.config import write_atomic
from src.schemas.common import AnomalyKind, BBox, SampleLabel
from src.schemas.dataset import SampleRecord
from src.schemas.inspection import VisualCheckResult
from src.services.evaluation.benchmarks.base import compute_auroc, tally_predictions
from src.services.evaluation.benchmarks.vlm_prompts import (
    AGY_PRINT_TIMEOUT,
    DEFAULT_CLI_TIMEOUT,
    DEFAULT_MODELS_CONFIG_PATH,
    PATCHCORE_THRESHOLD,
    UNPARSED_AUROC_SCORE,
    V3_CROP_MAX_SCALE,
    V3_CROP_TARGET_LONG_SIDE,
    CategorySplit,
    MetricsSummary,
    PatchCoreObservation,
    PromptStrategy,
    SampleEvalRecord,
    _crop_filename,
)
from src.services.llm.vlm_response import RETRY_FORMAT_SUFFIX, parse_vlm_response
from src.services.vision.base import VisionBackend, crop

logger = logging.getLogger(__name__)


class VlmClient(Protocol):
    """Async interface for invoking a multimodal VLM on a text prompt containing image paths."""

    async def complete(self, prompt: str) -> str: ...

    async def aclose(self) -> None: ...


VlmCallable = Callable[[str], str | Awaitable[str]]


class CallableVlmClient:
    """Adapter turning any sync or async callable (prompt -> str) into a VlmClient."""

    def __init__(self, fn: VlmCallable) -> None:
        self._fn = fn

    async def complete(self, prompt: str) -> str:
        result = self._fn(prompt)
        if inspect.isawaitable(result):
            return str(await result)
        return str(result)

    async def aclose(self) -> None:
        return None


def _ensure_print_timeout(command: Sequence[str], print_timeout: str) -> list[str]:
    cmd = list(command)
    if not cmd or Path(cmd[0]).name != "agy" or "--print-timeout" in cmd:
        return cmd
    for flag in ("-p", "--print", "--prompt"):
        if flag in cmd:
            idx = cmd.index(flag)
            return [*cmd[:idx], "--print-timeout", print_timeout, *cmd[idx:]]
    return [*cmd, "--print-timeout", print_timeout]


def build_agy_router_config(
    models_config_path: Path,
    model_name: str,
    *,
    print_timeout: str = AGY_PRINT_TIMEOUT,
) -> list[dict[str, Any]]:
    """Build a single-model CliLlmRouter config derived from config/models.agy.json."""
    if not models_config_path.is_file():
        raise FileNotFoundError(f"Models config file not found: {models_config_path}")

    raw_entries = json.loads(models_config_path.read_text(encoding="utf-8"))
    if not isinstance(raw_entries, list) or not raw_entries:
        raise ValueError(f"Models config {models_config_path} must be a non-empty JSON list")

    selected: dict[str, Any] | None = None
    template_entry: dict[str, Any] | None = None
    for entry in raw_entries:
        if not isinstance(entry, dict):
            continue
        if entry.get("protocol") == "cli" and template_entry is None:
            template_entry = dict(entry)
        if entry.get("modelName") == model_name:
            selected = dict(entry)
            break

    if selected is None:
        if template_entry is None:
            raise ValueError(f"No CLI model template found in {models_config_path}")
        selected = dict(template_entry)
        selected["modelName"] = model_name

    if selected.get("protocol") != "cli":
        raise ValueError(
            f"Model {model_name!r} in {models_config_path} must use protocol='cli', "
            f"got {selected.get('protocol')!r}"
        )

    raw_cmd = selected.get("command")
    if not isinstance(raw_cmd, list) or not raw_cmd:
        raise ValueError(f"Model {model_name!r} is missing a valid command list")

    selected["command"] = _ensure_print_timeout(raw_cmd, print_timeout)
    selected["timeout"] = max(float(selected.get("timeout", DEFAULT_CLI_TIMEOUT)), 180.0)
    return [selected]


class AgyCliVlmClient:
    """VlmClient backed by src.services.llm.router.CliLlmRouter pinned to a single CLI model."""

    def __init__(
        self,
        model_name: str,
        *,
        models_config_path: Path = DEFAULT_MODELS_CONFIG_PATH,
        print_timeout: str = AGY_PRINT_TIMEOUT,
    ) -> None:
        # Lazy import avoids importing disesfgewuAgent native deps before PyTorch loads.
        from src.services.llm.router import CliLlmRouter

        self._model_name = model_name
        config_entries = build_agy_router_config(
            models_config_path,
            model_name,
            print_timeout=print_timeout,
        )
        self._router = CliLlmRouter(config_entries, default_timeout=DEFAULT_CLI_TIMEOUT)

    async def complete(self, prompt: str) -> str:
        response = await self._router.connect(prompt, modelName=self._model_name)
        return response if isinstance(response, str) else str(response)

    async def aclose(self) -> None:
        await self._router.close()


def prepare_v3_crop(
    query_path: Path,
    bbox: BBox,
    out_path: Path,
    *,
    target_long_side: int = V3_CROP_TARGET_LONG_SIDE,
    max_scale: float = V3_CROP_MAX_SCALE,
) -> Path:
    """Crop bbox via src.services.vision.base.crop and enlarge for close-up VLM inspection."""
    crop(query_path, bbox, out_path)
    with Image.open(out_path) as cropped_img:
        rgb = cropped_img.convert("RGB")
        long_side = max(rgb.width, rgb.height)
        if long_side < target_long_side and long_side > 0:
            scale = min(max_scale, target_long_side / float(long_side))
            if scale > 1.0:
                new_w = max(1, round(rgb.width * scale))
                new_h = max(1, round(rgb.height * scale))
                enlarged = rgb.resize((new_w, new_h), Image.Resampling.LANCZOS)
                buf = io.BytesIO()
                enlarged.save(buf, format="PNG")
                write_atomic(out_path, buf.getvalue())
    return out_path.resolve()


def observe_patchcore(
    backend: VisionBackend,
    query: Path,
    exemplar: Path,
    references: Sequence[Path],
) -> tuple[BBox | None, float, float]:
    """Score one image against train/good references at threshold 0: (bbox, score, seconds)."""
    if len(references) < 2:
        raise ValueError(f"PatchCore requires at least 2 good references, got {len(references)}")
    t0 = time.perf_counter()
    bbox, score = backend.locate(query, exemplar, threshold=0.0, references=list(references))
    return bbox, float(score), time.perf_counter() - t0


def run_patchcore_for_split(
    split: CategorySplit,
    backend: VisionBackend,
    *,
    tmp_dir: Path,
    save_crops: bool,
) -> dict[str, PatchCoreObservation]:
    """Run PatchCore (with train/good references) on every test image in a category split."""
    if len(split.patchcore_references) < 2:
        raise ValueError(
            f"PatchCore requires at least 2 train/good references for {split.category}, "
            f"got {len(split.patchcore_references)}"
        )

    ref_paths = [split.image_path(ref) for ref in split.patchcore_references]
    exemplar_path = split.image_path(split.good_exemplar)
    observations: dict[str, PatchCoreObservation] = {}
    cat_crop_dir = Path(tmp_dir) / split.category

    for item, _ in split.test_samples:
        item_path = split.image_path(item)
        bbox, score, elapsed = observe_patchcore(backend, item_path, exemplar_path, ref_paths)

        crop_path: Path | None = None
        if save_crops and bbox is not None:
            dest = cat_crop_dir / _crop_filename(item.sample_id)
            crop_path = prepare_v3_crop(item_path, bbox, dest)

        observations[item.sample_id] = PatchCoreObservation(
            bbox=bbox,
            score=float(score),
            elapsed_sec=float(elapsed),
            crop_path=crop_path,
        )
    return observations


def build_patchcore_baseline_records(
    split: CategorySplit,
    observations: dict[str, PatchCoreObservation],
    *,
    threshold: float = PATCHCORE_THRESHOLD,
) -> list[SampleEvalRecord]:
    """Convert PatchCore observations into unified SampleEvalRecord rows at threshold."""
    records: list[SampleEvalRecord] = []
    for item, kind in split.test_samples:
        obs = observations[item.sample_id]
        predicted = obs.score >= threshold
        records.append(
            SampleEvalRecord(
                sample_id=item.sample_id,
                image_path=str(split.image_path(item).resolve()),
                category=split.category,
                anomaly_kind=kind,
                is_anomalous=item.label is SampleLabel.DEFECT,
                predicted_defect=predicted,
                confidence=obs.score if predicted else (1.0 - obs.score),
                anomaly_score=obs.score,
                unparsed=False,
                retries=0,
                call_durations_sec=(round(obs.elapsed_sec, 6),),
                reason=f"patchcore_score={obs.score:.4f} (threshold={threshold:.2f})",
                raw_response=None,
                raw_responses=(),
                parse_error=None,
                patchcore_score=round(obs.score, 6),
                patchcore_bbox=obs.bbox.model_dump(mode="json") if obs.bbox is not None else None,
                crop_path=str(obs.crop_path) if obs.crop_path is not None else None,
            )
        )
    return records


def vlm_anomaly_score(decision: VisualCheckResult | None) -> float:
    """Anomaly score of a VLM verdict for AUROC (neutral for an unparsed answer)."""
    if decision is None:
        return UNPARSED_AUROC_SCORE
    return decision.confidence if decision.defect else (1.0 - decision.confidence)


async def evaluate_vlm_sample(
    sample: SampleRecord,
    anomaly_kind: AnomalyKind,
    split: CategorySplit,
    strategy: PromptStrategy,
    vlm_client: VlmClient,
    patchcore_obs: PatchCoreObservation | None = None,
) -> SampleEvalRecord:
    """Invoke VLM on one sample with at most 1 retry on JSON parse failure."""
    base_prompt = strategy.build_prompt(sample, split, patchcore_obs=patchcore_obs)
    prompts = (base_prompt, base_prompt + RETRY_FORMAT_SUFFIX)

    raw_responses: list[str] = []
    durations: list[float] = []
    decision: VisualCheckResult | None = None
    last_error: str | None = None

    for attempt_idx, prompt in enumerate(prompts):
        t0 = time.perf_counter()
        try:
            raw = await vlm_client.complete(prompt)
        except Exception as exc:
            elapsed = time.perf_counter() - t0
            durations.append(round(elapsed, 6))
            raw_responses.append(f"<ERROR: {type(exc).__name__}: {exc}>")
            last_error = f"vlm_call_failed: {exc}"
            logger.warning(
                "%s [%s] %s attempt %d failed: %s",
                split.category,
                strategy.name.value,
                sample.sample_id,
                attempt_idx + 1,
                exc,
            )
            continue

        elapsed = time.perf_counter() - t0
        durations.append(round(elapsed, 6))
        raw_responses.append(raw)

        parsed, err = parse_vlm_response(raw)
        if parsed is not None:
            decision = parsed
            last_error = None
            break

        last_error = err or "parse_error"
        logger.warning(
            "%s [%s] %s attempt %d parse failed (%s)",
            split.category,
            strategy.name.value,
            sample.sample_id,
            attempt_idx + 1,
            last_error,
        )

    retries = max(0, len(durations) - 1)
    pc_score = round(patchcore_obs.score, 6) if patchcore_obs is not None else None
    pc_bbox = (
        patchcore_obs.bbox.model_dump(mode="json")
        if patchcore_obs is not None and patchcore_obs.bbox is not None
        else None
    )
    crop_path_str = (
        str(patchcore_obs.crop_path)
        if patchcore_obs is not None and patchcore_obs.crop_path is not None
        else None
    )

    if decision is None:
        return SampleEvalRecord(
            sample_id=sample.sample_id,
            image_path=str(split.image_path(sample).resolve()),
            category=split.category,
            anomaly_kind=anomaly_kind,
            is_anomalous=sample.label is SampleLabel.DEFECT,
            predicted_defect=None,
            confidence=None,
            anomaly_score=UNPARSED_AUROC_SCORE,
            unparsed=True,
            retries=retries,
            call_durations_sec=tuple(durations),
            reason=None,
            raw_response=raw_responses[-1] if raw_responses else None,
            raw_responses=tuple(raw_responses),
            parse_error=last_error,
            patchcore_score=pc_score,
            patchcore_bbox=pc_bbox,
            crop_path=crop_path_str,
        )

    anomaly_score = vlm_anomaly_score(decision)
    return SampleEvalRecord(
        sample_id=sample.sample_id,
        image_path=str(split.image_path(sample).resolve()),
        category=split.category,
        anomaly_kind=anomaly_kind,
        is_anomalous=sample.label is SampleLabel.DEFECT,
        predicted_defect=decision.defect,
        confidence=round(decision.confidence, 6),
        anomaly_score=round(anomaly_score, 6),
        unparsed=False,
        retries=retries,
        call_durations_sec=tuple(durations),
        reason=decision.reason,
        raw_response=raw_responses[-1],
        raw_responses=tuple(raw_responses),
        parse_error=None,
        patchcore_score=pc_score,
        patchcore_bbox=pc_bbox,
        crop_path=crop_path_str,
    )


def compute_metrics(
    category: str,
    config: str,
    records: Sequence[SampleEvalRecord],
) -> MetricsSummary:
    """Compute accuracy, confusion counts, AUROC, subtype recalls, unparsed, and latency."""
    if not records:
        raise ValueError(f"Cannot compute metrics for {category}/{config}: empty records")

    total_calls = sum(len(rec.call_durations_sec) for rec in records)
    total_sec = sum(sum(rec.call_durations_sec) for rec in records)
    labels = np.array([1 if rec.is_anomalous else 0 for rec in records], dtype=np.int64)
    scores = np.array([float(rec.anomaly_score) for rec in records], dtype=np.float64)
    tally = tally_predictions(
        (
            rec.is_anomalous,
            None if rec.unparsed else rec.predicted_defect,
            rec.anomaly_kind,
        )
        for rec in records
    )
    tp, fp, tn, fn = tally.tp, tally.fp, tally.tn, tally.fn
    unparsed_count = tally.unparsed
    n_good = tally.n_by_kind[AnomalyKind.NONE]
    n_logical = tally.n_by_kind[AnomalyKind.LOGICAL]
    n_structural = tally.n_by_kind[AnomalyKind.STRUCTURAL]

    n_samples = len(records)
    n_anomalous = n_samples - n_good
    accuracy = (tp + tn) / float(n_samples)
    auroc = (
        round(float(compute_auroc(labels, scores)), 6)
        if n_good > 0 and n_anomalous > 0
        else None
    )
    logical_recall = tally.recall(AnomalyKind.LOGICAL)
    structural_recall = tally.recall(AnomalyKind.STRUCTURAL)
    logical_recall = round(logical_recall, 6) if logical_recall is not None else None
    structural_recall = round(structural_recall, 6) if structural_recall is not None else None
    sec_per_call = round(total_sec / float(total_calls), 6) if total_calls > 0 else 0.0
    sec_per_sample = round(total_sec / float(n_samples), 6)

    return MetricsSummary(
        category=category,
        config=config,
        n_samples=n_samples,
        n_good=n_good,
        n_anomalous=n_anomalous,
        n_logical=n_logical,
        n_structural=n_structural,
        tp=tp,
        fp=fp,
        tn=tn,
        fn=fn,
        accuracy=round(accuracy, 6),
        auroc=auroc,
        logical_recall=logical_recall,
        structural_recall=structural_recall,
        unparsed=unparsed_count,
        total_calls=total_calls,
        sec_per_call=sec_per_call,
        sec_per_sample=sec_per_sample,
    )


def _fmt_opt_float(val: float | None, digits: int = 4) -> str:
    return f"{val:.{digits}f}" if val is not None else "N/A"


def format_summary_table(
    summaries: Sequence[MetricsSummary],
    patchcore_notes: dict[str, str] | None = None,
) -> str:
    """Format a compact fixed-width summary table for terminal output."""
    headers = (
        "Category",
        "Config",
        "Acc",
        "TP/FP/TN/FN",
        "AUROC",
        "LogRec",
        "StrRec",
        "Unp",
        "Sec/Call",
    )
    rows: list[tuple[str, ...]] = []
    for s in summaries:
        rows.append(
            (
                s.category,
                s.config,
                f"{s.accuracy:.4f}",
                f"{s.tp}/{s.fp}/{s.tn}/{s.fn}",
                _fmt_opt_float(s.auroc),
                _fmt_opt_float(s.logical_recall),
                _fmt_opt_float(s.structural_recall),
                str(s.unparsed),
                f"{s.sec_per_call:.2f}",
            )
        )

    widths = [
        max(len(h), *(len(row[col]) for row in rows)) if rows else len(h)
        for col, h in enumerate(headers)
    ]
    sep = "-+-".join("-" * w for w in widths)
    lines = [
        " | ".join(h.ljust(widths[i]) for i, h in enumerate(headers)),
        sep,
    ]
    for row in rows:
        lines.append(" | ".join(cell.ljust(widths[i]) for i, cell in enumerate(row)))

    if patchcore_notes:
        for cat, note in patchcore_notes.items():
            lines.append(f"[Note] {cat} PatchCore baseline: {note}")
    return "\n".join(lines)
