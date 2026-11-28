"""Reasoner protocol, RuleReasoner, LlmReasoner, and factory registry."""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from typing import TYPE_CHECKING, Protocol

from src.core.config import Settings, get_settings
from src.core.errors import BackendError, ValidationError
from src.db.models import InspectionAnswer
from src.schemas.common import Verdict
from src.schemas.inspection import MetricSummary, SensorSummary

if TYPE_CHECKING:
    from src.services.llm.router import CliLlmRouter

logger = logging.getLogger(__name__)

_VERDICT_LABELS: dict[Verdict, str] = {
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


def _has_sensor_evidence(sensor: SensorSummary | None) -> bool:
    """Return True when the session has recorded readings with at least one anomalous metric."""
    return (
        sensor is not None
        and sensor.n_readings > 0
        and any(item.anomalous for item in sensor.metrics)
    )


def _describe_verdict(answer: InspectionAnswer) -> str:
    """Return verdict wording consistent with whether sensor conditions were evidenced."""
    if answer.verdict == Verdict.DEFECT_CONFIRMED and not _has_sensor_evidence(answer.sensor):
        return "視覺定位命中（此技能無感測條件），確認為瑕疵。"
    return _VERDICT_DESCRIPTIONS[answer.verdict]


def _describe_metric_direction(item: MetricSummary) -> str:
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


class Reasoner(Protocol):
    """Strategy interface for generating SKILL.md bodies and inspection answers."""

    @property
    def backend(self) -> str:
        """Identifier written to audit_logs.router_backend: 'rule' | 'cli' | 'api'."""
        ...

    async def describe_defect(
        self,
        defect_name: str,
        description: str,
        summary: SensorSummary,
    ) -> str:
        """Generate the markdown body for a distilled SKILL.md."""
        ...

    async def compose_answer(self, answer: InspectionAnswer) -> str:
        """Generate the human-readable text field of an InspectionAnswer."""
        ...

    async def aclose(self) -> None:
        """Release any underlying client resources."""
        ...


class RuleReasoner:
    """Deterministic, template-based offline reasoner."""

    backend: str = "rule"

    async def aclose(self) -> None:
        return None

    async def describe_defect(
        self,
        defect_name: str,
        description: str,
        summary: SensorSummary,
    ) -> str:
        lines: list[str] = [
            f"# {defect_name}",
            "",
            "## 瑕疵描述",
            description.strip(),
            "",
            "## 感測異常指標",
        ]

        anomalous = [item for item in summary.metrics if item.anomalous]
        if anomalous:
            for item in anomalous:
                direction = _describe_metric_direction(item)
                lines.append(
                    f"- `{item.metric.value}`：{direction}"
                    f"（mean={item.mean:.2f}, min={item.min:.2f}, max={item.max:.2f}）"
                )
        else:
            lines.append("- 目前未記錄到異常感測指標，請以視覺範本比對為主。")

        lines.extend(
            [
                "",
                "## 檢驗步驟",
                "1. 以已登錄的瑕疵範本執行視覺定位比對。",
                "2. 依上述異常方向與門檻核對感測遙測指標。",
                "3. 處置前對照檢索出的製程文件與頁碼佐證。",
            ]
        )
        return "\n".join(lines)

    async def compose_answer(self, answer: InspectionAnswer) -> str:
        verdict_label = _VERDICT_LABELS[answer.verdict]
        verdict_summary = _describe_verdict(answer)
        skills_text = "、".join(answer.skill_names) if answer.skill_names else "無"

        lines: list[str] = [
            f"判定結果：{verdict_label}（{answer.verdict.value}）— {verdict_summary}",
            f"使用技能：{skills_text}",
        ]

        if answer.detection is not None:
            det = answer.detection
            match_label = "命中" if det.matched else "未命中"
            if det.bbox is not None:
                box = det.bbox
                lines.append(
                    f"視覺定位：{match_label}（score={det.score:.3f}, "
                    f"bbox=({box.x1}, {box.y1}, {box.x2}, {box.y2})）"
                )
            else:
                lines.append(f"視覺定位：{match_label}（score={det.score:.3f}）")

        if answer.sensor is not None:
            anomalous = [item for item in answer.sensor.metrics if item.anomalous]
            if anomalous:
                parts = [
                    f"{item.metric.value} {_describe_metric_direction(item)}"
                    f"（mean={item.mean:.2f}）"
                    for item in anomalous
                ]
                lines.append(
                    f"感測檢核（共 {answer.sensor.n_readings} 筆讀值）：" + "；".join(parts)
                )
            elif answer.sensor.n_readings == 0:
                lines.append("感測檢核：無感測讀值（0 筆）。")
            else:
                lines.append(
                    f"感測檢核（共 {answer.sensor.n_readings} 筆讀值）：無異常指標。"
                )

        if answer.citations:
            lines.append("引用文件：")
            for hit in answer.citations:
                lines.append(
                    f"- {hit.chunk.doc_title}（第 {hit.chunk.page_no} 頁，"
                    f"similarity={hit.similarity:.2f}）"
                )
        else:
            lines.append("引用文件：無")

        return "\n".join(lines)


class LlmReasoner:
    """LLM-backed reasoner using CliLlmRouter; raises BackendError on failure."""

    def __init__(
        self,
        router: CliLlmRouter,
        model_name: str | None = None,
        priority: str = "",
    ) -> None:
        self._router = router
        self._model_name = model_name
        self._priority = priority

    @property
    def backend(self) -> str:
        protocol = self._router.last_protocol
        if protocol is None:
            if self._model_name:
                api = self._router.getApi(self._model_name)
                protocol = api.get("protocol", "openai") if api else "api"
            else:
                return self._router.backend
        return "cli" if protocol == "cli" else "api"

    async def aclose(self) -> None:
        await self._router.close()

    async def _complete(self, prompt: str, *, is_complex: bool) -> str:
        try:
            response = await self._router.connect(
                prompt,
                modelName=self._model_name,
                priority=self._priority,
                isComplex=is_complex,
            )
        except BackendError:
            raise
        except Exception as exc:
            logger.error("LLM reasoning failed: %s", exc)
            raise BackendError(f"LLM reasoning failed: {exc}") from exc

        text = response.strip() if isinstance(response, str) else ""
        if not text:
            raise BackendError("LLM router returned an empty response")
        return text

    async def describe_defect(
        self,
        defect_name: str,
        description: str,
        summary: SensorSummary,
    ) -> str:
        anomalous_lines = [
            f"- {item.metric.value}：{_describe_metric_direction(item)}"
            f"（mean={item.mean:.2f}, min={item.min:.2f}, max={item.max:.2f}）"
            for item in summary.metrics
            if item.anomalous
        ]
        sensor_block = "\n".join(anomalous_lines) if anomalous_lines else "- 無"
        prompt = (
            "請以繁體中文撰寫簡潔的 Markdown 內文"
            "（不要包含 YAML frontmatter、網址或 shell 指令），"
            "作為智慧加工異常檢驗 SKILL.md 文件的本文。"
            "請保留瑕疵名稱、感測指標名稱與數值原文。\n"
            f"瑕疵名稱：{defect_name}\n"
            f"瑕疵描述：{description}\n"
            f"異常感測指標（共 {summary.n_readings} 筆讀值）：\n{sensor_block}\n"
            "內容需包含瑕疵名稱、描述、各項異常指標與方向，以及簡要檢驗步驟。"
        )
        return await self._complete(prompt, is_complex=True)

    async def compose_answer(self, answer: InspectionAnswer) -> str:
        verdict_label = _VERDICT_LABELS[answer.verdict]
        verdict_summary = _describe_verdict(answer)
        skills_text = "、".join(answer.skill_names) if answer.skill_names else "無"
        citations_block = (
            "\n".join(
                f"- {hit.chunk.doc_title}（第 {hit.chunk.page_no} 頁）："
                f"{hit.chunk.content_text[:200]}"
                for hit in answer.citations
            )
            if answer.citations
            else "- 無"
        )
        detection_text = (
            answer.detection.model_dump(mode="json") if answer.detection else "無"
        )
        sensor_text = answer.sensor.model_dump(mode="json") if answer.sensor else "無"
        no_sensor_note = (
            "\n注意：此檢驗無感測條件，若為確認瑕疵請說明「視覺定位命中（此技能無感測條件）」，"
            "不得寫成感測條件成立。"
            if answer.verdict == Verdict.DEFECT_CONFIRMED
            and not _has_sensor_evidence(answer.sensor)
            else ""
        )
        prompt = (
            "請以繁體中文撰寫簡潔的製造檢驗摘要，"
            "並保留判定值、技能名稱、感測指標名稱與文件標題原文。\n"
            f"判定結果：{verdict_label}（{answer.verdict.value}）— {verdict_summary}\n"
            f"使用技能：{skills_text}\n"
            f"視覺定位：{detection_text}\n"
            f"感測摘要：{sensor_text}\n"
            f"引用文件：\n{citations_block}\n"
            "請說明判定結果（含中文名稱與原始判定值）、使用的技能、關鍵證據，"
            f"並列出每筆引用文件的標題與頁碼。{no_sensor_note}"
        )
        return await self._complete(prompt, is_complex=False)


def _build_rule_reasoner(_settings: Settings) -> Reasoner:
    return RuleReasoner()


def _build_llm_reasoner(settings: Settings) -> Reasoner:
    from src.services.llm.router import CliLlmRouter

    config_path = settings.models_config
    if not config_path.exists():
        raise ValidationError(f"LLM models config file not found: {config_path}")
    try:
        router = CliLlmRouter(config_path, priority="taskComplex")
    except ValidationError:
        raise
    except (OSError, ValueError, KeyError, json.JSONDecodeError) as exc:
        raise ValidationError(f"Invalid LLM models config {config_path}: {exc}") from exc
    return LlmReasoner(router)


_REASONER_FACTORIES: dict[str, Callable[[Settings], Reasoner]] = {
    "rule": _build_rule_reasoner,
    "llm": _build_llm_reasoner,
}


def get_reasoner(settings: Settings | None = None) -> Reasoner:
    """Return a Reasoner implementation configured by Settings."""
    cfg = settings if settings is not None else get_settings()
    factory = _REASONER_FACTORIES.get(cfg.reasoner)
    if factory is None:
        raise ValidationError(f"Unknown reasoner strategy: {cfg.reasoner!r}")
    return factory(cfg)
