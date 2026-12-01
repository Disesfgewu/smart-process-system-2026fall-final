"""Offline unit and PostgreSQL integration tests for src.services.seeding."""

from __future__ import annotations

import hashlib
import io
import json
import shutil
from pathlib import Path

import httpx
import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import pydantic
import pytest
from PIL import Image

from src.core.config import Settings
from src.core.errors import BackendError, NotFoundError, ValidationError
from src.db.repos import Repositories
from src.schemas.common import BBox, RiskLevel, SessionStatus, SliceRole
from src.schemas.inspection import SliceRecord
from src.schemas.skill import parse_skill_md
from src.services.embedding import HashEmbedder
from src.services.seeding import (
    SOURCES,
    TL_CAXTON_TEACHING_BBOX,
    MvtecLocoSource,
    TlCaxtonSource,
    allocate_slice_counts,
    fetch_default_docs,
    load_manifest,
    seed,
)
from src.services.skills import audit
from tests.helpers import FIXTURE_PARQUET, stage_ai4i_fixture


def _load_fixture_rows() -> list[tuple[bytes, float]]:
    table = pq.read_table(FIXTURE_PARQUET)
    return [
        (entry["bytes"], float(flow))
        for entry, flow in zip(
            table["image"].to_pylist(), table["flow_rate"].to_pylist(), strict=True
        )
    ]


def _build_loco_dir_from_fixture(
    root: Path,
    *,
    train_good_count: int = 18,
    test_good_count: int = 12,
    defect_count: int = 13,
    mask_box: tuple[int, int, int, int] = (40, 60, 140, 220),
    upscale_to: tuple[int, int] | None = None,
    include_corrupt_and_dup: bool = False,
) -> Path:
    rows = _load_fixture_rows()
    train_good_dir = root / "train" / "good"
    test_good_dir = root / "test" / "good"
    anom_dir = root / "test" / "logical_anomalies"
    gt_root = root / "ground_truth" / "logical_anomalies"
    train_good_dir.mkdir(parents=True, exist_ok=True)
    test_good_dir.mkdir(parents=True, exist_ok=True)
    anom_dir.mkdir(parents=True, exist_ok=True)
    gt_root.mkdir(parents=True, exist_ok=True)
    (root / "license.txt").write_text("CC BY-NC-SA 4.0 test copy\n", encoding="utf-8")

    # Derive distinct real-photo variants via lossless orientation transforms when >24 needed.
    transforms = (
        None,
        Image.Transpose.FLIP_LEFT_RIGHT,
        Image.Transpose.FLIP_TOP_BOTTOM,
        Image.Transpose.ROTATE_180,
    )

    def _save_fixture_variant(index: int, dest: Path) -> tuple[int, int]:
        raw = rows[index % len(rows)][0]
        transform = transforms[index // len(rows)]
        with Image.open(io.BytesIO(raw)) as im:
            rgb = im.convert("RGB")
            if transform is not None:
                rgb = rgb.transpose(transform)
            if upscale_to is not None:
                rgb = rgb.resize(upscale_to, Image.Resampling.BILINEAR)
            rgb.save(dest, format="PNG")
            return rgb.size

    cursor = 0
    for i in range(train_good_count):
        _save_fixture_variant(cursor, train_good_dir / f"{i:03d}.png")
        cursor += 1

    for i in range(test_good_count):
        _save_fixture_variant(cursor, test_good_dir / f"{i:03d}.png")
        cursor += 1

    x1, y1, x2, y2 = mask_box
    for j in range(defect_count):
        img_size = _save_fixture_variant(cursor, anom_dir / f"{j:03d}.png")
        cursor += 1
        mask_arr = np.zeros((img_size[1], img_size[0]), dtype=np.uint8)
        mask_arr[y1:y2, x1:x2] = 255
        mask_dir = gt_root / f"{j:03d}"
        mask_dir.mkdir(parents=True, exist_ok=True)
        Image.fromarray(mask_arr, mode="L").save(mask_dir / "000.png", format="PNG")

    if include_corrupt_and_dup:
        (train_good_dir / "998_corrupt.png").write_bytes(b"corrupted-png-bytes")
        shutil.copyfile(train_good_dir / "000.png", test_good_dir / "999_dup.png")

    return root


def test_slice_domain_models() -> None:
    assert [r.value for r in SliceRole] == ["reference", "teaching", "holdout"]

    rec = SliceRecord(
        asset_code="am-teach-01",
        process_type="am",
        image_path=Path("storage/images/am-teach-01.jpg"),
        flow_rate_pct=180.0,
        truth=SessionStatus.DEFECT,
        defect_name="over-extrusion",
        role=SliceRole.TEACHING,
        teaching_bbox=BBox(x1=10, y1=20, x2=80, y2=90),
    )
    restored = SliceRecord.model_validate(rec.model_dump(mode="json"))
    assert restored == rec

    with pytest.raises(pydantic.ValidationError):
        SliceRecord(
            asset_code="bad-truth",
            process_type="am",
            image_path=Path("x.jpg"),
            truth=SessionStatus.PENDING,
            role=SliceRole.HOLDOUT,
        )

    with pytest.raises(pydantic.ValidationError):
        SliceRecord(
            asset_code="bad-bbox-role",
            process_type="am",
            image_path=Path("x.jpg"),
            truth=SessionStatus.DEFECT,
            role=SliceRole.HOLDOUT,
            teaching_bbox=BBox(x1=10, y1=20, x2=80, y2=90),
        )


def test_allocate_slice_counts_full_and_proportional_reduction() -> None:
    # Full 5.6 targets when enough rows exist.
    assert allocate_slice_counts(
        50,
        50,
        target_reference=8,
        target_holdout_good=6,
        target_teaching=1,
        target_holdout_defect=6,
    ) == (8, 6, 1, 6)
    assert allocate_slice_counts(
        20,
        20,
        target_reference=4,
        target_holdout_good=3,
        target_teaching=1,
        target_holdout_defect=3,
    ) == (4, 3, 1, 3)

    # Proportional reduction on smaller fixture counts.
    assert allocate_slice_counts(
        10,
        10,
        target_reference=8,
        target_holdout_good=6,
        target_teaching=1,
        target_holdout_defect=6,
    ) == (6, 4, 1, 6)
    assert allocate_slice_counts(
        5,
        4,
        target_reference=8,
        target_holdout_good=6,
        target_teaching=1,
        target_holdout_defect=6,
    ) == (3, 2, 1, 3)

    with pytest.raises(ValidationError):
        allocate_slice_counts(
            0,
            5,
            target_reference=4,
            target_holdout_good=3,
            target_teaching=1,
            target_holdout_defect=3,
        )


def test_tl_caxton_records_cleaning_rules_roles_and_determinism(tmp_path: Path) -> None:
    cache_dir = tmp_path / "tl-caxton"
    cache_dir.mkdir()
    shutil.copyfile(FIXTURE_PARQUET, cache_dir / "tl_caxton_sample.parquet")

    source = TlCaxtonSource(seed=42)
    recs_first = source.records(cache_dir)
    recs_second = TlCaxtonSource(seed=42).records(cache_dir)

    assert len(recs_first) == len(recs_second)
    for r1, r2 in zip(recs_first, recs_second, strict=True):
        assert r1 == r2

    # Fixture has 10 good, 10 over, 4 under -> 4 under dropped;
    # reduced slice: 6 ref + 4 holdout good + 1 teach + 6 holdout defect = 17.
    assert source.last_stats["dropped_under"] == 4
    assert source.last_stats["clean_good"] == 10
    assert source.last_stats["clean_over"] == 10

    ref_recs = [r for r in recs_first if r.role == SliceRole.REFERENCE]
    teach_recs = [r for r in recs_first if r.role == SliceRole.TEACHING]
    ho_recs = [r for r in recs_first if r.role == SliceRole.HOLDOUT]
    assert len(ref_recs) == 6
    assert len(teach_recs) == 1
    assert sum(1 for r in ho_recs if r.truth == SessionStatus.GOOD) == 4
    assert sum(1 for r in ho_recs if r.truth == SessionStatus.DEFECT) == 6
    assert teach_recs[0].teaching_bbox == TL_CAXTON_TEACHING_BBOX

    seen_hashes: set[str] = set()
    for rec in recs_first:
        assert rec.process_type == "am"
        assert rec.flow_rate_pct is not None
        assert rec.flow_rate_pct >= 90.0
        if rec.truth == SessionStatus.GOOD:
            assert 90.0 <= rec.flow_rate_pct <= 110.0
            assert rec.defect_name is None
        else:
            assert rec.flow_rate_pct > 110.0
            assert rec.defect_name == "over-extrusion"

        if rec.role == SliceRole.TEACHING:
            assert rec.teaching_bbox is not None
        else:
            assert rec.teaching_bbox is None

        raw = rec.image_path.read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        assert digest not in seen_hashes
        seen_hashes.add(digest)
        with Image.open(rec.image_path) as img:
            assert img.size == (350, 350)


def test_tl_caxton_rejects_corrupt_duplicate_wrong_size_and_dark_rows(tmp_path: Path) -> None:
    orig_table = pq.read_table(FIXTURE_PARQUET)
    cols = orig_table.to_pydict()
    base_bytes = cols["image"][0]["bytes"]

    # Derive wrong-size and darkened images directly from a real fixture image (no drawing).
    with Image.open(io.BytesIO(base_bytes)) as im:
        rgb = im.convert("RGB")
        small_buf = io.BytesIO()
        rgb.resize((200, 200), Image.Resampling.BILINEAR).save(small_buf, format="PNG")
        wrong_size_bytes = small_buf.getvalue()

        dark_arr = (np.asarray(rgb, dtype=np.float32) * 0.05).astype(np.uint8)
        dark_buf = io.BytesIO()
        Image.fromarray(dark_arr, mode="RGB").save(dark_buf, format="PNG")
        dark_bytes = dark_buf.getvalue()

    extra_rows = [
        ({"bytes": b"corrupt-image-data", "path": "corrupt.jpg"}, 100.0, 0, 0),
        ({"bytes": base_bytes, "path": "dup.jpg"}, 100.0, 0, 0),
        ({"bytes": wrong_size_bytes, "path": "small.png"}, 100.0, 0, 0),
        ({"bytes": dark_bytes, "path": "dark.png"}, 100.0, 0, 0),
    ]

    augmented = pa.table(
        {
            "image": cols["image"] + [r[0] for r in extra_rows],
            "flow_rate": cols["flow_rate"] + [r[1] for r in extra_rows],
            "nozzle_tip_x": cols["nozzle_tip_x"] + [r[2] for r in extra_rows],
            "nozzle_tip_y": cols["nozzle_tip_y"] + [r[3] for r in extra_rows],
        },
        schema=orig_table.schema,
    )
    cache_dir = tmp_path / "dirty-caxton"
    cache_dir.mkdir()
    pq.write_table(augmented, cache_dir / "dirty.parquet")

    source = TlCaxtonSource(seed=42)
    recs = source.records(cache_dir)

    assert source.last_stats["dropped_corrupt"] == 1
    assert source.last_stats["dropped_duplicate"] == 1
    assert source.last_stats["dropped_size"] == 1
    assert source.last_stats["dropped_dark"] == 1
    assert source.last_stats["clean_good"] == 10
    assert source.last_stats["clean_over"] == 10
    assert len(recs) == 17


def _resized_png_digest(path: Path, max_long_side: int) -> str:
    with Image.open(path) as img:
        rgb = img.convert("RGB")
        long_side = max(rgb.width, rgb.height)
        if long_side > max_long_side:
            scale = max_long_side / float(long_side)
            new_size = (max(1, round(rgb.width * scale)), max(1, round(rgb.height * scale)))
            rgb = rgb.resize(new_size, Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        rgb.save(buf, format="PNG")
        return hashlib.sha256(buf.getvalue()).hexdigest()


def test_mvtec_loco_records_full_slice_provenance_reduction_and_bbox(tmp_path: Path) -> None:
    # 1) Full 5.6 target counts (16 ref from train/good, 1 teach + 10+10 holdout from test/).
    loco_dir = _build_loco_dir_from_fixture(
        tmp_path / "loco_full",
        train_good_count=18,
        test_good_count=12,
        defect_count=13,
        mask_box=(40, 60, 140, 220),
        include_corrupt_and_dup=True,
    )
    source = MvtecLocoSource(seed=42, max_long_side=175)
    recs_1 = source.records(loco_dir)
    recs_2 = MvtecLocoSource(seed=42, max_long_side=175).records(loco_dir)
    assert recs_1 == recs_2

    assert source.last_stats["dropped_corrupt"] == 1
    assert source.last_stats["dropped_duplicate"] == 1
    assert len(recs_1) == 37  # 16 ref + 1 teach + 10 ho_good + 10 ho_defect

    ref_recs = [r for r in recs_1 if r.role == SliceRole.REFERENCE]
    teach_recs = [r for r in recs_1 if r.role == SliceRole.TEACHING]
    ho_recs = [r for r in recs_1 if r.role == SliceRole.HOLDOUT]
    assert len(ref_recs) == 16
    assert len(teach_recs) == 1
    assert sum(1 for r in ho_recs if r.truth == SessionStatus.GOOD) == 10
    assert sum(1 for r in ho_recs if r.truth == SessionStatus.DEFECT) == 10

    # Verify strict split provenance and zero overlap across roles.
    train_good_hashes = {
        _resized_png_digest(p, 175)
        for p in sorted((loco_dir / "train" / "good").glob("*.png"))
        if p.name != "998_corrupt.png"
    }
    test_good_hashes = {
        _resized_png_digest(p, 175)
        for p in sorted((loco_dir / "test" / "good").glob("*.png"))
        if p.name != "999_dup.png"
    }
    test_defect_hashes = {
        _resized_png_digest(p, 175)
        for p in sorted((loco_dir / "test" / "logical_anomalies").glob("*.png"))
    }
    assert train_good_hashes.isdisjoint(test_good_hashes)
    assert train_good_hashes.isdisjoint(test_defect_hashes)
    assert test_good_hashes.isdisjoint(test_defect_hashes)

    output_hashes: set[str] = set()
    for rec in recs_1:
        digest = hashlib.sha256(rec.image_path.read_bytes()).hexdigest()
        assert digest not in output_hashes
        output_hashes.add(digest)
        if rec.role == SliceRole.REFERENCE:
            assert digest in train_good_hashes
        elif rec.role == SliceRole.HOLDOUT and rec.truth == SessionStatus.GOOD:
            assert digest in test_good_hashes
        else:
            assert digest in test_defect_hashes

    assert teach_recs[0].teaching_bbox == BBox(x1=20, y1=30, x2=70, y2=110)
    for rec in recs_1:
        assert rec.process_type == "assembly"
        assert rec.flow_rate_pct is None
        with Image.open(rec.image_path) as im:
            assert im.size == (175, 175)

    # 2) Insufficient-sample reduction rule when fewer files exist than targets.
    loco_small = _build_loco_dir_from_fixture(
        tmp_path / "loco_small",
        train_good_count=5,
        test_good_count=4,
        defect_count=4,
    )
    small_recs = MvtecLocoSource(seed=42).records(loco_small)
    assert len([r for r in small_recs if r.role == SliceRole.REFERENCE]) == 5
    assert len([r for r in small_recs if r.role == SliceRole.TEACHING]) == 1
    assert sum(
        1 for r in small_recs if r.role == SliceRole.HOLDOUT and r.truth == SessionStatus.GOOD
    ) == 4
    assert sum(
        1 for r in small_recs if r.role == SliceRole.HOLDOUT and r.truth == SessionStatus.DEFECT
    ) == 3

    # Empty train/good raises ValidationError.
    empty_train_dir = _build_loco_dir_from_fixture(
        tmp_path / "loco_empty_train",
        train_good_count=0,
        test_good_count=2,
        defect_count=2,
    )
    with pytest.raises(ValidationError):
        MvtecLocoSource(seed=42).records(empty_train_dir)

    # 3) Default max_long_side=512 on rectangular 1024x512 images -> 512x256 (0.5x).
    loco_rect = _build_loco_dir_from_fixture(
        tmp_path / "loco_rect",
        train_good_count=3,
        test_good_count=2,
        defect_count=2,
        mask_box=(100, 50, 300, 150),
        upscale_to=(1024, 512),
    )
    rect_recs = MvtecLocoSource(seed=42).records(loco_rect)
    rect_teach = next(r for r in rect_recs if r.role == SliceRole.TEACHING)
    assert rect_teach.teaching_bbox == BBox(x1=50, y1=25, x2=150, y2=75)
    with Image.open(rect_teach.image_path) as im:
        assert im.size == (512, 256)


def test_fetch_with_mock_transport_caches_and_raises_backend_error(tmp_path: Path) -> None:
    sample_bytes = FIXTURE_PARQUET.read_bytes()
    rows = _load_fixture_rows()
    calls: list[str] = []

    def caxton_handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return httpx.Response(200, content=sample_bytes)

    caxton_dir = tmp_path / "fetch-caxton"
    caxton_src = TlCaxtonSource(transport=httpx.MockTransport(caxton_handler))
    caxton_src.fetch(caxton_dir)
    assert len(calls) == 2
    assert (caxton_dir / "train-00000-of-00001.parquet").is_file()
    assert (caxton_dir / "validation-00000-of-00001.parquet").is_file()

    # Second fetch skips already downloaded files.
    caxton_src.fetch(caxton_dir)
    assert len(calls) == 2

    # Failing transport raises BackendError.
    failing_src = TlCaxtonSource(
        transport=httpx.MockTransport(lambda _req: httpx.Response(503, text="down"))
    )
    with pytest.raises(BackendError):
        failing_src.fetch(tmp_path / "fail-caxton")

    # MVTec LOCO fetch via MockTransport.
    loco_calls: list[str] = []
    mask_buf = io.BytesIO()
    mask_arr = np.zeros((350, 350), dtype=np.uint8)
    mask_arr[50:150, 50:150] = 255
    Image.fromarray(mask_arr, mode="L").save(mask_buf, format="PNG")
    mask_bytes = mask_buf.getvalue()

    def loco_handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        loco_calls.append(url)
        if url.endswith("/tree/main/splicing_connectors/train/good"):
            return httpx.Response(
                200,
                json=[
                    {"type": "file", "path": f"splicing_connectors/train/good/{i:03d}.png"}
                    for i in range(25)
                ],
            )
        if url.endswith("/tree/main/splicing_connectors/test/good"):
            return httpx.Response(
                200,
                json=[
                    {"type": "file", "path": f"splicing_connectors/test/good/{i:03d}.png"}
                    for i in range(15)
                ],
            )
        if url.endswith("/tree/main/splicing_connectors/test/logical_anomalies"):
            return httpx.Response(
                200,
                json=[
                    {
                        "type": "file",
                        "path": f"splicing_connectors/test/logical_anomalies/{i:03d}.png",
                    }
                    for i in range(15)
                ],
            )
        if "/tree/main/splicing_connectors/ground_truth/logical_anomalies/" in url:
            stem = url.rsplit("/", 1)[-1]
            mask_path = f"splicing_connectors/ground_truth/logical_anomalies/{stem}/000.png"
            return httpx.Response(
                200,
                json=[{"type": "file", "path": mask_path}],
            )
        if url.endswith("license.txt"):
            return httpx.Response(200, text="CC BY-NC-SA 4.0\n")
        if "ground_truth" in url:
            return httpx.Response(200, content=mask_bytes)
        return httpx.Response(200, content=rows[0][0])

    loco_dir = tmp_path / "fetch-loco"
    loco_src = MvtecLocoSource(seed=42, transport=httpx.MockTransport(loco_handler))
    loco_src.fetch(loco_dir)
    first_count = len(loco_calls)
    assert (loco_dir / "license.txt").is_file()
    assert len(list((loco_dir / "train" / "good").glob("*.png"))) == 16
    assert len(list((loco_dir / "test" / "good").glob("*.png"))) == 10
    assert len(list((loco_dir / "test" / "logical_anomalies").glob("*.png"))) == 11
    gt_dirs = [p for p in (loco_dir / "ground_truth" / "logical_anomalies").iterdir() if p.is_dir()]
    assert len(gt_dirs) == 11
    loco_src.fetch(loco_dir)
    assert len(loco_calls) == first_count

    # Default docs download via MockTransport + skip on second call.
    doc_calls: list[str] = []

    def doc_handler(request: httpx.Request) -> httpx.Response:
        doc_calls.append(str(request.url))
        return httpx.Response(200, content=b"%PDF-1.4 mock content")

    docs_dir = tmp_path / "fetch-docs"
    fetch_default_docs(docs_dir, transport=httpx.MockTransport(doc_handler))
    assert len(doc_calls) == 2
    fetch_default_docs(docs_dir, transport=httpx.MockTransport(doc_handler))
    assert len(doc_calls) == 2


def test_seed_end_to_end_idempotent_and_no_truth_leak(
    repo: Repositories,
    test_database_url: str,
    tmp_path: Path,
) -> None:
    assert set(SOURCES.keys()) == {"tl-caxton", "mvtec-loco"}

    storage_dir = tmp_path / "storage"
    caxton_cache = storage_dir / "datasets" / "tl-caxton"
    caxton_cache.mkdir(parents=True)
    caxton_parquet = caxton_cache / "tl_caxton_sample.parquet"
    shutil.copyfile(FIXTURE_PARQUET, caxton_parquet)

    loco_cache = storage_dir / "datasets" / "mvtec-loco"
    _build_loco_dir_from_fixture(
        loco_cache,
        train_good_count=5,
        test_good_count=4,
        defect_count=4,
    )

    docs_dir = tmp_path / "docs"
    docs_dir.mkdir()
    (docs_dir / "am_guide.txt").write_text(
        (
            "Over-extrusion in fused filament fabrication occurs when volumetric flow rate "
            "exceeds nominal calibration above 110 percent, creating blobs near the nozzle.\f"
            "Assembly inspection for splicing connectors verifies wire insertion, clamp latch "
            "engagement, and connector color pairing before shipment.\f"
            "Reference baseline telemetry ranges are derived from verified good production runs "
            "using mean plus or minus three standard deviations.\f"
            "Audit logging records every automated and human-approved inspection action for "
            "quality traceability."
        ),
        encoding="utf-8",
    )

    ai4i_csv = stage_ai4i_fixture(storage_dir)
    settings = Settings(
        database_url=test_database_url, storage_dir=storage_dir, sop_dir=tmp_path / "no-sop"
    )
    embedder = HashEmbedder()
    sources = [TlCaxtonSource(seed=42), MvtecLocoSource(seed=42, max_per_class=4)]

    counts_1 = seed(settings, repo, embedder, sources=sources, docs_dir=docs_dir)

    expected_records = 17 + 13  # 17 tl-caxton (reduced) + 13 mvtec-loco (5 ref + 1 teach + 4+3 ho)
    assert counts_1["inspection_sessions"] == expected_records
    assert counts_1["sensor_telemetry"] == 17
    assert counts_1["rag_chunks"] == 4
    assert counts_1["skill_registry"] == 1
    assert counts_1["machine_readings"] == 29
    assert counts_1["maintenance_tickets"] == 0
    assert repo.count_machine_readings() == 29

    sessions = repo.list_sessions()
    assert len(sessions) == expected_records

    manifest = load_manifest(settings)
    assert set(manifest.keys()) == {s.asset_code for s in sessions}

    forbidden_leak_tokens = ("good", "defect", "over", "anomaly", "logical")
    for sess in sessions:
        meta = manifest[sess.asset_code]
        assert meta["truth"] in {"good", "defect"}
        assert meta["role"] in {"reference", "teaching", "holdout"}
        assert meta["source"] in {"tl-caxton", "mvtec-loco"}

        if meta["role"] == "reference":
            assert sess.status == SessionStatus.GOOD
            assert meta["teaching_bbox"] is None
        else:
            assert sess.status == SessionStatus.PENDING

        if meta["role"] == "teaching":
            assert meta["teaching_bbox"] is not None
        else:
            assert meta["teaching_bbox"] is None

        # Verify zero holdout ground-truth leakage in DB fields.
        if meta["role"] == "holdout":
            assert sess.status == SessionStatus.PENDING
            lowered = f"{sess.asset_code} {sess.image_uri}".lower()
            for token in forbidden_leak_tokens:
                assert token not in lowered

        readings = repo.list_readings(sess.session_id)
        if sess.process_type == "am":
            assert len(readings) == 1
            r = readings[0]
            assert r.flow_rate_pct is not None
            assert r.bed_temp_c is None
            assert r.z_offset_mm is None
            assert r.spindle_amp is None
        else:
            assert readings == []

    # RAG chunks searchable with Top-3.
    hits = repo.search_chunks(
        embedder.embed_text("over-extrusion volumetric flow rate above 110 percent"), top_k=3
    )
    assert len(hits) == 3
    assert "Over-extrusion" in hits[0].chunk.content_text

    # Base skill published, clean audit, and persisted to storage/skills/.
    skills = repo.list_skills()
    assert [s.spec.name for s in skills] == ["general-inspection"]
    base = skills[0]
    assert base.spec.risk_level == RiskLevel.L0
    assert base.spec.process_type is None
    assert base.spec.exemplar_id is None
    assert base.spec.rag_query
    assert audit(base.body_md) == []
    skill_file = storage_dir / "skills" / "general-inspection" / "SKILL.md"
    assert skill_file.is_file()
    parsed_spec, _ = parse_skill_md(skill_file.read_text(encoding="utf-8"))
    assert parsed_spec == base.spec

    # Re-running seed() is idempotent and preserves storage/datasets cache.
    counts_2 = seed(settings, repo, embedder, sources=sources, docs_dir=docs_dir)
    assert counts_2 == counts_1
    assert len(repo.list_sessions()) == expected_records
    assert len(repo.list_skills()) == 1
    assert caxton_parquet.is_file()
    assert ai4i_csv.is_file()
    assert repo.count_machine_readings() == 29
    assert (loco_cache / "license.txt").is_file()

    # load_manifest raises NotFoundError if missing.
    with pytest.raises(NotFoundError):
        load_manifest(Settings(database_url=test_database_url, storage_dir=tmp_path / "empty"))

    # Manifest file is valid JSON.
    raw_manifest = json.loads((storage_dir / "slice_manifest.json").read_text(encoding="utf-8"))
    assert raw_manifest == manifest


@pytest.mark.parametrize("bad_split", ["train/good", "test/good"])
@pytest.mark.parametrize(
    "malicious_path",
    [
        "splicing_connectors/../../../../escaped.png",
        "/etc/evil.png",
    ],
)
def test_mvtec_loco_fetch_rejects_path_traversal_and_absolute_paths(
    tmp_path: Path,
    bad_split: str,
    malicious_path: str,
) -> None:
    requested_urls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        requested_urls.append(url)
        if url.endswith(f"/tree/main/splicing_connectors/{bad_split}"):
            return httpx.Response(200, json=[{"type": "file", "path": malicious_path}])
        if "/tree/main/splicing_connectors/" in url:
            return httpx.Response(200, json=[])
        return httpx.Response(200, content=b"should-never-be-downloaded")

    workspace = tmp_path / "sandbox"
    cache_dir = workspace / "datasets" / "mvtec-loco"
    source = MvtecLocoSource(max_per_class=1, transport=httpx.MockTransport(handler))

    with pytest.raises(ValidationError):
        source.fetch(cache_dir)

    # No file download (/resolve/) requests may be issued for malicious paths.
    assert not any("/resolve/" in url for url in requested_urls)
    # Nothing created outside cache_dir.
    escaped_files = [
        p
        for p in tmp_path.rglob("*")
        if p.is_file() and not p.resolve().is_relative_to(cache_dir.resolve())
    ]
    assert escaped_files == []


def test_mvtec_loco_fetch_rejects_malicious_mask_path(tmp_path: Path) -> None:
    rows = _load_fixture_rows()
    requested_urls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        requested_urls.append(url)
        if url.endswith("/tree/main/splicing_connectors/train/good"):
            return httpx.Response(
                200,
                json=[{"type": "file", "path": "splicing_connectors/train/good/000.png"}],
            )
        if url.endswith("/tree/main/splicing_connectors/test/good"):
            return httpx.Response(
                200,
                json=[{"type": "file", "path": "splicing_connectors/test/good/000.png"}],
            )
        if url.endswith("/tree/main/splicing_connectors/test/logical_anomalies"):
            return httpx.Response(
                200,
                json=[
                    {"type": "file", "path": "splicing_connectors/test/logical_anomalies/000.png"}
                ],
            )
        if url.endswith("/tree/main/splicing_connectors/ground_truth/logical_anomalies/000"):
            return httpx.Response(
                200,
                json=[
                    {"type": "file", "path": "splicing_connectors/../../../../escaped_mask.png"}
                ],
            )
        if url.endswith("license.txt"):
            return httpx.Response(200, text="CC BY-NC-SA 4.0\n")
        return httpx.Response(200, content=rows[0][0])

    cache_dir = tmp_path / "datasets" / "mvtec-loco"
    source = MvtecLocoSource(max_per_class=1, transport=httpx.MockTransport(handler))

    with pytest.raises(ValidationError):
        source.fetch(cache_dir)

    assert not any("escaped_mask.png" in url for url in requested_urls)
    escaped_files = [
        p
        for p in tmp_path.rglob("*")
        if p.is_file() and not p.resolve().is_relative_to(cache_dir.resolve())
    ]
    assert escaped_files == []
