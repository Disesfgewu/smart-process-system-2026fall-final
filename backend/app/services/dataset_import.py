"""資料集匯入入口：驗證名稱、zip 安全與資料夾結構後建立「匯入中」資料集並啟動背景工作。"""

from __future__ import annotations

import re
import threading
import time
import zipfile
from pathlib import Path
from typing import Any, BinaryIO
from uuid import uuid4

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.applog import log_event
from app.config import get_settings
from app.db.models import Dataset
from app.db.session import get_session_factory
from app.errors import ERR_IMAGE_RECOMPUTE_IN_PROGRESS
from app.errors_catalog import (
    ERR_DATASET_FOLDER_INVALID,
    ERR_DATASET_FOLDER_NOT_FOUND,
    ERR_DATASET_LAYOUT_INVALID,
    ERR_DATASET_NAME_INVALID,
    ERR_DATASET_NAME_TAKEN,
    ERR_DATASET_ZIP_INVALID,
    ERR_DATASET_ZIP_TOO_LARGE,
    DATASET_LAYOUT_HINT,
    app_error,
)
from app.services.dataset_layout import LayoutError, scan_folder, scan_zip
from app.services.dataset_import_worker import folder_sources, run_dataset_import, running_import_ids, zip_sources
from app.services.datasets import serialize_datasets
from app.services.inspection_classify import commit_and_log

MAX_ZIP_BYTES = 500 * 1024 * 1024
MAX_NAME_LENGTH = 60
_CHUNK = 1024 * 1024
_DRIVE_RE = re.compile(r"^[A-Za-z]:")


def _spawn_worker(target, **kwargs) -> None:
    """以背景執行緒執行匯入（測試可替換成同步執行）。"""
    threading.Thread(target=target, kwargs=kwargs, daemon=True).start()


def validate_dataset_name(db: Session, name: Any) -> str:
    """名稱需 1–60 字，且不分大小寫不可與既有資料集重複。"""
    text = name.strip() if isinstance(name, str) else ""
    if not text or len(text) > MAX_NAME_LENGTH:
        raise app_error(ERR_DATASET_NAME_INVALID)
    taken = db.execute(select(Dataset.dataset_id).where(func.lower(Dataset.name) == text.lower())).first()
    if taken is not None:
        raise app_error(ERR_DATASET_NAME_TAKEN)
    return text


def _check_recompute_idle() -> None:
    from app.services.model_activation import is_image_recompute_in_progress

    if is_image_recompute_in_progress():
        raise app_error(ERR_IMAGE_RECOMPUTE_IN_PROGRESS)


def _require_classes(groups: dict[str, list]) -> None:
    if not groups:
        raise app_error(ERR_DATASET_LAYOUT_INVALID, f"找不到任何含影像的類別資料夾。{DATASET_LAYOUT_HINT}")


def _create_importing(db: Session, name: str, description: Any, source: str) -> Dataset:
    desc = description.strip() if isinstance(description, str) and description.strip() else None
    ds = Dataset(name=name, description=desc, source=source, status="importing", status_message="匯入中", is_active=False)
    db.add(ds)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise app_error(ERR_DATASET_NAME_TAKEN) from exc
    commit_and_log(db, [("dataset", int(ds.dataset_id), "insert")])
    return ds


def _save_upload(fileobj: BinaryIO) -> Path:
    tmp_dir = get_settings().data_path / "tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    target = tmp_dir / f"dataset_upload_{uuid4().hex}.zip"
    size = 0
    with target.open("wb") as out:
        while chunk := fileobj.read(_CHUNK):
            size += len(chunk)
            if size > MAX_ZIP_BYTES:
                out.close()
                target.unlink(missing_ok=True)
                raise app_error(ERR_DATASET_ZIP_TOO_LARGE)
            out.write(chunk)
    return target


def start_zip_import_service(
    db: Session,
    name: Any,
    description: Any,
    fileobj: BinaryIO,
    session_factory: sessionmaker[Session] | None = None,
) -> dict[str, Any]:
    """上傳 zip 匯入：同步完成驗證後回傳「匯入中」資料集，特徵計算於背景進行。"""
    t0 = time.perf_counter()
    norm = validate_dataset_name(db, name)
    _check_recompute_idle()
    zip_path = _save_upload(fileobj)
    try:
        with zipfile.ZipFile(zip_path) as zf:
            groups = scan_zip(zf)
        _require_classes(groups)
    except (zipfile.BadZipFile, LayoutError, OSError) as exc:
        zip_path.unlink(missing_ok=True)
        raise app_error(ERR_DATASET_ZIP_INVALID, str(exc) if isinstance(exc, LayoutError) else None) from exc
    except Exception:
        zip_path.unlink(missing_ok=True)
        raise
    try:
        ds = _create_importing(db, norm, description, "zip")
    except Exception:
        zip_path.unlink(missing_ok=True)
        raise

    def open_sources():
        zf = zipfile.ZipFile(zip_path)

        def close() -> None:
            zf.close()
            zip_path.unlink(missing_ok=True)

        return zip_sources(zf, scan_zip(zf)), close

    _spawn_worker(run_dataset_import, sf=session_factory or get_session_factory(), dataset_id=int(ds.dataset_id), open_sources=open_sources)
    payload = serialize_datasets(db, [ds])[0]
    log_event("service.dataset.import_zip", {"name": norm}, {"dataset_id": int(ds.dataset_id), "classes": len(groups)}, (time.perf_counter() - t0) * 1000)
    return payload


def resolve_import_folder(folder: Any) -> Path:
    """將 data/datasets/ 底下的相對路徑轉成實際路徑；拒絕絕對路徑、「..」與跳出根目錄。"""
    raw = folder.strip() if isinstance(folder, str) else ""
    norm = raw.replace("\\", "/")
    parts = [p for p in norm.split("/") if p not in ("", ".")]
    if not parts or norm.startswith("/") or _DRIVE_RE.match(norm) or "\x00" in norm or ".." in parts:
        raise app_error(ERR_DATASET_FOLDER_INVALID)
    root = (get_settings().data_path / "datasets").resolve()
    target = root.joinpath(*parts).resolve()
    if target == root or not target.is_relative_to(root):
        raise app_error(ERR_DATASET_FOLDER_INVALID)
    if not target.is_dir():
        raise app_error(ERR_DATASET_FOLDER_NOT_FOUND)
    return target


def start_folder_import_service(
    db: Session,
    name: Any,
    description: Any,
    folder: Any,
    session_factory: sessionmaker[Session] | None = None,
) -> dict[str, Any]:
    """匯入伺服器 data/datasets/ 底下的資料夾（影像會複製成樣本，原資料夾不變）。"""
    t0 = time.perf_counter()
    norm = validate_dataset_name(db, name)
    root = resolve_import_folder(folder)
    _check_recompute_idle()
    try:
        groups = scan_folder(root)
    except LayoutError as exc:
        raise app_error(ERR_DATASET_LAYOUT_INVALID, f"{exc}。{DATASET_LAYOUT_HINT}") from exc
    _require_classes(groups)
    ds = _create_importing(db, norm, description, "folder")

    def open_sources():
        return folder_sources(scan_folder(root)), lambda: None

    _spawn_worker(run_dataset_import, sf=session_factory or get_session_factory(), dataset_id=int(ds.dataset_id), open_sources=open_sources)
    payload = serialize_datasets(db, [ds])[0]
    log_event("service.dataset.import_folder", {"name": norm, "folder": str(folder)}, {"dataset_id": int(ds.dataset_id), "classes": len(groups)}, (time.perf_counter() - t0) * 1000)
    return payload


def recover_interrupted_imports_service(db: Session) -> dict[str, int]:
    """伺服器啟動時：把非本行程執行中、卻停在「匯入中」的資料集標為失敗，並清掉殘留的暫存 zip。"""
    t0 = time.perf_counter()
    rows = db.execute(select(Dataset).where(Dataset.status == "importing")).scalars().all()
    logs: list[tuple[str, object, str]] = []
    for ds in rows:
        if int(ds.dataset_id) in running_import_ids():
            continue
        ds.status, ds.status_message = "failed", "匯入過程中伺服器重新啟動，匯入中斷；請刪除此資料集後重新匯入"
        logs.append(("dataset", int(ds.dataset_id), "update"))
    commit_and_log(db, logs)
    removed = 0
    if not running_import_ids():
        for p in (get_settings().data_path / "tmp").glob("dataset_upload_*.zip"):
            p.unlink(missing_ok=True)
            removed += 1
    log_event("service.dataset.recover_interrupted", None, {"failed": len(logs), "tmp_removed": removed}, (time.perf_counter() - t0) * 1000)
    return {"failed": len(logs), "tmp_removed": removed}
