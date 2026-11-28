"""Published skill listing route."""

from __future__ import annotations

from fastapi import APIRouter

from src.api.deps import RepoDep
from src.db.models.skill import Skill

router = APIRouter()


@router.get("/api/skills", response_model=list[Skill])
def list_skills(repo: RepoDep) -> list[Skill]:
    return repo.list_skills()
