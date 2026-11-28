"""Sole parser and reply-format contract for untrusted VLM JSON replies.

Replies carry exactly ``{defect, confidence, reason}``.

Shared by the harness-side ``LlmReasoner.visual_check`` and the VLM benchmark.
"""

from __future__ import annotations

import json
import re
from typing import Any

from pydantic import ValidationError as PydanticValidationError

from src.schemas.inspection import VisualCheckResult

JSON_FORMAT_INSTRUCTION = (
    "請勿修改任何檔案或執行 shell 指令，只需讀圖並判定。\n"
    "請只回覆一個 JSON 物件（不要加上其他說明文字或 markdown 程式碼圍欄），格式如下：\n"
    '{"defect": true 或 false, '
    '"confidence": 0.0 到 1.0 的數字（對上述 defect 判定的信心分數，越確定越接近 1.0；'
    '若判定為良品 defect=false 且非常確定，confidence 也應接近 1.0）, '
    '"reason": "簡短中文說明判定依據"}'
)

RETRY_FORMAT_SUFFIX = (
    "\n\n【格式修正重試】上一次回覆無法解析為合法 JSON 物件。"
    "請務必只輸出單一純 JSON 物件，不要任何 markdown 圍欄、前綴或後綴說明，"
    '必須包含鍵名與型別：{"defect": true|false, "confidence": 0.0..1.0, "reason": "..."}。'
)

_CODE_FENCE_RE = re.compile(r"```(?:json)?\s*([\s\S]*?)```", flags=re.IGNORECASE)


_DECISION_FIELDS = ("defect", "confidence", "reason")


def _validate_decision_payload(
    obj: Any, backend: str
) -> tuple[VisualCheckResult | None, str | None]:
    """Validate one decoded JSON value against the single VisualCheckResult schema."""
    if not isinstance(obj, dict):
        return None, f"expected JSON object, got {type(obj).__name__}"
    missing = [name for name in _DECISION_FIELDS if name not in obj]
    if missing:
        return None, f"missing required field {missing[0]!r}"
    try:
        result = VisualCheckResult.model_validate(
            {name: obj[name] for name in _DECISION_FIELDS} | {"backend": backend}
        )
    except PydanticValidationError as exc:
        first = exc.errors()[0]
        loc = ".".join(str(part) for part in first.get("loc", ())) or "payload"
        return None, f"field {loc!r} invalid: {first.get('msg', 'validation error')}"
    return result, None


def _extract_json_objects(text: str) -> list[Any]:
    """Safely scan text for JSON objects using stdlib JSONDecoder.raw_decode."""
    decoder = json.JSONDecoder()
    found: list[Any] = []
    pos = 0
    length = len(text)
    while pos < length:
        brace_idx = text.find("{", pos)
        if brace_idx == -1:
            break
        try:
            obj, end_idx = decoder.raw_decode(text, brace_idx)
        except json.JSONDecodeError:
            pos = brace_idx + 1
            continue
        found.append(obj)
        pos = max(end_idx, brace_idx + 1)
    return found


def parse_vlm_response(
    raw_text: str, *, backend: str = "vlm"
) -> tuple[VisualCheckResult | None, str | None]:
    """Parse an untrusted VLM text response into the validated VisualCheckResult.

    Only ``defect``, ``confidence`` and ``reason`` are taken from the reply; any other key is
    ignored. ``backend`` labels who produced the reply.
    """
    if not isinstance(raw_text, str) or not raw_text.strip():
        return None, "empty response"

    stripped = raw_text.strip()
    last_error = "no valid JSON object found"

    try:
        direct = json.loads(stripped)
    except json.JSONDecodeError:
        direct = None
    if direct is not None:
        decision, err = _validate_decision_payload(direct, backend)
        if decision is not None:
            return decision, None
        last_error = err or last_error

    for match in _CODE_FENCE_RE.finditer(stripped):
        block = match.group(1).strip()
        if not block:
            continue
        try:
            parsed_block = json.loads(block)
        except json.JSONDecodeError:
            candidates = _extract_json_objects(block)
        else:
            candidates = [parsed_block]
        for candidate in candidates:
            decision, err = _validate_decision_payload(candidate, backend)
            if decision is not None:
                return decision, None
            last_error = err or last_error

    embedded = _extract_json_objects(stripped)
    for candidate in reversed(embedded):
        decision, err = _validate_decision_payload(candidate, backend)
        if decision is not None:
            return decision, None
        last_error = err or last_error

    return None, last_error


__all__ = [
    "JSON_FORMAT_INSTRUCTION",
    "RETRY_FORMAT_SUFFIX",
    "parse_vlm_response",
]
