"""雲端與本機模型服務之可用模型清單 HTTP 查詢與過濾（SPEC 7.8）。"""

from __future__ import annotations

import time
from typing import Any

import httpx

from app.applog import log_error, log_event
from app.config import get_settings
from app.errors import ERR_INVALID_PROVIDER_KEY, ERR_OLLAMA_UNREACHABLE, AppError
from app.services.chat_models import _detect_ollama_tools_support

_GOOGLE_NON_CHAT_TOKENS = (
    "-tts",
    "-image",
    "imagen",
    "veo",
    "lyria",
    "aqa",
    "robotics",
    "computer-use",
    "nano-banana",
    "embedding",
    "bisoci",
)
_NVIDIA_NON_CHAT_TOKENS = (
    "embed",
    "rerank",
    "nvclip",
    "video-detector",
    "gliner",
    "safety-guard",
    "content-safety",
    "nemoguard",
    "riva-translate",
    "calibration",
)


def _request_provider_json(
    provider: str,
    url: str,
    headers: dict[str, str],
    params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """向雲端服務發送模型清單查詢請求，失敗時記錄去識別化錯誤並拋出白話金鑰錯誤。"""
    t0 = time.perf_counter()
    try:
        resp = httpx.get(url, headers=headers, params=params, timeout=15.0)
    except httpx.HTTPError as exc:
        log_error("provider.fetch.error", {"provider": provider}, exc, (time.perf_counter() - t0) * 1000)
        raise AppError(
            ERR_INVALID_PROVIDER_KEY.code,
            ERR_INVALID_PROVIDER_KEY.message,
            ERR_INVALID_PROVIDER_KEY.hint,
            ERR_INVALID_PROVIDER_KEY.status_code,
        ) from exc

    if resp.status_code != 200:
        log_event(
            "provider.fetch.error",
            {"provider": provider},
            {"status_code": resp.status_code, "body_preview": resp.text[:200]},
            (time.perf_counter() - t0) * 1000,
            level="WARNING",
        )
        raise AppError(
            ERR_INVALID_PROVIDER_KEY.code,
            ERR_INVALID_PROVIDER_KEY.message,
            ERR_INVALID_PROVIDER_KEY.hint,
            ERR_INVALID_PROVIDER_KEY.status_code,
        )
    return resp.json()


def fetch_anthropic_models(api_key: str) -> list[dict[str, Any]]:
    """呼叫 Anthropic GET /v1/models 取得模型清單並保留工具能力標記。"""
    data = _request_provider_json(
        "anthropic",
        "https://api.anthropic.com/v1/models",
        headers={"x-api-key": api_key, "anthropic-version": "2023-06-01"},
    )
    out: list[dict[str, Any]] = []
    for item in data.get("data") or []:
        mid = str(item.get("id") or "").strip()
        if not mid:
            continue
        caps = item.get("capabilities")
        supports_tools: bool | None = None
        if isinstance(caps, dict):
            srv = caps.get("server_tools")
            if isinstance(srv, dict) and isinstance(srv.get("supported"), bool):
                supports_tools = bool(srv["supported"])
        out.append({"name": mid, "kind": "chat", "dimension": None, "supports_tools": supports_tools})
    return out


def fetch_google_models(api_key: str) -> list[dict[str, Any]]:
    """呼叫 Google Gemini v1beta/models（Header 帶入金鑰），分類對話與文字向量模型。"""
    data = _request_provider_json(
        "google",
        "https://generativelanguage.googleapis.com/v1beta/models",
        headers={"x-goog-api-key": api_key},
        params={"pageSize": 200},
    )
    out: list[dict[str, Any]] = []
    for item in data.get("models") or []:
        name = str(item.get("name") or "").removeprefix("models/").strip()
        if not name:
            continue
        methods = [str(m) for m in (item.get("supportedGenerationMethods") or [])]
        lower_name = name.lower()
        if "embedContent" in methods and "generateContent" not in methods:
            out.append({"name": name, "kind": "text_embedding", "dimension": None, "supports_tools": None})
            continue
        if "generateContent" not in methods or any(tok in lower_name for tok in _GOOGLE_NON_CHAT_TOKENS):
            continue
        out.append({"name": name, "kind": "chat", "dimension": None, "supports_tools": None})
    return out


def fetch_nvidia_models(api_key: str) -> list[dict[str, Any]]:
    """呼叫 NVIDIA OpenAI 相容 /v1/models 取得可用對話與文字向量模型。"""
    data = _request_provider_json(
        "nvidia",
        "https://integrate.api.nvidia.com/v1/models",
        headers={"Authorization": f"Bearer {api_key}"},
    )
    out: list[dict[str, Any]] = []
    for item in data.get("data") or []:
        mid = str(item.get("id") or "").strip()
        if not mid:
            continue
        lower = mid.lower()
        if "embed" in lower and "vlm-embed" not in lower:
            out.append({"name": mid, "kind": "text_embedding", "dimension": None, "supports_tools": None})
            continue
        if any(tok in lower for tok in _NVIDIA_NON_CHAT_TOKENS):
            continue
        out.append({"name": mid, "kind": "chat", "dimension": None, "supports_tools": None})
    return out


def fetch_provider_models(provider: str, api_key: str) -> list[dict[str, Any]]:
    """依雲端服務代碼取得並過濾可用模型清單。"""
    if provider == "anthropic":
        return fetch_anthropic_models(api_key)
    if provider == "google":
        return fetch_google_models(api_key)
    return fetch_nvidia_models(api_key)


def fetch_ollama_models() -> list[dict[str, Any]]:
    """向本機 Ollama /api/tags 與 /api/show 讀取已安裝之本機模型。"""
    base = get_settings().ollama_base_url.rstrip("/")
    t0 = time.perf_counter()
    try:
        resp = httpx.get(f"{base}/api/tags", timeout=5.0)
        resp.raise_for_status()
        raw_items = [it for it in (resp.json().get("models") or []) if isinstance(it, dict) and it.get("name")]
    except Exception as exc:
        log_error("provider.fetch.error", {"provider": "local"}, exc, (time.perf_counter() - t0) * 1000)
        raise AppError(
            ERR_OLLAMA_UNREACHABLE.code,
            ERR_OLLAMA_UNREACHABLE.message,
            ERR_OLLAMA_UNREACHABLE.hint,
            ERR_OLLAMA_UNREACHABLE.status_code,
        ) from exc

    out: list[dict[str, Any]] = []
    for item in raw_items:
        mname = str(item["name"]).strip()
        kind = "text_embedding" if "embed" in mname.lower() else "chat"
        supports_tools = _detect_ollama_tools_support(base, mname, item) if kind == "chat" else None
        out.append({"name": mname, "kind": kind, "supports_tools": supports_tools})
    return out
