"""Stratified bootstrap intervals of batch metrics and the paired comparison of batches."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import numpy as np
import pytest

from src.core.errors import ValidationError
from src.schemas.batch import BatchItemResult, BatchMetrics, BatchReport, BatchSpec
from src.schemas.common import (
    AnomalyKind,
    BatchItemStatus,
    BatchStatus,
    BatchStrategy,
    SampleLabel,
    SampleSplit,
)
from src.services.evaluation.batch import compute_batch_metrics
from src.services.evaluation.compare import compare_reports, format_comparison
from src.services.evaluation.intervals import (
    BOOTSTRAP_RESAMPLES,
    BOOTSTRAP_SEED,
    metric_intervals,
    stratified_resamples,
)


def _item(
    sample_id: str,
    kind: AnomalyKind,
    predicted: bool | None,
    status: BatchItemStatus = BatchItemStatus.SCORED,
) -> BatchItemResult:
    return BatchItemResult(
        sample_id=sample_id,
        category="c",
        split=SampleSplit.DEV,
        label=SampleLabel.GOOD if kind is AnomalyKind.NONE else SampleLabel.DEFECT,
        anomaly_kind=kind,
        status=status,
        predicted_defect=predicted if status is BatchItemStatus.SCORED else None,
        anomaly_score=0.9 if predicted else 0.1,
    )


def _items(wrong: set[str] = frozenset()) -> list[BatchItemResult]:
    """10 good, 6 logical, 4 structural; ``wrong`` sample ids get the wrong prediction."""
    rows = [(f"g{i}", AnomalyKind.NONE) for i in range(10)]
    rows += [(f"l{i}", AnomalyKind.LOGICAL) for i in range(6)]
    rows += [(f"s{i}", AnomalyKind.STRUCTURAL) for i in range(4)]
    return [
        _item(sid, kind, (kind is not AnomalyKind.NONE) != (sid in wrong)) for sid, kind in rows
    ]


def _report(batch_id: str, items: list[BatchItemResult], strategy=BatchStrategy.PATCHCORE):
    return BatchReport(
        batch_id=batch_id,
        spec=BatchSpec(strategy=strategy, checklist_generic=strategy is BatchStrategy.VLM),
        status=BatchStatus.COMPLETED,
        started_at=datetime(2026, 11, 29, tzinfo=UTC),
        items=items,
        metrics=compute_batch_metrics(items),
    )


def test_resamples_keep_each_label_count_and_are_reproducible() -> None:
    is_defect = np.array([False] * 7 + [True] * 3)
    idx = stratified_resamples(is_defect, 50, seed=1)
    assert idx.shape == (50, 10)
    assert (is_defect[idx].sum(axis=1) == 3).all()  # every replicate keeps 3 defects
    assert np.array_equal(idx, stratified_resamples(is_defect, 50, seed=1))
    assert not np.array_equal(idx, stratified_resamples(is_defect, 50, seed=2))
    assert BOOTSTRAP_RESAMPLES == 2000 and BOOTSTRAP_SEED == 42


def test_batch_metrics_carry_95_intervals_around_the_point_estimates() -> None:
    items = _items({"g0", "g1", "l0", "s0"})
    m = compute_batch_metrics(items)
    assert m.balanced_accuracy == pytest.approx(0.5 * (8 / 10 + 8 / 10))
    for point, ci in (
        (m.balanced_accuracy, m.balanced_accuracy_ci),
        (m.good_false_alarm_rate, m.good_false_alarm_rate_ci),
        (m.recall_by_kind["logical"], m.recall_ci_by_kind["logical"]),
        (m.recall_by_kind["structural"], m.recall_ci_by_kind["structural"]),
    ):
        assert ci is not None and 0.0 <= ci.low <= point <= ci.high <= 1.0
        assert ci.low < ci.high
    assert compute_batch_metrics(items) == m  # fixed seed: identical intervals
    perfect = compute_batch_metrics(_items())
    assert perfect.balanced_accuracy_ci is not None
    assert (perfect.balanced_accuracy_ci.low, perfect.balanced_accuracy_ci.high) == (1.0, 1.0)
    # Unscored items are excluded; an unparsed answer counts as wrong, as in the tally.
    unparsed = _items()
    unparsed[0] = _item("g0", AnomalyKind.NONE, None, BatchItemStatus.UNPARSED)
    fa = compute_batch_metrics(unparsed).good_false_alarm_rate_ci
    assert fa is not None and fa.high > 0.0
    assert metric_intervals([]).balanced_accuracy is None


def test_reports_written_before_the_intervals_still_load() -> None:
    m = compute_batch_metrics(_items())
    old = json.loads(m.model_dump_json())
    for key in ("balanced_accuracy_ci", "recall_ci_by_kind", "good_false_alarm_rate_ci"):
        old.pop(key)
    legacy = BatchMetrics.model_validate(old)
    assert legacy.balanced_accuracy_ci is None and legacy.recall_ci_by_kind == {}


def test_paired_comparison_on_common_samples() -> None:
    a = _report("a", _items())
    b_items = _items({"l0", "l1", "s0"})
    b_items.append(_item("extra", AnomalyKind.NONE, False))  # not in a: not compared
    b_items[1] = b_items[1].model_copy(
        update={"status": BatchItemStatus.UNSCORED, "predicted_defect": None}
    )
    b = _report("b", b_items, BatchStrategy.VLM)
    cmp = compare_reports([a, b])
    assert cmp.n_common == 19 and "g1" not in cmp.sample_ids and "extra" not in cmp.sample_ids
    assert [entry.batch_id for entry in cmp.batches] == ["a", "b"]
    assert cmp.batches[0].metrics.balanced_accuracy == 1.0
    assert cmp.batches[1].metrics.n_evaluated == 19
    (diff,) = cmp.differences
    assert (diff.first, diff.second) == ("a", "b")
    expected = 1.0 - cmp.batches[1].metrics.balanced_accuracy
    assert diff.difference == pytest.approx(expected) and diff.difference > 0
    assert diff.ci is not None and 0.0 <= diff.ci.low <= diff.difference <= diff.ci.high
    # A batch compared with an identical copy of itself differs by exactly zero.
    same = compare_reports([b, b.model_copy(update={"batch_id": "b2"})])
    assert same.differences[0].difference == 0.0
    assert same.differences[0].ci is not None
    assert (same.differences[0].ci.low, same.differences[0].ci.high) == (0.0, 0.0)
    text = format_comparison(cmp)
    assert "a - b" in text and "balanced_accuracy" in text and "[" in text
    assert json.loads(cmp.model_dump_json())["differences"][0]["first"] == "a"


def test_three_batches_give_three_pairs_and_bad_inputs_are_rejected() -> None:
    reports = [_report(name, _items()) for name in ("x", "y", "z")]
    assert [(d.first, d.second) for d in compare_reports(reports).differences] == [
        ("x", "y"),
        ("x", "z"),
        ("y", "z"),
    ]
    with pytest.raises(ValidationError, match="at least two"):
        compare_reports(reports[:1])
    with pytest.raises(ValidationError, match="distinct"):
        compare_reports([reports[0], reports[0]])
    relabelled = _items()
    relabelled[0] = _item("g0", AnomalyKind.LOGICAL, True)
    with pytest.raises(ValidationError, match="different labels"):
        compare_reports([reports[0], _report("w", relabelled)])


def test_compare_command_prints_table_or_json(
    tmp_path, capsys: pytest.CaptureFixture[str]
) -> None:
    from types import SimpleNamespace

    from src.main import COMMANDS, build_parser
    from src.services.evaluation.batch import batch_report_path, write_report
    from tests.helpers import make_settings

    settings = make_settings(tmp_path)
    for report in (_report("20261129T000000-aaaaaaaa", _items()),
                   _report("20261129T000001-bbbbbbbb", _items({"l0"}))):
        write_report(batch_report_path(settings, report.batch_id), report)
    container = SimpleNamespace(settings=settings)
    argv = ["compare", "--batch", "20261129T000000-aaaaaaaa", "--batch", "20261129T000001-bbbbbbbb"]
    args = build_parser().parse_args(argv)
    assert COMMANDS["compare"].run(args, container) == 0
    assert "Balanced accuracy differences" in capsys.readouterr().out
    args = build_parser().parse_args([*argv, "--json"])
    assert COMMANDS["compare"].run(args, container) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["n_common"] == 20 and len(payload["differences"]) == 1
