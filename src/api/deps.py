"""FastAPI dependency providers reading runtime state from app.state."""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends, Request

from src.core.config import Settings
from src.db.repos import Repositories
from src.services.inspection.runs import RunManager


def get_app_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_repo(request: Request) -> Repositories:
    return request.app.state.repo


def get_run_manager(request: Request) -> RunManager:
    return request.app.state.run_manager


SettingsDep = Annotated[Settings, Depends(get_app_settings)]
RepoDep = Annotated[Repositories, Depends(get_repo)]
RunManagerDep = Annotated[RunManager, Depends(get_run_manager)]

__all__ = [
    "RepoDep",
    "RunManagerDep",
    "SettingsDep",
    "get_app_settings",
    "get_repo",
    "get_run_manager",
]
