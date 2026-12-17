"""類別外觀描述：把樣本照片交給目前使用中的對話模型觀看。僅在查詢單一類別時呼叫。"""

from __future__ import annotations

import asyncio
import time

from disesfgewuAgent.llmRouter import llmRouter
from disesfgewuAgent.model import Attachment, Message, Request
from sqlalchemy.orm import Session

from app.applog import log_error, log_event
from app.services.chat_models import resolve_active_chat_model
from app.services.class_appearance import load_sample_views

PROMPT = (
    "這些是同一個工業零件從不同角度拍的照片。請用繁體中文描述看得到的外觀，"
    "包括整體形狀、顏色、表面特徵（孔、凸起、缺口、螺紋、標記等），以及不同角度看起來的差異。"
    "只寫照片中看得到的內容，不要推測零件名稱、用途、材質或實際尺寸。"
    "以 3 到 5 個短句回答，不加開場白。"
)

# 單次看圖的時間上限；不重試，避免拖垮整個工具呼叫（工具上限 180 秒）。
TIMEOUT_SECONDS = 90.0
# 同一模型失敗後，這段時間內直接回報無法描述，不再重複等待。
FAILURE_COOLDOWN_SECONDS = 600.0

# 樣本不變時沿用同一段描述，避免重複呼叫模型。
_cache: dict[tuple[str, int, tuple[int, ...]], str] = {}
_failed_at: dict[str, float] = {}


async def _ask(api_cfg: dict, views: list[bytes]) -> str:
    router = llmRouter([api_cfg], timeout=TIMEOUT_SECONDS, maxRetries=0)
    try:
        if not router.supports("image"):
            return ""
        attachments = [Attachment.from_bytes(view, "image/png", f"view{i}.png") for i, view in enumerate(views)]
        response = await router.chat(Request([Message.user(PROMPT, attachments)], max_output_tokens=4096, reasoning="low"))
        return response.text.strip()
    finally:
        await router.close()


def describe_class_appearance(db: Session, class_id: int) -> str:
    """回傳外觀描述；模型不支援看圖、沒有樣本或呼叫失敗時回傳空字串。需在工作執行緒中呼叫。"""
    t0 = time.perf_counter()
    model_name = ""
    try:
        _model_id, model_name, api_cfg = resolve_active_chat_model(db)
        if time.monotonic() - _failed_at.get(model_name, -FAILURE_COOLDOWN_SECONDS) < FAILURE_COOLDOWN_SECONDS:
            return ""
        sample_ids, views = load_sample_views(db, class_id)
        if not views:
            return ""
        key = (model_name, class_id, sample_ids)
        text = _cache.get(key) or asyncio.run(_ask(api_cfg, views))
        if text:
            _cache[key] = text
        log_event(
            "agent.appearance.describe",
            {"class_id": class_id, "model": model_name},
            {"chars": len(text)},
            (time.perf_counter() - t0) * 1000,
        )
        return text
    except Exception as exc:
        if model_name:
            _failed_at[model_name] = time.monotonic()
        log_error("agent.appearance.error", {"class_id": class_id, "model": model_name}, exc, (time.perf_counter() - t0) * 1000)
        return ""
