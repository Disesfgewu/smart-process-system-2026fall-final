"""LLM provider/model/effort selection: GET and PUT /api/llm."""

from __future__ import annotations

import asyncio
import logging

from fastapi import APIRouter, HTTPException, Request

from src.api.deps import SettingsDep
from src.core.config import Settings
from src.core.errors import ValidationError
from src.schemas.llm import LlmOptions, LlmSelection, ModelIdentity
from src.services.llm.providers import (
    LlmSelectionStore,
    ProviderRegistry,
    ProviderUnavailableError,
    startup_selection,
)
from src.services.llm.reasoner import SwitchableReasoner

logger = logging.getLogger(__name__)

router = APIRouter()


def _registry(request: Request, settings: Settings) -> ProviderRegistry | None:
    """The app's registry; in rule mode it is loaded on demand (None if unreadable)."""
    registry: ProviderRegistry | None = request.app.state.provider_registry
    if registry is None:
        try:
            registry = ProviderRegistry.from_settings(settings)
        except ValidationError as exc:
            logger.warning("LLM providers registry unavailable: %s", exc)
            return None
        request.app.state.provider_registry = registry
    return registry


def _switchable(request: Request) -> SwitchableReasoner | None:
    reasoner = request.app.state.reasoner
    return reasoner if isinstance(reasoner, SwitchableReasoner) else None


def job_identity(request: Request, settings: Settings) -> ModelIdentity:
    """The model a VLM job started now answers as (job subprocesses inherit the selection)."""
    registry = _registry(request, settings)
    if registry is None:
        raise ValidationError("The LLM providers registry is unavailable")
    switchable = _switchable(request)
    selection = (
        switchable.selection if switchable is not None else startup_selection(settings, registry)
    )
    return registry.identity(selection)


def _options(request: Request, settings: Settings) -> LlmOptions:
    switchable = _switchable(request)
    registry = _registry(request, settings)
    mode = "llm" if switchable is not None else "rule"
    selection = switchable.selection if switchable is not None else None
    if registry is None:
        return LlmOptions(reasoner_mode=mode, providers=(), selection=selection)
    return registry.options(mode, selection)


@router.get("/api/llm", response_model=LlmOptions)
async def get_llm(request: Request, settings: SettingsDep) -> LlmOptions:
    return await asyncio.to_thread(_options, request, settings)


@router.put("/api/llm", response_model=LlmOptions)
async def put_llm(body: LlmSelection, request: Request, settings: SettingsDep) -> LlmOptions:
    """Switch provider/models/effort; only registry names are accepted (422), 409 if the
    CLI is not installed or the API runs the rule reasoner."""
    switchable = _switchable(request)
    if switchable is None:
        raise HTTPException(
            status_code=409,
            detail="Reasoner is in rule mode (EVOSKILL_REASONER=rule); LLM switching is off",
        )
    registry = _registry(request, settings)
    if registry is None:
        raise HTTPException(status_code=409, detail="LLM providers registry is unavailable")
    selection = registry.validate(body)
    try:
        registry.require_available(selection.provider)
    except ProviderUnavailableError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    async with request.app.state.llm_lock:
        await switchable.switch(selection)
        await asyncio.to_thread(LlmSelectionStore(settings.llm_selection_file).save, selection)
    logger.info("LLM selection switched to %s", selection.model_dump())
    return await asyncio.to_thread(_options, request, settings)


__all__ = ["router"]
