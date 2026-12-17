"""模型設定、雲端服務金鑰、切換模型與評測路由（SPEC 第 7.7、7.8 節）。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.services.credentials import (
    delete_provider_key_service,
    get_providers_status_service,
    save_provider_key_service,
)
from app.services.evaluation import get_model_evaluation_service, start_model_evaluation_service
from app.services.model_activation import activate_model_service, get_recompute_status_service
from app.services.model_listing import (
    list_models_service,
    refresh_local_models_service,
    refresh_provider_models_service,
)

router = APIRouter(prefix="/api", tags=["models"])


class SaveProviderKeyBody(BaseModel):
    api_key: str


class ActivateModelBody(BaseModel):
    confirm_recompute: bool = False


class EvaluateModelBody(BaseModel):
    with_skills: bool = True


@router.get("/providers")
def get_providers(db: Session = Depends(get_db)) -> dict[str, Any]:
    return get_providers_status_service(db)


@router.put("/providers/{provider}/key")
def put_provider_key(
    provider: str,
    body: SaveProviderKeyBody,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    return save_provider_key_service(db, provider, body.api_key)


@router.delete("/providers/{provider}/key")
def delete_provider_key(provider: str, db: Session = Depends(get_db)) -> dict[str, Any]:
    return delete_provider_key_service(db, provider)


@router.post("/providers/{provider}/models/refresh")
def post_refresh_provider_models(provider: str, db: Session = Depends(get_db)) -> dict[str, Any]:
    return refresh_provider_models_service(db, provider)


@router.post("/local/models/refresh")
def post_refresh_local_models(db: Session = Depends(get_db)) -> dict[str, Any]:
    return refresh_local_models_service(db)


@router.get("/models")
def get_models(
    kind: str | None = Query(default=None),
    provider: str | None = Query(default=None),
    poll: int | None = Query(default=None),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    return list_models_service(db, kind=kind, provider=provider, is_poll=(poll == 1))


@router.get("/models/image-feature/status")
def get_image_feature_status() -> dict[str, Any]:
    return get_recompute_status_service()


@router.post("/models/{model_id}/activate")
def post_activate_model(
    model_id: int,
    body: ActivateModelBody | None = None,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    confirm = bool(body.confirm_recompute) if body is not None else False
    return activate_model_service(db, model_id, confirm_recompute=confirm)


@router.post("/models/{model_id}/evaluate")
async def post_evaluate_model(
    model_id: int,
    body: EvaluateModelBody | None = None,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    with_skills = bool(body.with_skills) if body is not None else True
    return await start_model_evaluation_service(db, model_id, with_skills=with_skills)


@router.get("/models/{model_id}/evaluation")
def get_model_evaluation(model_id: int, db: Session = Depends(get_db)) -> dict[str, Any]:
    return get_model_evaluation_service(db, model_id)
