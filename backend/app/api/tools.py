"""助理能做的事畫面 API 路由（SPEC 第 7.6 節）。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.services.tools_mgmt import (
    list_skills_service,
    list_tool_calls_api_service,
    list_tools_service,
    toggle_tool_service,
)

router = APIRouter(prefix="/api", tags=["tools"])


class ToolToggleRequest(BaseModel):
    enabled: bool


@router.get("/tools")
def list_tools(db: Session = Depends(get_db)):
    return list_tools_service(db)


@router.patch("/tools/{tool_name}")
def toggle_tool(tool_name: str, payload: ToolToggleRequest, db: Session = Depends(get_db)):
    return toggle_tool_service(db, tool_name=tool_name, enabled=payload.enabled)


@router.get("/tool-calls")
def list_tool_calls(
    status: str | None = Query(default=None),
    tool_name: str | None = Query(default=None),
    period: str | None = Query(default=None),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
):
    return list_tool_calls_api_service(
        db,
        status=status,
        tool_name=tool_name,
        period=period,
        page=page,
        page_size=page_size,
    )


@router.get("/skills")
def list_skills():
    return list_skills_service()
