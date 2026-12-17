"""工具權限開關、執行失敗紀錄與流程 Skill 讀取服務（SPEC 第 6.1、6.4、7.6 節）。"""

from __future__ import annotations

import math
import os
import threading
import time
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from disesfgewuAgent.skillLoader import skillLoader

from app.applog import log_event
from app.config import PROJECT_ROOT, get_settings
from app.db.models import ToolCall, ToolSetting
from app.errors import ERR_INVALID_TOOL_CALL_STATUS, ERR_RECORD_NOT_FOUND, AppError
from app.services.inspection_classify import commit_and_log
from app.services.reports_helpers import resolve_period_bounds

TOOL_ORDER: tuple[str, ...] = (
    "locate_parts",
    "classify_parts",
    "find_similar",
    "get_expected_list",
    "generate_report",
    "query_tool_calls",
    "list_classes",
    "propose_class",
    "add_sample",
)

SKILL_ORDER: tuple[str, ...] = ("scene-inspection", "add-class")

TOOL_DESCRIPTIONS: dict[str, str] = {
    "locate_parts": "框出零件並算出數量。可以找全部、找某一類，或找出和你選的零件一樣的",
    "classify_parts": "判斷每個零件屬於第幾類，或是沒看過的零件",
    "find_similar": "列出外觀最接近的已知零件照片",
    "get_expected_list": "查出這張工單需要哪些類別、各幾個",
    "generate_report": "把一段期間的檢驗結果整理成報表",
    "query_tool_calls": "查出先前做過哪些動作、哪些失敗、原因與處理結果",
    "list_classes": "列出目前有哪些類別，以及各類別的樣本數與容易混淆的類別",
    "propose_class": "把沒看過的零件送審，核准後建立新的類別編號",
    "add_sample": "把新照片存成某一類的樣本",
}

VALID_TOOL_CALL_FILTERS = frozenset({"ok", "error", "held", "denied", "failed"})

_loader_lock = threading.Lock()
_cached_loaders: dict[bool, skillLoader] = {}


def ensure_embedding_env() -> str:
    """確保 disesfgewuAgent.skillLoader 可取得 NVIDIA Embedding 設定（絕不記錄金鑰）。"""
    settings = get_settings()
    if settings.embedding_url.strip():
        os.environ.setdefault("EMBEDDING_URL", settings.embedding_url.strip())
    if settings.embedding_model.strip():
        os.environ.setdefault("EMBEDDING_MODEL", settings.embedding_model.strip())
    emb_key = (settings.embedding_api or settings.nvidia_api_key).strip()
    if emb_key and not os.getenv("EMBEDDING_API"):
        os.environ["EMBEDDING_API"] = emb_key
    return os.environ.get("EMBEDDING_MODEL", settings.embedding_model)


def _serialize_tool(row: ToolSetting) -> dict[str, Any]:
    name = str(row.tool_name)
    effect = str(row.effect)
    return {
        "tool_name": name,
        "display_name": str(row.display_name),
        "description": TOOL_DESCRIPTIONS.get(name, ""),
        "effect": effect,
        "requires_approval": effect == "write",
        "enabled": bool(row.enabled),
    }


def list_tools_service(db: Session) -> dict[str, Any]:
    """依 SPEC 6.1 順序取得八個工具的顯示名稱、說明、權限與啟用狀態。"""
    t0 = time.perf_counter()
    rows = list(db.execute(select(ToolSetting)).scalars().all())
    order_idx = {name: i for i, name in enumerate(TOOL_ORDER)}
    rows.sort(key=lambda r: (order_idx.get(str(r.tool_name), 999), str(r.tool_name)))
    items = [_serialize_tool(r) for r in rows]
    log_event(
        "service.tools.list",
        {},
        {"count": len(items), "enabled_count": sum(1 for it in items if it["enabled"])},
        (time.perf_counter() - t0) * 1000,
    )
    return {"items": items}


def toggle_tool_service(db: Session, tool_name: str, enabled: bool) -> dict[str, Any]:
    """切換單一工具的啟用狀態，立即寫庫並留下更新日誌。"""
    t0 = time.perf_counter()
    row = db.get(ToolSetting, tool_name)
    if row is None:
        raise AppError(ERR_RECORD_NOT_FOUND.code, ERR_RECORD_NOT_FOUND.message, ERR_RECORD_NOT_FOUND.hint, 404)
    row.enabled = bool(enabled)
    commit_and_log(db, [("tool_setting", tool_name, "update")])
    payload = _serialize_tool(row)
    log_event(
        "service.tools.toggle",
        {"tool_name": tool_name, "enabled": bool(enabled)},
        {"enabled": payload["enabled"], "effect": payload["effect"]},
        (time.perf_counter() - t0) * 1000,
    )
    return payload


def list_tool_calls_api_service(
    db: Session,
    *,
    status: str | None = None,
    tool_name: str | None = None,
    period: str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> dict[str, Any]:
    """分頁查詢工具執行紀錄（支援 status='failed' 篩選 error 與 denied）。"""
    t0 = time.perf_counter()
    if status is not None and status != "" and status not in VALID_TOOL_CALL_FILTERS:
        raise AppError(
            ERR_INVALID_TOOL_CALL_STATUS.code,
            ERR_INVALID_TOOL_CALL_STATUS.message,
            ERR_INVALID_TOOL_CALL_STATUS.hint,
            ERR_INVALID_TOOL_CALL_STATUS.status_code,
        )

    stmt = select(ToolCall, ToolSetting.display_name, ToolSetting.effect).join(
        ToolSetting, ToolSetting.tool_name == ToolCall.tool_name
    )
    count_stmt = select(func.count()).select_from(ToolCall)

    if period:
        start_dt, end_dt, _label = resolve_period_bounds(period, None, None)
        stmt = stmt.where(ToolCall.created_at >= start_dt, ToolCall.created_at <= end_dt)
        count_stmt = count_stmt.where(ToolCall.created_at >= start_dt, ToolCall.created_at <= end_dt)
    if status == "failed":
        stmt = stmt.where(ToolCall.status.in_(["error", "denied"]))
        count_stmt = count_stmt.where(ToolCall.status.in_(["error", "denied"]))
    elif status:
        stmt = stmt.where(ToolCall.status == status)
        count_stmt = count_stmt.where(ToolCall.status == status)
    if tool_name:
        stmt = stmt.where(ToolCall.tool_name == tool_name)
        count_stmt = count_stmt.where(ToolCall.tool_name == tool_name)

    total = int(db.execute(count_stmt).scalar_one())
    total_pages = max(1, math.ceil(total / page_size)) if total > 0 else 1
    offset = max(0, (page - 1) * page_size)
    rows = db.execute(
        stmt.order_by(ToolCall.created_at.desc(), ToolCall.call_id.desc()).offset(offset).limit(page_size)
    ).all()

    items = [
        {
            "call_id": int(tc.call_id),
            "tool_name": str(tc.tool_name),
            "display_name": str(display_name),
            "effect": str(effect),
            "attempt_no": int(tc.attempt_no),
            "status": str(tc.status),
            "error_reason": tc.error_reason,
            "fix_hint": tc.fix_hint,
            "duration_ms": tc.duration_ms,
            "created_at": tc.created_at.isoformat(),
        }
        for tc, display_name, effect in rows
    ]
    payload = {
        "page": page,
        "page_size": page_size,
        "total": total,
        "total_pages": total_pages,
        "items": items,
    }
    log_event(
        "service.tools.list_calls",
        {"status": status, "tool_name": tool_name, "period": period, "page": page},
        {"total": total, "returned": len(items)},
        (time.perf_counter() - t0) * 1000,
    )
    return payload


def reset_skills_loader_cache() -> None:
    """清除快取的 skillLoader 實例，於文字比對模型或金鑰異動後重新載入。"""
    with _loader_lock:
        _cached_loaders.clear()


def get_skills_loader(*, with_skills: bool = True, force: bool = False) -> skillLoader:
    """取得並快取 disesfgewuAgent skillLoader（使用 NVIDIA Embedding 向量索引）。"""
    ensure_embedding_env()
    with _loader_lock:
        loader = _cached_loaders.get(with_skills)
        if loader is None or force:
            skills_dir = PROJECT_ROOT / "backend" / "skills"
            cfg_file = skills_dir / ("skills.json" if with_skills else "skills_empty.json")
            loader = skillLoader(str(cfg_file), str(skills_dir))
            loader.load(force=force)
            _cached_loaders[with_skills] = loader
        return loader


def list_skills_service(*, force: bool = False) -> dict[str, Any]:
    """回傳兩個標準作業流程 Skill 的名稱、使用時機、依序步驟與向量索引狀態。"""
    t0 = time.perf_counter()
    model_name = ensure_embedding_env()
    loader = get_skills_loader(with_skills=True, force=force)
    loaded = list(loader.load(force=False))
    order_idx = {name: i for i, name in enumerate(SKILL_ORDER)}
    loaded.sort(key=lambda s: (order_idx.get(str(s.get("skill_name")), 999), str(s.get("skill_name"))))

    items: list[dict[str, Any]] = []
    for sk in loaded:
        fm = sk.get("skill_frontmatter") or {}
        vec = sk.get("skill_embedding") or []
        has_emb = bool(vec and any(float(v) != 0.0 for v in vec))
        steps_raw = fm.get("steps") or []
        items.append(
            {
                "skill_id": str(sk.get("skill_name") or ""),
                "display_name": str(fm.get("display_name") or sk.get("skill_name") or ""),
                "when_to_use": str(fm.get("when_to_use") or ""),
                "description": str(sk.get("skill_description") or ""),
                "steps": [str(step) for step in steps_raw],
                "has_embedding": has_emb,
                "embedding_model": model_name if has_emb else None,
            }
        )

    embedding_ready = bool(items) and all(it["has_embedding"] for it in items)
    payload = {
        "items": items,
        "embedding_ready": embedding_ready,
        "embedding_model": model_name,
    }
    log_event(
        "service.skills.list",
        {"force": force},
        {"count": len(items), "embedding_ready": embedding_ready, "embedding_model": model_name},
        (time.perf_counter() - t0) * 1000,
    )
    return payload
