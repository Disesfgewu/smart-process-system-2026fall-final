"""PDF 報表的文字分析：由目前使用中的對話模型依統計數據撰寫；模型無法使用時改用規則產生的摘要。"""

from __future__ import annotations

import asyncio
import json
import re
import time
from typing import Any

from disesfgewuAgent.llmRouter import llmRouter
from disesfgewuAgent.model import Message, Request
from sqlalchemy.orm import Session

from app.applog import log_error, log_event
from app.services.chat_models import resolve_active_chat_model

# 推理模型可能要一到兩分鐘；推理也會占用輸出額度，所以額度要放寬。
TIMEOUT_SECONDS = 150.0
MAX_OUTPUT_TOKENS = 4096

PROMPT = """你是工廠品管人員的助手。以下 JSON 是零件檢驗系統在一段期間內的統計（已扣除明細）。
請用繁體中文寫一份給主管看的檢驗分析，分成三段，每段以「## 標題」開頭：
## 整體狀況：2 到 3 句，說明檢驗量、結果分布與人工確認情形。
## 觀察：3 到 5 個以「- 」開頭的重點，例如最常出現或短少的類別、沒看過或不確定零件的比例、人工更正代表的意義、時間上的集中情形。
## 建議：2 到 4 個以「- 」開頭的具體建議，例如補充哪些類別的樣本、哪些情況要加強人工複核。
規則：結果中的「未指定工單」表示那次檢驗沒有指定工單、沒有做數量比對，不是辨識有問題，不要把它當成不確定或建議複核；「不確定」才是有工單但有零件判定不確定。系統不訓練模型，類別靠樣本照片比對，「沒看過」表示和所有類別的樣本都不夠像，不要提到訓練資料。只能引用 JSON 裡的數字，不可自行推算新的數量或百分比；類別只有編號，不要猜名稱或用途；不要使用粗體或表格。

統計：
{stats}"""


def _fallback(stats: dict[str, Any]) -> str:
    """規則產生的摘要，用於模型不可用時。"""
    res = "、".join(f"{k} {v} 次" for k, v in stats["results"].items())
    det = stats["detections"]
    lines = [
        "## 整體狀況",
        f"期間內共檢驗 {stats['total_inspections']} 次（{res}），"
        f"已人工確認 {stats['confirmed']} 次，其中 {stats['corrected']} 次更正了系統判定。",
        "## 觀察",
        f"- 偵測到的零件中，已知 {det['已知']} 個、不確定 {det['不確定']} 個、沒看過 {det['沒看過']} 個。",
    ]
    if stats["top_classes"]:
        top = stats["top_classes"][0]
        lines.append(f"- 出現最多的是類別 {top['class_id']}，共 {top['count']} 個。")
    if stats["most_shortaged"]:
        s = stats["most_shortaged"][0]
        lines.append(f"- 最常短少的是類別 {s['class_id']}，共 {s['times']} 次。")
    lines += ["## 建議", "- 待確認的檢驗請盡快由現場人員確認或更正。"]
    if det["沒看過"] or det["不確定"]:
        lines.append("- 沒看過或不確定的零件請到「新類別核准」或「零件類別」頁面處理，必要時補充樣本。")
    return "\n".join(lines)


def _clean(text: str) -> str:
    text = re.sub(r"\*\*(.+?)\*\*", r"\1", text)
    text = re.sub(r"^#{1,6}\s*", "## ", text, flags=re.M)
    return text.strip()


async def _ask(api_cfg: dict, prompt: str) -> str:
    router = llmRouter([api_cfg], timeout=TIMEOUT_SECONDS, maxRetries=0)
    try:
        response = await router.chat(Request([Message.user(prompt)], max_output_tokens=MAX_OUTPUT_TOKENS, reasoning="low"))
        return response.text
    finally:
        await router.close()


def write_report_analysis(db: Session, stats: dict[str, Any]) -> tuple[str, str]:
    """回傳 (分析文字, 撰寫來源)；來源為模型名稱，或「系統規則」。需在工作執行緒中呼叫。"""
    t0 = time.perf_counter()
    brief = {k: v for k, v in stats.items() if k != "rows"}
    model_name = ""
    try:
        _model_id, model_name, api_cfg = resolve_active_chat_model(db)
        prompt = PROMPT.format(stats=json.dumps(brief, ensure_ascii=False))
        text = _clean(asyncio.run(_ask(api_cfg, prompt)))
        if not text:
            raise ValueError("empty analysis")
        if "##" not in text:
            text = "## 分析摘要\n" + text
        log_event("service.reports.analysis", {"model": model_name}, {"chars": len(text)}, (time.perf_counter() - t0) * 1000)
        return text, model_name
    except Exception as exc:
        log_error("service.reports.analysis_error", {"model": model_name}, exc, (time.perf_counter() - t0) * 1000)
        return _fallback(stats), "系統規則"
