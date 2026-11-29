"""Offline unit tests for src.services.evaluation.benchmarks (no network, agy, or torch)."""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Sequence
from pathlib import Path

import pytest
from PIL import Image

from src.schemas.common import AnomalyKind, BBox
from src.services.evaluation.benchmarks.vlm import build_parser, run_evaluation
from src.services.evaluation.benchmarks.vlm_clients import (
    AgyCliVlmClient,
    CallableVlmClient,
    build_agy_router_config,
    compute_metrics,
    evaluate_vlm_sample,
    format_summary_table,
)
from src.services.evaluation.benchmarks.vlm_prompts import (
    CATEGORY_CHECKLISTS,
    DEFAULT_PROVIDERS_CONFIG_PATH,
    PATCHCORE_THRESHOLD,
    RETRY_FORMAT_SUFFIX,
    UNPARSED_AUROC_SCORE,
    CategorySplit,
    EvalConfigName,
    PureVlmStrategy,
    SampleEvalRecord,
    render_dry_run,
)
from src.services.evaluation.benchmarks.vlm_sampling import (
    sample_category_split,
    validate_split_disjointness,
)
from src.services.llm.vlm_response import parse_vlm_response


def _write_unique_png(path: Path, seed_int: int, *, size: tuple[int, int] = (120, 80)) -> None:
    """Write a small deterministic PNG whose bytes are uniquely keyed by seed_int."""
    path.parent.mkdir(parents=True, exist_ok=True)
    color = (
        (seed_int * 37) % 256,
        (seed_int * 73 + 19) % 256,
        (seed_int * 131 + 53) % 256,
    )
    img = Image.new("RGB", size, color=color)
    # Stamp one unique pixel so even mod-256 color collisions remain byte-distinct.
    img.putpixel((seed_int % size[0], (seed_int // size[0]) % size[1]), (255, 255, 255))
    img.save(path, format="PNG")


def _build_synthetic_loco_dataset(
    root: Path,
    category: str = "splicing_connectors",
    *,
    n_train_good: int = 18,
    n_test_good: int = 6,
    n_logical: int = 5,
    n_structural: int = 5,
    use_resized_512: bool = False,
) -> Path:
    cat_root = root / category
    counter = 1
    for rel_dir, count in (
        ("train/good", n_train_good),
        ("test/good", n_test_good),
        ("test/logical_anomalies", n_logical),
        ("test/structural_anomalies", n_structural),
    ):
        for i in range(count):
            _write_unique_png(cat_root / rel_dir / f"{i:03d}.png", counter)
            if use_resized_512:
                _write_unique_png(cat_root / "resized_512" / rel_dir / f"{i:03d}.png", counter)
            counter += 1
    return root


class _FakePatchCoreBackend:
    """Deterministic fake VisionBackend mimicking PatchCore without torch."""

    def __init__(self, scores_by_path: dict[Path, tuple[BBox | None, float]]) -> None:
        self._scores = {p.resolve(): val for p, val in scores_by_path.items()}
        self.calls: list[tuple[Path, int]] = []

    def locate(
        self,
        query: Path,
        exemplar: Path,
        threshold: float,
        references: Sequence[Path] = (),
    ) -> tuple[BBox | None, float]:
        del exemplar
        self.calls.append((query, len(references)))
        bbox, score = self._scores[query.resolve()]
        if score < threshold:
            return None, score
        return bbox, score


# --- JSON parsing tests ------------------------------------------------------


def test_parse_vlm_response_plain_json() -> None:
    raw = '{"defect": true, "confidence": 0.92, "reason": "缺少右側連接器"}'
    decision, err = parse_vlm_response(raw)
    assert err is None
    assert decision is not None
    assert decision.defect is True
    assert math.isclose(decision.confidence, 0.92)
    assert decision.reason == "缺少右側連接器"


def test_parse_vlm_response_json_code_fence() -> None:
    raw = (
        "已完成檢視，結果如下：\n"
        "```json\n"
        '{"defect": false, "confidence": 0.85, "reason": "兩端皆為 3 孔且藍線對齊"}\n'
        "```\n"
        "請參考。"
    )
    decision, err = parse_vlm_response(raw)
    assert err is None
    assert decision is not None
    assert decision.defect is False
    assert math.isclose(decision.confidence, 0.85)
    assert "3 孔" in decision.reason


def test_parse_vlm_response_extra_surrounding_text_and_nested_braces() -> None:
    raw = (
        "前置說明：參考規則 {rule: 1}。\n"
        '最終判定：{"defect": true, "confidence": 1, "reason": "槽位 {2} 線色不符"} '
        "— 檢驗結束。"
    )
    decision, err = parse_vlm_response(raw)
    assert err is None
    assert decision is not None
    assert decision.defect is True
    assert math.isclose(decision.confidence, 1.0)
    assert decision.reason == "槽位 {2} 線色不符"


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "   ",
        "這張圖片看起來沒有明顯瑕疵，但無法確定。",
        '{"defect": true, "confidence": 0.8',
        "[1, 2, 3]",
        '{"defect": "yes", "confidence": 0.9, "reason": "wrong bool type"}',
        '{"defect": true, "confidence": true, "reason": "bool is not float"}',
        '{"defect": true, "confidence": 1.25, "reason": "out of range"}',
        '{"defect": false, "confidence": -0.1, "reason": "negative"}',
        '{"defect": true, "confidence": 0.8}',
        '{"defect": true, "confidence": 0.8, "reason": 123}',
    ],
)
def test_parse_vlm_response_unparseable_and_invalid_schema(raw: str) -> None:
    decision, err = parse_vlm_response(raw)
    assert decision is None
    assert err is not None and len(err) > 0


# --- Metrics calculation tests -----------------------------------------------


def _make_record(
    sample_id: str,
    *,
    kind: AnomalyKind,
    predicted_defect: bool | None,
    confidence: float | None,
    unparsed: bool = False,
    durations: tuple[float, ...] = (1.5,),
) -> SampleEvalRecord:
    is_anomalous = kind != AnomalyKind.NONE
    if unparsed or predicted_defect is None or confidence is None:
        anomaly_score = UNPARSED_AUROC_SCORE
    else:
        anomaly_score = confidence if predicted_defect else (1.0 - confidence)
    return SampleEvalRecord(
        sample_id=sample_id,
        image_path=f"/tmp/{sample_id}.png",
        category="splicing_connectors",
        anomaly_kind=kind,
        is_anomalous=is_anomalous,
        predicted_defect=predicted_defect,
        confidence=confidence,
        anomaly_score=anomaly_score,
        unparsed=unparsed,
        retries=len(durations) - 1,
        call_durations_sec=durations,
        reason=None if unparsed else "ok",
        raw_response="raw",
        raw_responses=("raw",),
    )


def test_compute_metrics_perfect_separation_and_confidence_inversion() -> None:
    # Good samples have defect=False with high confidence (0.9, 0.8) -> scores 0.1, 0.2.
    # Anomalous samples have defect=True with high confidence (0.95, 0.7) -> scores 0.95, 0.7.
    records = [
        _make_record(
            "g1", kind=AnomalyKind.NONE, predicted_defect=False, confidence=0.9, durations=(1.0,)
        ),
        _make_record(
            "g2", kind=AnomalyKind.NONE, predicted_defect=False, confidence=0.8, durations=(2.0,)
        ),
        _make_record(
            "l1",
            kind=AnomalyKind.LOGICAL,
            predicted_defect=True,
            confidence=0.95,
            durations=(3.0,),
        ),
        _make_record(
            "s1",
            kind=AnomalyKind.STRUCTURAL,
            predicted_defect=True,
            confidence=0.7,
            durations=(4.0,),
        ),
    ]
    summary = compute_metrics("splicing_connectors", "V2", records)
    assert summary.tp == 2
    assert summary.fp == 0
    assert summary.tn == 2
    assert summary.fn == 0
    assert math.isclose(summary.accuracy, 1.0)
    assert summary.auroc is not None and math.isclose(summary.auroc, 1.0)
    assert summary.logical_recall is not None and math.isclose(summary.logical_recall, 1.0)
    assert summary.structural_recall is not None and math.isclose(summary.structural_recall, 1.0)
    assert summary.unparsed == 0
    assert summary.total_calls == 4
    assert math.isclose(summary.sec_per_call, 2.5)
    assert math.isclose(summary.sec_per_sample, 2.5)


def test_compute_metrics_unparsed_counted_as_error_and_not_dropped() -> None:
    records = [
        # Good TN (score 0.1)
        _make_record(
            "g1", kind=AnomalyKind.NONE, predicted_defect=False, confidence=0.9, durations=(1.0,)
        ),
        # Good UNPARSED -> counted as FP (score 0.5), 2 calls due to retry
        _make_record(
            "g2",
            kind=AnomalyKind.NONE,
            predicted_defect=None,
            confidence=None,
            unparsed=True,
            durations=(1.0, 2.0),
        ),
        # Logical TP (score 0.9)
        _make_record(
            "l1", kind=AnomalyKind.LOGICAL, predicted_defect=True, confidence=0.9, durations=(1.0,)
        ),
        # Logical UNPARSED -> counted as FN (score 0.5), lowers logical recall to 0.5
        _make_record(
            "l2",
            kind=AnomalyKind.LOGICAL,
            predicted_defect=None,
            confidence=None,
            unparsed=True,
            durations=(1.0, 2.0),
        ),
        # Structural FN (predicted good with conf 0.8 -> score 0.2)
        _make_record(
            "s1",
            kind=AnomalyKind.STRUCTURAL,
            predicted_defect=False,
            confidence=0.8,
            durations=(1.0,),
        ),
        # Structural TP (score 0.85)
        _make_record(
            "s2",
            kind=AnomalyKind.STRUCTURAL,
            predicted_defect=True,
            confidence=0.85,
            durations=(1.0,),
        ),
    ]
    summary = compute_metrics("splicing_connectors", "V1", records)
    assert summary.n_samples == 6
    assert summary.tp + summary.fp + summary.tn + summary.fn == 6
    assert (summary.tp, summary.fp, summary.tn, summary.fn) == (2, 1, 1, 2)
    assert math.isclose(summary.accuracy, 3 / 6)
    assert summary.logical_recall is not None and math.isclose(summary.logical_recall, 0.5)
    assert summary.structural_recall is not None and math.isclose(summary.structural_recall, 0.5)
    assert summary.unparsed == 2
    assert summary.total_calls == 8
    assert math.isclose(summary.sec_per_call, 10.0 / 8.0)
    assert summary.auroc is not None and 0.0 <= summary.auroc <= 1.0


def test_compute_metrics_handles_zero_logical_samples() -> None:
    records = [
        _make_record("g1", kind=AnomalyKind.NONE, predicted_defect=False, confidence=0.9),
        _make_record("s1", kind=AnomalyKind.STRUCTURAL, predicted_defect=True, confidence=0.9),
    ]
    summary = compute_metrics("pushpins", "V1", records)
    assert summary.n_logical == 0
    assert summary.logical_recall is None
    assert summary.structural_recall == 1.0
    table = format_summary_table([summary])
    assert "N/A" in table


# --- Sampling & disjointness tests -------------------------------------------


def test_sample_category_split_disjoint_balanced_and_deterministic(tmp_path: Path) -> None:
    root = _build_synthetic_loco_dataset(
        tmp_path / "loco",
        "splicing_connectors",
        n_train_good=20,
        n_test_good=8,
        n_logical=6,
        n_structural=6,
        use_resized_512=True,
    )

    split_a = sample_category_split(root, "splicing_connectors", n_per_class=4, seed=42)
    split_b = sample_category_split(root, "splicing_connectors", n_per_class=4, seed=42)
    split_c = sample_category_split(root, "splicing_connectors", n_per_class=4, seed=99)

    assert split_a == split_b
    assert [x.sample_id for x in split_a.test_good] != [x.sample_id for x in split_c.test_good]

    assert len(split_a.patchcore_references) == 16
    assert split_a.good_exemplar == split_a.patchcore_references[0]
    assert len(split_a.test_good) == 4
    assert len(split_a.test_logical) == 2
    assert len(split_a.test_structural) == 2
    assert split_a.warnings == ()

    # Verify strict path and content disjointness between train/good refs and test samples.
    ref_paths = {split_a.image_path(x).resolve() for x in split_a.patchcore_references}
    test_paths = {split_a.image_path(x).resolve() for x, _ in split_a.test_samples}
    assert ref_paths.isdisjoint(test_paths)
    assert all("resized_512" in str(p) for p in ref_paths | test_paths)


def test_sample_category_split_filters_duplicate_bytes_and_detects_leakage(tmp_path: Path) -> None:
    root = _build_synthetic_loco_dataset(
        tmp_path / "loco",
        "splicing_connectors",
        n_train_good=4,
        n_test_good=4,
        n_logical=2,
        n_structural=2,
    )
    # Copy exact bytes of train/good/000.png into test/good/000.png to simulate duplicate file.
    train_src = root / "splicing_connectors" / "train" / "good" / "000.png"
    dup_test = root / "splicing_connectors" / "test" / "good" / "000.png"
    dup_test.write_bytes(train_src.read_bytes())

    split = sample_category_split(
        root, "splicing_connectors", n_per_class=2, seed=7, n_patchcore_refs=4
    )
    ref_hashes = {
        hashlib.sha256(split.image_path(x).read_bytes()).hexdigest()
        for x in split.patchcore_references
    }
    test_hashes = {
        hashlib.sha256(split.image_path(x).read_bytes()).hexdigest()
        for x, _ in split.test_samples
    }
    assert ref_hashes.isdisjoint(test_hashes)

    # Manually constructing a leaky split must fail validate_split_disjointness.
    leaky = CategorySplit(
        category=split.category,
        good_exemplar=split.good_exemplar,
        patchcore_references=split.patchcore_references,
        test_good=(split.good_exemplar,),
        test_logical=split.test_logical,
        test_structural=split.test_structural,
        dataset_root=split.dataset_root,
    )
    with pytest.raises(RuntimeError, match="Data leakage"):
        validate_split_disjointness(leaky)


def test_sample_category_split_warns_when_logical_subdir_missing(tmp_path: Path) -> None:
    root = _build_synthetic_loco_dataset(
        tmp_path / "loco",
        "pushpins",
        n_train_good=6,
        n_test_good=4,
        n_logical=0,
        n_structural=4,
    )
    split = sample_category_split(root, "pushpins", n_per_class=4, seed=42, n_patchcore_refs=6)
    assert len(split.test_good) == 4
    assert len(split.test_logical) == 0
    assert len(split.test_structural) == 4
    assert any("test/logical_anomalies" in w for w in split.warnings)


# --- Retry & CLI config tests ------------------------------------------------


@pytest.mark.asyncio
async def test_evaluate_vlm_sample_retries_once_and_recovers(tmp_path: Path) -> None:
    root = _build_synthetic_loco_dataset(
        tmp_path / "loco",
        "splicing_connectors",
        n_train_good=2,
        n_test_good=2,
        n_logical=1,
        n_structural=1,
    )
    split = sample_category_split(
        root, "splicing_connectors", n_per_class=2, seed=42, n_patchcore_refs=2
    )
    sample, kind = split.test_samples[0]

    prompts_seen: list[str] = []
    responses = iter(
        [
            "sorry I forgot to format JSON",
            '```json\n{"defect": false, "confidence": 0.88, "reason": "ok"}\n```',
        ]
    )

    def fake_vlm(prompt: str) -> str:
        prompts_seen.append(prompt)
        return next(responses)

    rec = await evaluate_vlm_sample(
        sample,
        kind,
        split,
        PureVlmStrategy(),
        CallableVlmClient(fake_vlm),
    )
    assert len(prompts_seen) == 2
    assert RETRY_FORMAT_SUFFIX.strip() in prompts_seen[1]
    assert rec.unparsed is False
    assert rec.retries == 1
    assert rec.predicted_defect is False
    assert rec.confidence is not None and math.isclose(rec.confidence, 0.88)
    assert math.isclose(rec.anomaly_score, 0.12)
    assert len(rec.raw_responses) == 2


@pytest.mark.asyncio
async def test_evaluate_vlm_sample_marks_unparsed_after_second_failure(tmp_path: Path) -> None:
    root = _build_synthetic_loco_dataset(
        tmp_path / "loco",
        "splicing_connectors",
        n_train_good=2,
        n_test_good=2,
        n_logical=1,
        n_structural=1,
    )
    split = sample_category_split(
        root, "splicing_connectors", n_per_class=2, seed=42, n_patchcore_refs=2
    )
    sample, kind = split.test_samples[0]

    calls = 0

    def always_bad(_prompt: str) -> str:
        nonlocal calls
        calls += 1
        return f"not json attempt {calls}"

    rec = await evaluate_vlm_sample(
        sample,
        kind,
        split,
        PureVlmStrategy(),
        CallableVlmClient(always_bad),
    )
    assert calls == 2
    assert rec.unparsed is True
    assert rec.retries == 1
    assert rec.predicted_defect is None
    assert rec.confidence is None
    assert math.isclose(rec.anomaly_score, UNPARSED_AUROC_SCORE)
    assert rec.raw_responses == ("not json attempt 1", "not json attempt 2")
    assert rec.parse_error is not None


def test_build_agy_router_config_pins_single_model_with_print_timeout() -> None:
    entries = build_agy_router_config(DEFAULT_PROVIDERS_CONFIG_PATH, "gemini-4-neon-high")
    assert len(entries) == 1
    assert entries[0]["modelName"] == "gemini-4-neon-high"
    assert entries[0]["protocol"] == "cli"
    cmd = entries[0]["command"]
    assert cmd[0] == "agy"
    assert "--print-timeout" in cmd
    assert cmd.index("--print-timeout") < cmd.index("-p")

    custom = build_agy_router_config(DEFAULT_PROVIDERS_CONFIG_PATH, "gemini-custom-test")
    assert len(custom) == 1
    assert custom[0]["modelName"] == "gemini-custom-test"


@pytest.mark.asyncio
async def test_agy_cli_vlm_client_executes_subprocess_via_cli_llm_router(tmp_path: Path) -> None:
    fake_providers_cfg = tmp_path / "providers.fake.json"
    fake_providers_cfg.write_text(
        json.dumps(
            {
                "default_provider": "fake-agy",
                "providers": [
                    {
                        "name": "fake-agy",
                        "label": "Fake agy",
                        "protocol": "cli",
                        "command": [
                            "python3",
                            "-c",
                            (  # no braces: they would read as template placeholders
                                "import json, sys; "
                                "print(json.dumps(dict(defect=False, confidence=0.91, "
                                "reason='model=' + sys.argv[1] + ' effort=' + sys.argv[2] "
                                "+ ' len=' + str(len(sys.argv[3])))))"
                            ),
                            "{modelName}",
                            "{effort}",
                            "{prompt}",
                        ],
                        "timeout": 30,
                        "models": [
                            {"name": "fake-gemini", "label": "Fake", "roles": ["complex", "simple"]}
                        ],
                        "efforts": ["low"],
                        "default": {
                            "complex_model": "fake-gemini",
                            "simple_model": "fake-gemini",
                            "effort": "low",
                        },
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    client = AgyCliVlmClient(
        "fake-gemini", providers_config_path=fake_providers_cfg, provider="fake-agy"
    )
    try:
        raw = await client.complete("inspect /tmp/sample.png")
    finally:
        await client.aclose()

    decision, err = parse_vlm_response(raw)
    assert err is None
    assert decision is not None
    assert decision.defect is False
    assert math.isclose(decision.confidence, 0.91)
    assert "model=fake-gemini" in decision.reason
    assert "effort=low" in decision.reason


# --- End-to-end mini batch with fake VLM & fake PatchCore --------------------


@pytest.mark.asyncio
async def test_run_evaluation_small_batch_v1_v2_v3_and_patchcore(tmp_path: Path) -> None:
    root = _build_synthetic_loco_dataset(
        tmp_path / "loco",
        "splicing_connectors",
        n_train_good=16,
        n_test_good=4,
        n_logical=3,
        n_structural=3,
    )
    split_preview = sample_category_split(root, "splicing_connectors", n_per_class=2, seed=42)

    # Configure deterministic fake PatchCore scores & boxes for the 4 sampled test images.
    scores_by_path: dict[Path, tuple[BBox | None, float]] = {}
    for item, kind in split_preview.test_samples:
        item_path = split_preview.image_path(item)
        if kind == AnomalyKind.NONE:
            scores_by_path[item_path] = (BBox(x1=10, y1=10, x2=50, y2=40), 0.25)
        elif kind == AnomalyKind.LOGICAL:
            # Subtle logical anomaly missed by PatchCore (0.45 < 0.6)
            scores_by_path[item_path] = (BBox(x1=20, y1=15, x2=70, y2=60), 0.45)
        else:
            # Structural anomaly caught by PatchCore (0.85 >= 0.6)
            scores_by_path[item_path] = (BBox(x1=30, y1=20, x2=90, y2=70), 0.85)

    fake_patchcore = _FakePatchCoreBackend(scores_by_path)
    prompts_logged: list[str] = []
    retry_triggered = {"done": False}

    def fake_vlm(prompt: str) -> str:
        prompts_logged.append(prompt)
        is_logical = "logical_anomalies" in prompt
        is_structural = "structural_anomalies" in prompt
        is_v2 = "良品參考影像：" in prompt
        is_v3 = "最可疑區域放大裁切圖：" in prompt

        # Exercise retry-then-succeed on the first V1 call.
        if not is_v2 and not is_v3 and not retry_triggered["done"]:
            retry_triggered["done"] = True
            return "無法解析的開頭回應"

        # V1 misses logical anomalies; V2 and V3 catch both logical and structural.
        if is_structural:
            return '結果：{"defect": true, "confidence": 0.9, "reason": "結構異常"}'
        if is_logical:
            if is_v2 or is_v3:
                return '```json\n{"defect": true, "confidence": 0.85, "reason": "邏輯異常"}\n```'
            return '{"defect": false, "confidence": 0.7, "reason": "未檢出"}'
        return '{"defect": false, "confidence": 0.92, "reason": "良品"}'

    out_json = tmp_path / "results" / "vlm_eval.json"
    crop_tmp = tmp_path / "tmp_crops"

    payload = await run_evaluation(
        categories=("splicing_connectors",),
        n_per_class=2,
        configs=(EvalConfigName.V1, EvalConfigName.V2, EvalConfigName.V3),
        model_name="fake-vlm",
        seed=42,
        output_path=out_json,
        datasets_root=root,
        tmp_dir=crop_tmp,
        vlm_client=fake_vlm,
        patchcore_backend=fake_patchcore,
    )

    assert out_json.is_file()
    saved = json.loads(out_json.read_text(encoding="utf-8"))
    assert saved["metadata"]["patchcore_threshold"] == PATCHCORE_THRESHOLD
    assert saved["metadata"]["auroc_self_check"] == "passed"
    assert saved["patchcore_baseline_status"]["splicing_connectors"]["status"] == "ok"

    # PatchCore should have run once per test image (4 calls) using all 16 good references.
    assert len(fake_patchcore.calls) == 4
    assert all(n_refs == 16 for _, n_refs in fake_patchcore.calls)

    summary_by_cfg = {row["config"]: row for row in payload["summary"]}
    assert set(summary_by_cfg) == {"PatchCore", "V1", "V2", "V3"}

    # PatchCore standalone (threshold 0.6): catches structural (0.85), misses logical (0.45).
    pc_row = summary_by_cfg["PatchCore"]
    assert (pc_row["tp"], pc_row["fp"], pc_row["tn"], pc_row["fn"]) == (1, 0, 2, 1)
    assert math.isclose(pc_row["logical_recall"], 0.0)
    assert math.isclose(pc_row["structural_recall"], 1.0)
    assert math.isclose(pc_row["auroc"], 1.0)

    # V1 missed logical anomaly; V2 and V3 achieved 100% accuracy and AUROC 1.0.
    assert math.isclose(summary_by_cfg["V1"]["accuracy"], 0.75)
    assert summary_by_cfg["V1"]["total_calls"] == 5  # 4 samples + 1 retry
    assert math.isclose(summary_by_cfg["V2"]["accuracy"], 1.0)
    assert math.isclose(summary_by_cfg["V3"]["accuracy"], 1.0)
    assert math.isclose(summary_by_cfg["V3"]["auroc"], 1.0)

    # Verify V1 / V2 / V3 prompt isolation and enlarged V3 crops written under tmp_dir.
    v1_prompts = [p for p in prompts_logged if "這個工件有沒有瑕疵？" in p]
    v2_prompts = [p for p in prompts_logged if "良品參考影像：" in p]
    v3_prompts = [p for p in prompts_logged if "最可疑區域放大裁切圖：" in p]
    assert len(v1_prompts) == 5  # includes 1 retry
    assert len(v2_prompts) == 4
    assert len(v3_prompts) == 4
    assert all(CATEGORY_CHECKLISTS["splicing_connectors"] not in p for p in v1_prompts)
    assert all(CATEGORY_CHECKLISTS["splicing_connectors"] in p for p in v2_prompts)
    assert all(CATEGORY_CHECKLISTS["splicing_connectors"] in p for p in v3_prompts)

    v3_records = saved["results"]["splicing_connectors"]["V3"]
    assert len(v3_records) == 4
    for rec in v3_records:
        assert rec["raw_response"] is not None
        crop_file = Path(rec["crop_path"])
        assert crop_file.is_file()
        assert crop_tmp.resolve() in crop_file.resolve().parents
        with Image.open(crop_file) as im:
            # Original crops were at most 60x50; enlargement must upscale them.
            assert max(im.size) > 60


@pytest.mark.asyncio
async def test_run_evaluation_prints_summary_before_write_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = _build_synthetic_loco_dataset(
        tmp_path / "loco",
        "splicing_connectors",
        n_train_good=16,
        n_test_good=4,
        n_logical=3,
        n_structural=3,
    )
    split_preview = sample_category_split(root, "splicing_connectors", n_per_class=2, seed=42)
    fake_patchcore = _FakePatchCoreBackend(
        {split_preview.image_path(x): (None, 0.1) for x, _kind in split_preview.test_samples}
    )

    def _fail_write(_path: Path, _payload: dict[str, object]) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(
        "src.services.evaluation.benchmarks.base.write_benchmark_json", _fail_write
    )
    out_json = tmp_path / "results" / "vlm_eval.json"

    with pytest.raises(OSError, match="disk full"):
        await run_evaluation(
            categories=("splicing_connectors",),
            n_per_class=2,
            configs=(EvalConfigName.V1,),
            model_name="fake-vlm",
            seed=42,
            output_path=out_json,
            datasets_root=root,
            tmp_dir=tmp_path / "tmp_crops",
            vlm_client=lambda _prompt: '{"defect": false, "confidence": 0.9, "reason": "良品"}',
            patchcore_backend=fake_patchcore,
        )

    printed = capsys.readouterr().out
    assert "V1" in printed
    assert "PatchCore" in printed
    assert "splicing_connectors" in printed
    assert not out_json.exists()


def test_dry_run_and_parser_show_full_prompts_and_checklists(tmp_path: Path) -> None:
    root = _build_synthetic_loco_dataset(
        tmp_path / "loco",
        "splicing_connectors",
        n_train_good=4,
        n_test_good=2,
        n_logical=1,
        n_structural=1,
    )
    split = sample_category_split(
        root, "splicing_connectors", n_per_class=2, seed=42, n_patchcore_refs=4
    )
    text = render_dry_run(
        [split],
        (EvalConfigName.V1, EvalConfigName.V2, EvalConfigName.V3),
        model_name="gemini-4-neon-high",
        seed=42,
        n_per_class=2,
        tmp_dir=tmp_path / "tmp_crops",
    )
    assert "DRY RUN" in text
    assert split.good_exemplar.sample_id in text
    assert CATEGORY_CHECKLISTS["splicing_connectors"] in text
    assert "Full Prompt Preview: splicing_connectors / V1" in text
    assert "Full Prompt Preview: splicing_connectors / V2" in text
    assert "Full Prompt Preview: splicing_connectors / V3" in text

    parser = build_parser()
    parsed = parser.parse_args(
        [
            "--categories",
            "splicing_connectors",
            "--n-per-class",
            "2",
            "--configs",
            "V1",
            "V2",
            "--model",
            "gemini-4-neon-high",
            "--seed",
            "7",
            "--output",
            "storage/tmp/out.json",
            "--dry-run",
        ]
    )
    assert parsed.categories == ["splicing_connectors"]
    assert parsed.n_per_class == 2
    assert parsed.configs == ["V1", "V2"]
    assert parsed.seed == 7
    assert parsed.dry_run is True
