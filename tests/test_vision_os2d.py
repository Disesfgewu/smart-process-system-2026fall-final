"""Offline unit tests for Os2dBackend and OS2D source/weights helpers.

Requires no network access, no pretrained weights, and no torch/os2d installation.
"""

from __future__ import annotations

import io
import math
import subprocess
import sys
import tarfile
import types
from pathlib import Path
from typing import Any

import numpy as np
import pyarrow.parquet as pq
import pytest
from PIL import Image

from evoskill.domain import BBox
from evoskill.errors import BackendError, NotFoundError, ValidationError
from evoskill.vision import (
    BACKENDS,
    OS2D_COMMIT,
    OS2D_WEIGHTS_FILENAME,
    Os2dBackend,
    _patch_os2d_source,
    ensure_os2d_source,
    ensure_os2d_weights,
    get_backend,
)

FIXTURE_PARQUET = Path(__file__).resolve().parent / "fixtures" / "tl_caxton_sample.parquet"


def _extract_fixture_images(out_dir: Path, count: int = 4) -> list[Path]:
    table = pq.read_table(FIXTURE_PARQUET)
    images = table["image"].to_pylist()
    paths: list[Path] = []
    for idx, entry in enumerate(images[:count]):
        dest = out_dir / f"sample_{idx:02d}.jpg"
        dest.write_bytes(entry["bytes"])
        paths.append(dest)
    return paths


def _write_minimal_unpatched_os2d_tree(root: Path) -> None:
    model_py = root / "os2d" / "modeling" / "model.py"
    model_py.parent.mkdir(parents=True, exist_ok=True)
    model_py.write_text(
        "\n".join(
            [
                "checkpoint = torch.load(path)",
                "model_data = torch.load(init_affine_transform_path)",
                "model_data = torch.load(path)",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    head_py = root / "os2d" / "modeling" / "head.py"
    head_py.write_text(
        "\n".join(
            [
                '"""Each point has two coordinates: x \\in [-1, 1] and y \\in  [-1,1]."""',
                "y_grid, x_grid = torch.meshgrid("
                " torch.arange(template_fm_size.h), torch.arange(template_fm_size.w) )",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    logger_py = root / "os2d" / "utils" / "logger.py"
    logger_py.parent.mkdir(parents=True, exist_ok=True)
    logger_py.write_text(
        'eval_pattern = f"mAP@0.50\\s({numeric_const_pattern})"\n',
        encoding="utf-8",
    )


def _install_stub_torch_modules(monkeypatch: pytest.MonkeyPatch) -> None:
    torch_mod = types.ModuleType("torch")
    tv_mod = types.ModuleType("torchvision")
    yacs_mod = types.ModuleType("yacs")
    yacs_cfg_mod = types.ModuleType("yacs.config")
    yacs_mod.config = yacs_cfg_mod  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "torch", torch_mod)
    monkeypatch.setitem(sys.modules, "torchvision", tv_mod)
    monkeypatch.setitem(sys.modules, "yacs", yacs_mod)
    monkeypatch.setitem(sys.modules, "yacs.config", yacs_cfg_mod)


def test_os2d_registered_and_lazy_import_isolated() -> None:
    assert "os2d" in BACKENDS
    probe = (
        "import sys, evoskill.vision, evoskill.mcp_server; "
        "mods = ('torch', 'torchvision', 'yacs', 'os2d', 'faiss'); "
        "loaded = [m for m in mods if m in sys.modules]; "
        "assert loaded == [], loaded"
    )
    subprocess.run([sys.executable, "-c", probe], check=True, capture_output=True, text=True)


def test_os2d_selects_highest_score_and_maps_coords_to_orig_pixels(tmp_path: Path) -> None:
    images = _extract_fixture_images(tmp_path, count=2)
    # Create a non-square query (512x256) from the real fixture image to verify sx != sy scaling.
    nonsquare_query = tmp_path / "query_512x256.png"
    with Image.open(images[0]) as img:
        img.convert("RGB").resize((512, 256), Image.Resampling.BILINEAR).save(nonsquare_query)
    exemplar = images[1]

    # Detector runs on (det_w=1024, det_h=128) => sx = 0.5, sy = 2.0.
    # Unordered boxes: index 1 has the highest raw score (0.85).
    def fake_detector(q: Path, ex: Path) -> tuple[np.ndarray, np.ndarray, tuple[int, int]]:
        assert q == nonsquare_query
        assert ex == exemplar
        boxes = np.array(
            [
                [10.0, 10.0, 50.0, 40.0],
                [201.4, 30.2, 401.2, 90.6],
                [600.0, 20.0, 800.0, 100.0],
            ],
            dtype=np.float32,
        )
        scores = np.array([0.42, 0.85, 0.61], dtype=np.float32)
        return boxes, scores, (1024, 128)

    backend = Os2dBackend(detector=fake_detector)
    bbox, score = backend.locate(nonsquare_query, exemplar, threshold=0.5)

    # Expected: x1=floor(201.4*0.5)=100, y1=floor(30.2*2)=60,
    #           x2=ceil(401.2*0.5)=201,  y2=ceil(90.6*2)=182.
    assert bbox == BBox(x1=100, y1=60, x2=201, y2=182)
    assert math.isclose(score, 0.85, abs_tol=1e-6)


def test_os2d_clamps_out_of_bounds_coordinates(tmp_path: Path) -> None:
    images = _extract_fixture_images(tmp_path, count=2)
    query, exemplar = images[0], images[1]  # 350x350

    def fake_detector(_q: Path, _ex: Path) -> tuple[np.ndarray, np.ndarray, tuple[int, int]]:
        boxes = np.array([[-25.0, -10.0, 900.0, 850.0]], dtype=np.float32)
        scores = np.array([0.75], dtype=np.float32)
        return boxes, scores, (700, 700)

    backend = Os2dBackend(detector=fake_detector)
    bbox, score = backend.locate(query, exemplar, threshold=0.5)
    assert bbox == BBox(x1=0, y1=0, x2=350, y2=350)
    assert math.isclose(score, 0.75, abs_tol=1e-6)


def test_os2d_score_normalization_and_threshold_behavior(tmp_path: Path) -> None:
    images = _extract_fixture_images(tmp_path, count=2)
    query, exemplar = images[0], images[1]

    def _make_backend(raw_score: float) -> Os2dBackend:
        def _det(_q: Path, _ex: Path) -> tuple[np.ndarray, np.ndarray, tuple[int, int]]:
            return (
                np.array([[100.0, 100.0, 300.0, 300.0]], dtype=np.float32),
                np.array([raw_score], dtype=np.float32),
                (700, 700),
            )

        return Os2dBackend(detector=_det)

    # Negative raw correlation clamps to 0.0.
    bbox_neg, score_neg = _make_backend(-0.4).locate(query, exemplar, threshold=0.1)
    assert bbox_neg is None
    assert score_neg == 0.0

    bbox_neg_zero, score_neg_zero = _make_backend(-0.4).locate(query, exemplar, threshold=0.0)
    assert bbox_neg_zero == BBox(x1=50, y1=50, x2=150, y2=150)
    assert score_neg_zero == 0.0

    # Scores above 1.0 clamp to 1.0.
    bbox_hi, score_hi = _make_backend(1.35).locate(query, exemplar, threshold=0.9)
    assert bbox_hi == BBox(x1=50, y1=50, x2=150, y2=150)
    assert score_hi == 1.0

    # Exact threshold equality matches (>=); strictly below returns None with score preserved.
    bbox_eq, score_eq = _make_backend(0.6).locate(query, exemplar, threshold=0.6)
    assert bbox_eq == BBox(x1=50, y1=50, x2=150, y2=150)
    assert math.isclose(score_eq, 0.6, abs_tol=1e-6)

    bbox_below, score_below = _make_backend(0.599).locate(query, exemplar, threshold=0.6)
    assert bbox_below is None
    assert math.isclose(score_below, 0.599, abs_tol=1e-6)

    # Empty detections return (None, 0.0).
    empty_backend = Os2dBackend(
        detector=lambda _q, _ex: (
            np.zeros((0, 4), dtype=np.float32),
            np.zeros((0,), dtype=np.float32),
            (700, 700),
        )
    )
    assert empty_backend.locate(query, exemplar, threshold=0.0) == (None, 0.0)

    # Collapsed/degenerate box returns (None, score).
    collapsed_backend = Os2dBackend(
        detector=lambda _q, _ex: (
            np.array([[100.0, 100.0, 100.0, 200.0]], dtype=np.float32),
            np.array([0.8], dtype=np.float32),
            (700, 700),
        )
    )
    c_bbox, c_score = collapsed_backend.locate(query, exemplar, threshold=0.5)
    assert c_bbox is None
    assert math.isclose(c_score, 0.8, abs_tol=1e-6)


def test_os2d_ignores_references_identically(tmp_path: Path) -> None:
    images = _extract_fixture_images(tmp_path, count=4)
    query, exemplar, refs = images[0], images[1], images[2:]
    seen_calls: list[tuple[Path, Path]] = []

    def fake_detector(q: Path, ex: Path) -> tuple[np.ndarray, np.ndarray, tuple[int, int]]:
        seen_calls.append((q, ex))
        return (
            np.array([[70.0, 140.0, 280.0, 420.0]], dtype=np.float32),
            np.array([0.72], dtype=np.float32),
            (700, 700),
        )

    backend = Os2dBackend(detector=fake_detector)
    without_refs = backend.locate(query, exemplar, threshold=0.6)
    with_refs = backend.locate(query, exemplar, threshold=0.6, references=refs)
    assert with_refs == without_refs
    assert seen_calls == [(query, exemplar), (query, exemplar)]


def test_os2d_missing_torch_source_and_weights_raise_backend_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 1) Missing optional torch/torchvision/yacs dependency -> BackendError with install hint.
    get_backend.cache_clear()
    monkeypatch.setitem(sys.modules, "torch", None)
    monkeypatch.setitem(sys.modules, "torchvision", None)
    monkeypatch.setitem(sys.modules, "yacs", None)
    try:
        with pytest.raises(BackendError) as exc_torch:
            get_backend("os2d")
        assert "uv sync --extra os2d" in str(exc_torch.value)
    finally:
        get_backend.cache_clear()

    # 2) Stub torch/torchvision/yacs present, but OS2D source directory missing -> BackendError.
    _install_stub_torch_modules(monkeypatch)
    missing_src = tmp_path / "third_party" / "os2d"
    existing_weights = tmp_path / "models" / "os2d" / OS2D_WEIGHTS_FILENAME
    existing_weights.parent.mkdir(parents=True, exist_ok=True)
    existing_weights.write_bytes(b"fake-checkpoint-bytes")

    with pytest.raises(BackendError) as exc_src:
        Os2dBackend(source_dir=missing_src, weights_path=existing_weights)
    assert "ensure_os2d_source" in str(exc_src.value)
    assert str(missing_src) in str(exc_src.value)

    # 3) OS2D source present, but weights file missing -> BackendError with path & manual hint.
    _write_minimal_unpatched_os2d_tree(missing_src)
    missing_weights = tmp_path / "models" / "os2d" / "missing_os2d.pth"
    with pytest.raises(BackendError) as exc_weights:
        Os2dBackend(source_dir=missing_src, weights_path=missing_weights)
    assert "ensure_os2d_weights" in str(exc_weights.value)
    assert str(missing_weights) in str(exc_weights.value)


def test_os2d_input_and_detector_validation_errors(tmp_path: Path) -> None:
    images = _extract_fixture_images(tmp_path, count=2)
    query, exemplar = images[0], images[1]

    backend = Os2dBackend(
        detector=lambda _q, _ex: (
            np.zeros((0, 4), dtype=np.float32),
            np.zeros((0,), dtype=np.float32),
            (700, 700),
        )
    )
    with pytest.raises(NotFoundError):
        backend.locate(tmp_path / "missing.png", exemplar, threshold=0.5)
    with pytest.raises(NotFoundError):
        backend.locate(query, tmp_path / "missing_ex.png", threshold=0.5)
    with pytest.raises(ValidationError):
        backend.locate(query, exemplar, threshold=float("nan"))

    # Malformed detector outputs raise BackendError.
    bad_shape = Os2dBackend(
        detector=lambda _q, _ex: (
            np.zeros((2, 3), dtype=np.float32),
            np.zeros((2,), dtype=np.float32),
            (700, 700),
        )
    )
    with pytest.raises(BackendError):
        bad_shape.locate(query, exemplar, threshold=0.5)

    non_finite = Os2dBackend(
        detector=lambda _q, _ex: (
            np.array([[10.0, 10.0, 50.0, 50.0]], dtype=np.float32),
            np.array([float("nan")], dtype=np.float32),
            (700, 700),
        )
    )
    with pytest.raises(BackendError):
        non_finite.locate(query, exemplar, threshold=0.5)


def test_patch_and_ensure_os2d_source_offline(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    src_dir = tmp_path / "os2d_src"
    _write_minimal_unpatched_os2d_tree(src_dir)

    applied_first = _patch_os2d_source(src_dir)
    assert len(applied_first) == 6
    assert "weights_only=False" in (src_dir / "os2d" / "modeling" / "model.py").read_text()
    assert 'indexing="ij"' in (src_dir / "os2d" / "modeling" / "head.py").read_text()
    assert 'rf"mAP@0.50' in (src_dir / "os2d" / "utils" / "logger.py").read_text()

    # Idempotent on repeat run.
    assert _patch_os2d_source(src_dir) == []

    # ensure_os2d_source skips network when already present.
    import httpx

    def _forbid_network(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("Network must not be accessed when source already exists")

    monkeypatch.setattr(httpx, "Client", _forbid_network)
    assert ensure_os2d_source(src_dir) == src_dir

    # Test tarball download & extraction path with mocked httpx.Client.
    archive_buf = io.BytesIO()
    with tarfile.open(fileobj=archive_buf, mode="w:gz") as tf:
        prefix = f"os2d-{OS2D_COMMIT}"
        for rel in (
            "os2d/modeling/model.py",
            "os2d/modeling/head.py",
            "os2d/utils/logger.py",
        ):
            raw = (src_dir / rel).read_bytes()
            info = tarfile.TarInfo(name=f"{prefix}/{rel}")
            info.size = len(raw)
            tf.addfile(info, io.BytesIO(raw))
    archive_bytes = archive_buf.getvalue()

    class _FakeResp:
        def __init__(self, payload: bytes) -> None:
            self.content = payload

        def raise_for_status(self) -> None:
            return None

    class _FakeClient:
        def __init__(self, **_kwargs: Any) -> None:
            pass

        def __enter__(self) -> _FakeClient:
            return self

        def __exit__(self, *_args: Any) -> None:
            return None

        def get(self, _url: str) -> _FakeResp:
            return _FakeResp(archive_bytes)

    monkeypatch.setattr(httpx, "Client", _FakeClient)
    fresh_dest = tmp_path / "extracted_os2d"
    out = ensure_os2d_source(fresh_dest, timeout=10.0)
    assert out == fresh_dest
    assert (fresh_dest / "os2d" / "modeling" / "model.py").is_file()


def test_ensure_os2d_weights_skip_and_manual_error_message(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import httpx

    models_dir = tmp_path / "models" / "os2d"
    models_dir.mkdir(parents=True, exist_ok=True)
    weights_file = models_dir / OS2D_WEIGHTS_FILENAME
    weights_file.write_bytes(b"\x80\x02fake-binary-checkpoint")

    # Skips network when file already exists.
    def _forbid_network(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("Network must not be accessed when weights already exist")

    monkeypatch.setattr(httpx, "Client", _forbid_network)
    assert ensure_os2d_weights(models_dir) == weights_file

    # When missing and download fails, BackendError includes manual target path & filename.
    empty_dir = tmp_path / "empty_models"

    class _FailingClient:
        def __init__(self, **_kwargs: Any) -> None:
            pass

        def __enter__(self) -> _FailingClient:
            return self

        def __exit__(self, *_args: Any) -> None:
            return None

        def stream(self, *_args: Any, **_kwargs: Any) -> Any:
            raise httpx.ConnectTimeout("simulated timeout")

    monkeypatch.setattr(httpx, "Client", _FailingClient)
    with pytest.raises(BackendError) as exc_info:
        ensure_os2d_weights(empty_dir, timeout=5.0)
    msg = str(exc_info.value)
    assert OS2D_WEIGHTS_FILENAME in msg
    assert str(empty_dir / OS2D_WEIGHTS_FILENAME) in msg
    assert "drive.google.com" in msg
