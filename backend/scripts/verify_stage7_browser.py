"""階段 7 Playwright 真實瀏覽器端對端驗證腳本（SPEC 5.6、7.4、8.6）。"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path
from uuid import uuid4

from PIL import Image
from playwright.sync_api import sync_playwright
from sqlalchemy import func, select

BACKEND_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND_DIR.parent
sys.path.insert(0, str(BACKEND_DIR))

from app.applog import request_id_var  # noqa: E402
from app.config import get_settings  # noqa: E402
from app.db.models import (  # noqa: E402
    Candidate,
    CandidateImage,
    ClassPrototypeVits14,
    Detection,
    DetectionEmbeddingVits14,
    ExpectedList,
    Inspection,
    PartClass,
    SampleImage,
    UploadedImage,
)
from app.db.session import get_session_factory  # noqa: E402
from app.services.inspection_classify import commit_and_log  # noqa: E402
from app.services.vision_db import get_active_image_model_name, load_active_prototypes  # noqa: E402
from app.vision.cluster import find_nearest_known  # noqa: E402
from app.vision.embed import extract_embedding  # noqa: E402
from tests.stage5_helpers import (  # noqa: E402
    cleanup_added_sample,
    cleanup_created_class,
    cleanup_uploaded_image_and_deps,
)

SCREENSHOT_DIR = REPO_ROOT / "docs/evidence/screenshots"
FRONTEND_URL = "http://127.0.0.1:28402/#/candidates"


def _copy_scene_and_detect(
    db,
    src_rel: str,
    bboxes: list[tuple[int, int, int, int]],
    list_id: int | None,
) -> tuple[int, Path, list[int], list[list[float]]]:
    settings = get_settings()
    uploads_dir = settings.data_path / "uploads"
    uploads_dir.mkdir(parents=True, exist_ok=True)
    rel_path = f"uploads/s7_e2e_{uuid4().hex[:8]}.png"
    full_path = settings.data_path / rel_path
    shutil.copyfile(settings.data_path / src_rel, full_path)

    with Image.open(full_path) as raw_im:
        rgb = raw_im.convert("RGB")
        w, h = rgb.size
        vecs: list[list[float]] = []
        for bx, by, bw, bh in bboxes:
            crop = rgb.crop((bx, by, bx + bw, by + bh))
            vecs.append(extract_embedding(crop, model_name="dinov2_vits14").tolist())

    pending_logs: list[tuple[str, object, str]] = []
    img = UploadedImage(file_path=rel_path, width=w, height=h)
    db.add(img)
    db.flush()
    pending_logs.append(("uploaded_image", int(img.image_id), "insert"))

    insp = Inspection(image_id=int(img.image_id), list_id=list_id, result="mismatch")
    db.add(insp)
    db.flush()
    pending_logs.append(("inspection", int(insp.inspection_id), "insert"))

    det_ids: list[int] = []
    for (bx, by, bw, bh), vec in zip(bboxes, vecs):
        det = Detection(
            inspection_id=int(insp.inspection_id),
            class_id=None,
            decision="unseen",
            similarity=0.52,
            bbox_x=bx,
            bbox_y=by,
            bbox_w=bw,
            bbox_h=bh,
            mask_path=None,
            find_mode="all",
        )
        db.add(det)
        db.flush()
        did = int(det.detection_id)
        det_ids.append(did)
        pending_logs.append(("detection", did, "insert"))
        db.add(DetectionEmbeddingVits14(detection_id=did, embedding=vec))
        pending_logs.append(("detection_embedding_vits14", did, "insert"))

    commit_and_log(db, pending_logs)
    return int(img.image_id), full_path, det_ids, vecs


def _create_cand_from_dets(db, det_ids: list[int], nearest_cid: int | None, nearest_sim: float) -> int:
    cand = Candidate(
        status="pending",
        nearest_class_id=nearest_cid,
        nearest_similarity=round(nearest_sim, 4),
    )
    db.add(cand)
    db.flush()
    cid = int(cand.candidate_id)
    pending_logs: list[tuple[str, object, str]] = [("candidate", cid, "insert")]
    for did in det_ids:
        db.add(CandidateImage(candidate_id=cid, detection_id=did))
        pending_logs.append(("candidate_image", f"{cid}:{did}", "insert"))
    commit_and_log(db, pending_logs)
    return cid


def main() -> None:
    SCREENSHOT_DIR.mkdir(parents=True, exist_ok=True)
    tok = request_id_var.set("stage7-browser-r1")
    sf = get_session_factory()
    created_imgs: list[tuple[int, Path]] = []
    cand_a: int | None = None
    cand_b: int | None = None

    try:
        with sf() as db:
            model_name = get_active_image_model_name(db)
            prototypes = load_active_prototypes(db, model_name)
            w2 = db.execute(select(ExpectedList).where(ExpectedList.code == "W-0002")).scalars().first()
            w2_id = int(w2.list_id) if w2 is not None else None

            # Cand C (oldest): reject target
            img_c, path_c, dets_c, vecs_c = _copy_scene_and_detect(
                db, "tless/test_primesense/000002/rgb/000024.png", [(250, 160, 140, 140)], None
            )
            created_imgs.append((img_c, path_c))
            nc, ns = find_nearest_known(vecs_c[0], prototypes)
            cand_c = _create_cand_from_dets(db, dets_c, nc, ns)

            # Cand B (middle, 2 photos): merge target
            img_b1, path_b1, dets_b1, vecs_b1 = _copy_scene_and_detect(
                db,
                "tless/test_primesense/000002/rgb/000013.png",
                [(200, 140, 130, 130), (360, 210, 120, 120)],
                None,
            )
            created_imgs.append((img_b1, path_b1))
            nb, nbs = find_nearest_known(vecs_b1[0], prototypes)
            cand_b = _create_cand_from_dets(db, dets_b1, nb, nbs)

            # Cand A (newest, top row, W-0002): approve target
            img_a, path_a, dets_a, vecs_a = _copy_scene_and_detect(
                db, "tless/test_primesense/000002/rgb/000003.png", [(210, 150, 150, 150)], w2_id
            )
            created_imgs.append((img_a, path_a))
            na, nas = find_nearest_known(vecs_a[0], prototypes)
            cand_a = _create_cand_from_dets(db, dets_a, na, nas)

            print(f"Seeded candidates: A={cand_a}, B={cand_b}, C={cand_c}")

        with sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page(viewport={"width": 1440, "height": 960})
            console_errors: list[str] = []
            page_errors: list[str] = []
            page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)
            page.on("pageerror", lambda err: page_errors.append(str(err)))

            page.goto(FRONTEND_URL, wait_until="networkidle")
            page.get_by_role("tab", name="待核准 3").wait_for(timeout=15000)
            page.locator(".candidate-detail-card").wait_for(timeout=15000)
            page.wait_for_timeout(400)
            page.screenshot(path=str(SCREENSHOT_DIR / "stage-7-pending-list.png"), full_page=True)

            # 1. Approve Cand A
            page.locator(".candidate-actions-primary").click()
            page.get_by_role("alertdialog").wait_for(timeout=5000)
            page.screenshot(path=str(SCREENSHOT_DIR / "stage-7-confirm-dialog.png"), full_page=True)
            page.get_by_role("button", name="確定建立").click()
            page.locator(".candidate-decision-note").filter(has_text="已核准，建立為類別").wait_for(timeout=15000)
            page.get_by_role("tab", name="已建立 1").wait_for(timeout=10000)
            page.screenshot(path=str(SCREENSHOT_DIR / "stage-7-approved.png"), full_page=True)

            # 2. Merge Cand B (2 photos)
            page.get_by_role("button", name="新零件候選（2 張照片）").click()
            page.locator(".candidate-detail-code").filter(has_text=f"N-{cand_b:04d}").wait_for(timeout=10000)
            page.locator(".candidate-actions-row button").first.click()
            page.get_by_role("button", name="確定併入").click()
            page.locator(".candidate-decision-note").filter(has_text="已併入類別").wait_for(timeout=15000)
            page.get_by_role("tab", name="未建立 1").wait_for(timeout=10000)
            page.screenshot(path=str(SCREENSHOT_DIR / "stage-7-merged.png"), full_page=True)

            # 3. Reject Cand C & verify empty pending tab
            page.locator(".candidate-row-btn").filter(has_text="來自現場檢驗照片").click()
            page.locator(".candidate-detail-code").filter(has_text=f"N-{cand_c:04d}").wait_for(timeout=10000)
            page.get_by_role("button", name="不建立").click()
            page.get_by_role("button", name="確定不建立").click()
            page.locator(".candidate-decision-note").filter(has_text="已選擇不建立").wait_for(timeout=15000)
            page.get_by_role("tab", name="待核准 0").wait_for(timeout=10000)
            page.get_by_role("tab", name="待核准 0").click()
            page.locator(".candidate-empty-card").wait_for(timeout=10000)
            page.screenshot(path=str(SCREENSHOT_DIR / "stage-7-rejected-empty.png"), full_page=True)

            # 4. Verify other tabs show real persisted records
            page.get_by_role("tab", name="已建立 1").click()
            page.locator(".candidate-row-btn").first.wait_for(timeout=10000)
            page.get_by_role("tab", name="未建立 2").click()
            page.locator(".candidate-row-btn").nth(1).wait_for(timeout=10000)
            assert page.locator(".candidate-row-btn").count() == 2
            page.get_by_role("tab", name="全部").click()
            page.locator(".candidate-row-btn").nth(2).wait_for(timeout=10000)
            assert page.locator(".candidate-row-btn").count() >= 3

            assert not console_errors, f"Console errors: {console_errors}"
            assert not page_errors, f"Page errors: {page_errors}"
            browser.close()
    finally:
        with sf() as db:
            ca = db.get(Candidate, cand_a) if cand_a is not None else None
            cb = db.get(Candidate, cand_b) if cand_b is not None else None
            created_class_id = int(ca.result_class_id) if (ca is not None and ca.result_class_id is not None) else None
            merged_class_id = int(cb.result_class_id) if (cb is not None and cb.result_class_id is not None) else None
            merged_sample_ids = (
                [
                    int(sid)
                    for sid in db.execute(
                        select(SampleImage.sample_id)
                        .where(SampleImage.class_id == merged_class_id, SampleImage.source == "user")
                        .order_by(SampleImage.sample_id.asc())
                    )
                    .scalars()
                    .all()
                ]
                if merged_class_id is not None
                else []
            )
            proto = db.get(ClassPrototypeVits14, merged_class_id) if merged_class_id is not None else None
            print(f"Verified DB: approved class={created_class_id}, merged class={merged_class_id} sample_count={proto.sample_count if proto else None}, new_samples={merged_sample_ids}")

            if created_class_id is not None:
                cleanup_created_class(db, created_class_id)
            if merged_class_id is not None:
                for sid in merged_sample_ids:
                    cleanup_added_sample(db, sid, merged_class_id)
            for img_id, fpath in created_imgs:
                cleanup_uploaded_image_and_deps(db, img_id, fpath)

            active_cls = int(db.execute(select(func.count()).select_from(PartClass).where(PartClass.status == "active")).scalar_one())
            samples = int(db.execute(select(func.count()).select_from(SampleImage)).scalar_one())
            cands = int(db.execute(select(func.count()).select_from(Candidate)).scalar_one())
            insps = int(db.execute(select(func.count()).select_from(Inspection)).scalar_one())
            print(f"Restored baseline: active_cls={active_cls}, samples={samples}, cands={cands}, insps={insps}")
            assert active_cls == 24 and samples == 576 and cands == 0 and insps == 1
        request_id_var.reset(tok)


if __name__ == "__main__":
    main()
