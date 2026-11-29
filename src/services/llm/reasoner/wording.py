"""Shared answer wording: verdict labels, visual-evidence lines, and metric directions."""

from __future__ import annotations

from src.db.models import InspectionAnswer
from src.schemas.common import DecisionPolicy, Verdict
from src.schemas.inspection import (
    LocateResult,
    MetricSummary,
    SensorSummary,
    VisualCheckDecision,
    VisualCheckResult,
)

VERDICT_LABELS: dict[Verdict, str] = {
    Verdict.INCONCLUSIVE: "無法判定",
    Verdict.NOT_DETECTED: "未檢出",
    Verdict.SUSPECTED: "疑似瑕疵",
    Verdict.DEFECT_CONFIRMED: "確認瑕疵",
}

_VERDICT_DESCRIPTIONS: dict[Verdict, str] = {
    Verdict.INCONCLUSIVE: (
        "查無附帶視覺範本的對應瑕疵技能，建議由工程師複判並蒸餾新技能。"
    ),
    Verdict.NOT_DETECTED: "未檢出視覺瑕疵命中或異常感測條件。",
    Verdict.SUSPECTED: (
        "觀測到部分證據（視覺命中或感測異常其一成立），建議由工程師覆核。"
    ),
    Verdict.DEFECT_CONFIRMED: "視覺比對與感測條件均成立，確認為瑕疵。",
}


def has_sensor_evidence(sensor: SensorSummary | None) -> bool:
    """Return True when the session has recorded readings with at least one anomalous metric."""
    return (
        sensor is not None
        and sensor.n_readings > 0
        and any(item.anomalous for item in sensor.metrics)
    )


def _hit_by_vlm(detection: LocateResult | None) -> bool:
    """Return True when the visual hit was triggered by the VLM re-check, not by locate."""
    return detection is not None and not detection.matched and detection.visual_check_hit


def vision_only_hit_phrase(detection: LocateResult | None) -> str:
    if _hit_by_vlm(detection):
        return "VLM 複判命中（此技能無感測條件）"
    return "視覺定位命中（此技能無感測條件）"


def describe_verdict(answer: InspectionAnswer) -> str:
    """Return verdict wording consistent with whether sensor conditions were evidenced."""
    if answer.verdict == Verdict.DEFECT_CONFIRMED and not has_sensor_evidence(answer.sensor):
        return f"{vision_only_hit_phrase(answer.detection)}，確認為瑕疵。"
    return _VERDICT_DESCRIPTIONS[answer.verdict]


_LOCATE_BACKEND_LABELS: dict[str, str] = {
    "patchcore": "PatchCore",
    "template": "模板比對",
}


# Per decision rule: how the re-check answer was judged, and why a VLM "defect" did not count.
_DECISION_RULE_WORDING: dict[DecisionPolicy, str] = {
    DecisionPolicy.RAW: "判定規則：模型是非（信心門檻 {threshold:.2f}）",
    DecisionPolicy.CALIBRATED: (
        "判定規則：校正門檻 {threshold:.3f}（良品校正；異常分數 {score:.3f}）"
    ),
}
_DECISION_REJECT_WORDING: dict[DecisionPolicy, str] = {
    DecisionPolicy.RAW: "視覺命中來源：無（VLM 判瑕疵但信心未達最低門檻，不採計）。",
    DecisionPolicy.CALIBRATED: "視覺命中來源：無（VLM 判瑕疵但異常分數未超過校正門檻，不採計）。",
}


def _decision_line(decision: VisualCheckDecision, check: VisualCheckResult) -> str:
    return _DECISION_RULE_WORDING[decision.policy].format(
        threshold=decision.threshold, score=check.anomaly_score
    )


def describe_visual_evidence(det: LocateResult) -> list[str]:
    """Return the evidence-summary lines for one visual node (shared by every Reasoner).

    States score vs threshold on a miss, the VLM re-check verdict/confidence/reason when
    present, and which evidence source triggered the visual hit.
    """
    backend_label = _LOCATE_BACKEND_LABELS.get(det.backend or "", det.backend or "")
    prefix = f"視覺定位（{backend_label}）" if backend_label else "視覺定位"
    if det.matched:
        if det.bbox is not None:
            box = det.bbox
            locate_line = (
                f"{prefix}：命中（score={det.score:.3f}, "
                f"bbox=({box.x1}, {box.y1}, {box.x2}, {box.y2})）"
            )
        else:
            locate_line = f"{prefix}：命中（score={det.score:.3f}）"
    elif det.threshold is not None:
        locate_line = (
            f"{prefix}：未命中（分數 {det.score:.3f} 低於門檻 {det.threshold:.3f}，"
            f"score={det.score:.3f}）"
        )
    else:
        locate_line = f"{prefix}：未命中（score={det.score:.3f}）"
    check = det.visual_check
    return [locate_line, *(_describe_recheck(det, check) if check is not None else [])]


def _describe_recheck(det: LocateResult, check: VisualCheckResult) -> list[str]:
    """The VLM re-check lines: its answer, the decision rule, and the visual-hit source."""
    judgement = "瑕疵" if check.defect else "良品"
    lines = [
        f"VLM 複判（{check.backend}）：判定為{judgement}"
        f"（信心 {check.confidence:.2f}）：{check.reason or '未提供理由'}"
    ]
    decision = det.visual_decision
    if decision is not None:
        lines.append(_decision_line(decision, check))
    if det.matched:
        lines.append("視覺命中來源：定位命中。")
    elif det.visual_check_hit:
        lines.append("視覺命中來源：定位未命中，由 VLM 複判觸發命中。")
    elif check.defect:
        policy = decision.policy if decision is not None else DecisionPolicy.RAW
        lines.append(_DECISION_REJECT_WORDING[policy])
    else:
        lines.append("視覺命中來源：無（定位未命中，VLM 複判亦未判為瑕疵）。")
    return lines


def describe_metric_direction(item: MetricSummary) -> str:
    """Return a human-readable anomaly direction for a MetricSummary."""
    if item.normal_high is not None and item.mean > item.normal_high:
        return f"高於正常範圍（> {item.normal_high:.2f}）"
    if item.normal_low is not None and item.mean < item.normal_low:
        return f"低於正常範圍（< {item.normal_low:.2f}）"
    if item.normal_high is not None and item.max > item.normal_high:
        return f"高於正常範圍（max={item.max:.2f} > {item.normal_high:.2f}）"
    if item.normal_low is not None and item.min < item.normal_low:
        return f"低於正常範圍（min={item.min:.2f} < {item.normal_low:.2f}）"
    return "超出正常範圍"
