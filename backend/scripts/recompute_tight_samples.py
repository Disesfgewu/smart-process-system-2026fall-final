"""原地重算樣本與 1-NN LOO 門檻；每個模型原子提交，不改動任何編號。"""
from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image
from sqlalchemy import select

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.applog import log_event, request_id_var, setup_logging
from app.config import get_settings
from app.db.models import SampleImage
from app.db.session import get_session_factory
from app.services.inspection_classify import commit_and_log
from app.services.sample_ops import recompute_class_prototype
from app.services.vision_db import get_vector_models
from app.vision.embed import extract_embeddings, tight_crop_foreground
from app.vision.registry import unload_all


def main() -> None:
    setup_logging()
    token = request_id_var.set("job-recompute-tight-samples")
    try:
        root = get_settings().data_path
        for name in ("dinov2_vits14", "dinov2_vitb14"):
            unload_all()
            sample_tbl, _, _ = get_vector_models(name)
            with get_session_factory()() as db:
                samples = db.execute(select(SampleImage).order_by(SampleImage.sample_id)).scalars().all()
                log_event("job.tight_samples.start", {"model": name}, {"samples": len(samples)}, 0)
                pending = []
                for start in range(0, len(samples), 24):
                    batch = samples[start:start + 24]
                    images = []
                    for sample in batch:
                        with Image.open(root / sample.file_path) as raw:
                            img = raw.convert("RGB")
                            images.append(tight_crop_foreground(img, thr=25, margin=0.05))
                    vecs = extract_embeddings(images, model_name=name, batch_size=24)
                    for sample, vec in zip(batch, vecs):
                        row = db.get(sample_tbl, sample.sample_id)
                        action = "insert" if row is None else "update"
                        if row is None:
                            db.add(sample_tbl(sample_id=sample.sample_id, embedding=vec.tolist()))
                        else:
                            row.embedding = vec.tolist()
                        pending.append((sample_tbl.__tablename__, int(sample.sample_id), action))
                    db.flush()
                    log_event("job.tight_samples.progress", {"model": name},
                              {"done": min(start + 24, len(samples)), "total": len(samples)}, 0)
                for cid in sorted({int(s.class_id) for s in samples}):
                    recompute_class_prototype(db, cid, name, pending)
                commit_and_log(db, pending)
                log_event("job.tight_samples.finish", {"model": name},
                          {"samples": len(samples), "classes": len({s.class_id for s in samples})}, 0)
    except Exception:
        log_event("job.tight_samples.failed", {}, {"status": "rolled_back_current_model"}, 0)
        raise
    finally:
        unload_all()
        request_id_var.reset(token)


if __name__ == "__main__":
    main()
