"""RuleReasoner: the deterministic, template-based offline reasoner."""

from __future__ import annotations

from src.db.models import InspectionAnswer
from src.schemas.inspection import SensorSummary, VisualCheckRequest, VisualCheckResult
from src.schemas.llm import ModelIdentity
from src.schemas.training import ChecklistProposalRequest
from src.services.llm.reasoner.wording import (
    VERDICT_LABELS,
    describe_metric_direction,
    describe_verdict,
    describe_visual_evidence,
)


class RuleReasoner:
    """Deterministic, template-based offline reasoner."""

    backend: str = "rule"
    identity: ModelIdentity | None = None

    async def aclose(self) -> None:
        return None

    async def visual_check(self, request: VisualCheckRequest) -> VisualCheckResult | None:
        del request
        return None

    async def propose_checklists(self, request: ChecklistProposalRequest) -> list[str]:
        del request
        return []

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
                direction = describe_metric_direction(item)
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
        verdict_label = VERDICT_LABELS[answer.verdict]
        verdict_summary = describe_verdict(answer)
        skills_text = "、".join(answer.skill_names) if answer.skill_names else "無"

        lines: list[str] = [
            f"判定結果：{verdict_label}（{answer.verdict.value}）— {verdict_summary}",
            f"使用技能：{skills_text}",
        ]

        if answer.detection is not None:
            lines.extend(describe_visual_evidence(answer.detection))

        if answer.sensor is not None:
            anomalous = [item for item in answer.sensor.metrics if item.anomalous]
            if anomalous:
                parts = [
                    f"{item.metric.value} {describe_metric_direction(item)}"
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
