"""FastAPI route modules."""

from __future__ import annotations

from src.api.routes import (
    approvals,
    audit,
    distillations,
    runs,
    sessions,
    skills,
    storage,
    tickets,
)

ALL_ROUTERS = (
    storage.router,
    sessions.router,
    runs.router,
    distillations.router,
    tickets.router,
    approvals.router,
    skills.router,
    audit.router,
)

__all__ = [
    "ALL_ROUTERS",
    "approvals",
    "audit",
    "distillations",
    "runs",
    "sessions",
    "skills",
    "storage",
    "tickets",
]
