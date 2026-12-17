"""資料集匯入背景工作：讀影像、算特徵、整批寫入類別／樣本／代表特徵與門檻。

影像先複製到 data/samples/ds<資料集編號>/<類別序號>/，特徵計算與既有 T-LESS 匯入及
影像模型重算一致（tight_crop_foreground 後取 DINOv2 特徵）；代表特徵與門檻沿用
sample_ops.recompute_class_prototype。所有資料庫寫入在最後一次交易完成，失敗時整批不寫入。
"""

from __future__ import annotations

import io
import shutil
import threading
import time
import zipfile
from collections.abc import Callable
from pathlib import Path, PurePosixPath

from PIL import Image
from sqlalchemy.orm import Session, sessionmaker

from app.applog import log_error, log_event
from app.config import get_settings
from app.db.models import Dataset, PartClass, SampleImage
from app.services.inspection_classify import commit_and_log
from app.services.sample_ops import recompute_class_prototype
from app.services.vision_db import get_active_image_model_name, get_vector_models
from app.vision.embed import extract_embeddings, tight_crop_foreground

BATCH_SIZE = 32
_import_lock = threading.Lock()
_running: set[int] = set()

# 每個類別：(資料夾名稱, [(副檔名, 讀取位元組的函式)])
ClassSource = tuple[str, list[tuple[str, Callable[[], bytes]]]]


class ImportFailed(RuntimeError):
    """匯入失敗且訊息為可直接顯示的白話中文原因。"""


def running_import_ids() -> set[int]:
    """本行程中排隊或執行中的匯入資料集編號。"""
    return set(_running)


def dataset_samples_dir(dataset_id: int) -> Path:
    """資料集樣本影像存放目錄（data/samples/ds<編號>）。"""
    return get_settings().data_path / "samples" / f"ds{int(dataset_id)}"


def folder_sources(groups: dict[str, list[Path]]) -> list[ClassSource]:
    """伺服器資料夾 → 類別來源清單。"""
    return [(label, [(p.suffix.lower(), p.read_bytes) for p in files]) for label, files in groups.items()]


def zip_sources(zf: zipfile.ZipFile, groups: dict[str, list[str]]) -> list[ClassSource]:
    """zip 成員 → 類別來源清單（直接從壓縮檔讀取，不解壓到暫存目錄）。"""
    return [
        (label, [(PurePosixPath(n.replace("\\", "/")).suffix.lower(), (lambda n=n: zf.read(n))) for n in names])
        for label, names in groups.items()
    ]


def _embed_class(model_name: str, files, dest_dir: Path, rel_dir: str) -> tuple[list[tuple[str, list[float]]], int]:
    """複製可讀取的影像並計算特徵；回傳 [(相對路徑, 向量)] 與略過張數。"""
    kept: list[tuple[str, list[float]]] = []
    skipped = 0
    dest_dir.mkdir(parents=True, exist_ok=True)
    for start in range(0, len(files), BATCH_SIZE):
        crops, rels = [], []
        for idx, (ext, read) in enumerate(files[start : start + BATCH_SIZE], start=start + 1):
            try:
                raw = read()
                with Image.open(io.BytesIO(raw)) as im:
                    crops.append(tight_crop_foreground(im.convert("RGB"), thr=25, margin=0.05))
            except Exception:  # 壞檔或格式不符：略過並計數
                skipped += 1
                continue
            name = f"{idx:05d}{ext}"
            (dest_dir / name).write_bytes(raw)
            rels.append(f"{rel_dir}/{name}")
        if crops:
            vecs = extract_embeddings(crops, model_name=model_name)
            kept.extend((rel, vec.tolist()) for rel, vec in zip(rels, vecs))
    return kept, skipped


def _write_classes(db: Session, ds: Dataset, model_name: str, embedded) -> list[tuple[str, object, str]]:
    sample_tbl, _p, _d = get_vector_models(model_name)
    logs: list[tuple[str, object, str]] = []
    for label, rows in embedded:
        pc = PartClass(status="active", dataset_id=int(ds.dataset_id), source_label=label)
        db.add(pc)
        db.flush()
        logs.append(("part_class", int(pc.class_id), "insert"))
        for rel, vec in rows:
            sm = SampleImage(class_id=int(pc.class_id), file_path=rel, source="dataset")
            db.add(sm)
            db.flush()
            db.add(sample_tbl(sample_id=int(sm.sample_id), embedding=vec))
            logs.append(("sample_image", int(sm.sample_id), "insert"))
        db.flush()
        recompute_class_prototype(db, int(pc.class_id), model_name, logs)
    return logs


def _import(sf: sessionmaker[Session], dataset_id: int, sources: list[ClassSource]) -> str:
    from app.services.model_activation import is_image_recompute_in_progress

    with sf() as db:
        model_name = get_active_image_model_name(db)
    base = dataset_samples_dir(dataset_id)
    embedded, skipped, empty_classes = [], 0, 0
    for idx, (label, files) in enumerate(sources, start=1):
        rel_dir = f"samples/ds{dataset_id}/{idx:03d}"
        rows, sk = _embed_class(model_name, files, base / f"{idx:03d}", rel_dir)
        skipped += sk
        if rows:
            embedded.append((label, rows))
        else:
            empty_classes += 1
    if not embedded:
        raise ImportFailed("沒有任何可讀取的影像，未建立類別")
    with sf() as db:
        if is_image_recompute_in_progress() or get_active_image_model_name(db) != model_name:
            raise ImportFailed("匯入期間更換了影像特徵模型，請刪除此資料集後重新匯入")
        ds = db.get(Dataset, dataset_id)
        if ds is None:
            raise ImportFailed("資料集已被刪除")
        logs = _write_classes(db, ds, model_name, embedded)
        sample_total = sum(len(rows) for _l, rows in embedded)
        msg = f"已匯入 {len(embedded)} 個類別、{sample_total} 張樣本"
        if skipped:
            msg += f"，略過 {skipped} 張無法讀取的影像"
        if empty_classes:
            msg += f"，{empty_classes} 個類別沒有可讀取的影像已略過"
        ds.status, ds.status_message = "ready", msg
        logs.append(("dataset", dataset_id, "update"))
        commit_and_log(db, logs)
    return msg


def _mark_failed(sf: sessionmaker[Session], dataset_id: int, message: str) -> None:
    with sf() as db:
        ds = db.get(Dataset, dataset_id)
        if ds is not None:
            ds.status, ds.status_message = "failed", message
            commit_and_log(db, [("dataset", dataset_id, "update")])


def run_dataset_import(
    sf: sessionmaker[Session],
    dataset_id: int,
    open_sources: Callable[[], tuple[list[ClassSource], Callable[[], None]]],
) -> None:
    """背景執行匯入（同時間只跑一個）；open_sources 回傳來源與收尾函式（例如關閉並刪除暫存 zip）。"""
    _running.add(int(dataset_id))
    with _import_lock:
        t0 = time.perf_counter()
        close: Callable[[], None] = lambda: None
        try:
            sources, close = open_sources()
            msg = _import(sf, dataset_id, sources)
            log_event("job.dataset_import.done", {"dataset_id": dataset_id}, {"message": msg}, (time.perf_counter() - t0) * 1000)
        except Exception as exc:
            shutil.rmtree(dataset_samples_dir(dataset_id), ignore_errors=True)
            reason = str(exc) if isinstance(exc, ImportFailed) else f"匯入失敗：系統處理時發生錯誤（{type(exc).__name__}）"
            log_error("job.dataset_import.error", {"dataset_id": dataset_id}, exc, (time.perf_counter() - t0) * 1000)
            try:
                _mark_failed(sf, dataset_id, reason)
            except Exception as mark_exc:  # 資料集列可能已被刪除
                log_error("job.dataset_import.mark_failed", {"dataset_id": dataset_id}, mark_exc, 0)
        finally:
            close()
            _running.discard(int(dataset_id))
