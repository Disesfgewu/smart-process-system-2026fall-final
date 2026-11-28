"""Skill distillation route."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter
from PIL import Image, UnidentifiedImageError

from src.api.deps import RepoDep, RunManagerDep, SettingsDep
from src.core.config import storage_path
from src.core.errors import NotFoundError, ValidationError
from src.schemas.api import DistillRequest
from src.schemas.common import BBox
from src.services.skills.parser import slugify

router = APIRouter()


def _validate_bbox_for_image(image_file: Path, bbox: BBox) -> None:
    if not image_file.is_file():
        raise NotFoundError(f"Session image file not found: {image_file.name}")
    try:
        with Image.open(image_file) as img:
            width, height = img.size
    except (OSError, UnidentifiedImageError, ValueError) as exc:
        raise ValidationError(f"Failed to read session image dimensions: {exc}") from exc
    if bbox.x2 > width or bbox.y2 > height:
        raise ValidationError(
            f"BBox ({bbox.x1}, {bbox.y1}, {bbox.x2}, {bbox.y2}) "
            f"exceeds image bounds {width}x{height}"
        )


@router.post("/api/distillations")
async def create_distillation(
    req: DistillRequest,
    settings: SettingsDep,
    repo: RepoDep,
    manager: RunManagerDep,
) -> dict[str, str]:
    defect_name = req.defect_name.strip()
    description = req.description.strip()
    if not defect_name:
        raise ValidationError("defect_name must not be empty")
    if not description:
        raise ValidationError("description must not be empty")
    slugify(defect_name)

    session = repo.get_session(req.session_id)
    image_file = storage_path(session.image_uri, settings)
    _validate_bbox_for_image(image_file, req.bbox)

    run_id = manager.start_distill(
        session_id=req.session_id,
        defect_name=defect_name,
        description=description,
        bbox=req.bbox,
        requires=req.requires,
    )
    return {"run_id": str(run_id)}
