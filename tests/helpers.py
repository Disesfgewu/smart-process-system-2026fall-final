"""Shared test helpers: settings, fixtures, in-memory MCP connect, and approval callbacks."""

from __future__ import annotations

import io
import json
import shutil
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Literal

import mcp.types as types
import pyarrow.parquet as pq
from mcp import ClientSession
from mcp.server.fastmcp import FastMCP
from mcp.shared.memory import create_connected_server_and_client_session
from PIL import Image

from src.api.mcp.server import build_server
from src.core.config import Settings, storage_uri
from src.schemas.inspection import ApprovalRequest, RunEvent
from src.services.embedding import Embedder, HashEmbedder
from src.services.inspection import Connect, ElicitationFn
from src.services.llm import RuleReasoner
from src.services.seeding import Ai4iSource, TlCaxtonSource, seed
from src.services.seeding.sources import AI4I_CSV_NAME

FIXTURE_PARQUET = Path(__file__).resolve().parent / "fixtures" / "tl_caxton_sample.parquet"
FIXTURE_AI4I_CSV = Path(__file__).resolve().parent / "fixtures" / "ai4i2020_sample.csv"
_DEFAULT_MEM_DB_URL = "postgresql://evoskill:evoskill@localhost:5433/evoskill_mem"


def make_settings(
    tmp_path: Path,
    database_url: str = _DEFAULT_MEM_DB_URL,
    **overrides: Any,
) -> Settings:
    """Create test Settings rooted at tmp_path/storage with deterministic offline defaults."""
    storage_dir = Path(overrides.pop("storage_dir", tmp_path / "storage"))
    storage_dir.mkdir(parents=True, exist_ok=True)
    params: dict[str, Any] = {
        "database_url": database_url,
        "storage_dir": storage_dir,
        "mcp_url": "http://127.0.0.1:8790/mcp",
        "embedder": "hash",
        "reasoner": "rule",
        "vision_backend": "template",
        "dataset_splits_dir": tmp_path / "results" / "splits",
        "batches_dir": tmp_path / "results" / "batches",
        "trainings_dir": tmp_path / "results" / "trainings",
        "calibrations_dir": tmp_path / "results" / "calibrations",
        # No SOPs unless a test opts in (the repo's docs/sop would change chunk counts).
        "sop_dir": tmp_path / "sop",
    }
    params.update(overrides)
    return Settings(_env_file=None, **params)


def stage_ai4i_fixture(storage_dir: Path) -> Path:
    """Place the 29-row AI4I CSV fixture in the seed cache so ``seed`` never downloads it."""
    cache_dir = storage_dir / "datasets" / Ai4iSource.name
    cache_dir.mkdir(parents=True, exist_ok=True)
    dest = cache_dir / AI4I_CSV_NAME
    shutil.copyfile(FIXTURE_AI4I_CSV, dest)
    return dest


def connect_to_server(server: FastMCP) -> Connect:
    """Wrap an existing FastMCP server in an in-memory Harness Connect factory."""

    @asynccontextmanager
    async def _connect(
        elicitation_callback: ElicitationFn | None,
        client_info: types.Implementation,
    ) -> AsyncIterator[ClientSession]:
        async with create_connected_server_and_client_session(
            server,
            elicitation_callback=elicitation_callback,
            client_info=client_info,
        ) as session:
            yield session

    return _connect


def in_memory_connect(
    settings: Settings,
    repo: Any,
    embedder: Embedder,
) -> Connect:
    """Build an EvoSkill MCP server and return an in-memory Harness Connect factory."""
    return connect_to_server(build_server(settings, repo, embedder))


def load_fixture_image_bytes(count: int = 4) -> list[bytes]:
    """Return raw image bytes for the first ``count`` rows of the TL-Caxton fixture parquet."""
    table = pq.read_table(FIXTURE_PARQUET)
    rows = table["image"].to_pylist()
    return [bytes(entry["bytes"]) for entry in rows[:count]]


def extract_fixture_images(
    out_dir: Path,
    count: int = 4,
    *,
    prefix: str = "sample",
) -> list[Path]:
    """Extract real TL-Caxton fixture images into ``out_dir`` and return their Paths."""
    out_dir.mkdir(parents=True, exist_ok=True)
    paths: list[Path] = []
    for idx, raw in enumerate(load_fixture_image_bytes(count)):
        dest = out_dir / f"{prefix}_{idx:02d}.jpg"
        dest.write_bytes(raw)
        paths.append(dest)
    return paths


def extract_fixture_uris(
    storage_dir: Path,
    count: int = 4,
    *,
    prefix: str = "fixture",
) -> list[str]:
    """Extract fixture images into ``storage_dir/images`` and return their ``storage://`` URIs."""
    paths = extract_fixture_images(storage_dir / "images", count=count, prefix=prefix)
    return [storage_uri(f"images/{path.name}") for path in paths]


def seed_caxton_env(
    repo: Any,
    database_url: str,
    tmp_path: Path,
) -> tuple[Settings, HashEmbedder, RuleReasoner, Connect]:
    """Seed a TL-Caxton workspace in ``tmp_path`` and return wired settings and MCP connect."""
    settings = make_settings(tmp_path, database_url)
    caxton_cache = settings.storage_dir / "datasets" / "tl-caxton"
    caxton_cache.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(FIXTURE_PARQUET, caxton_cache / "tl_caxton_sample.parquet")
    stage_ai4i_fixture(settings.storage_dir)

    docs_dir = tmp_path / "docs"
    docs_dir.mkdir(parents=True, exist_ok=True)
    (docs_dir / "am_guide.txt").write_text(
        "Over-extrusion occurs when volumetric flow rate exceeds nominal calibration above 110%.\n",
        encoding="utf-8",
    )

    embedder = HashEmbedder()
    reasoner = RuleReasoner()
    seed(
        settings,
        repo,
        embedder,
        sources=[TlCaxtonSource(seed=42)],
        docs_dir=docs_dir,
    )
    return settings, embedder, reasoner, in_memory_connect(settings, repo, embedder)


class ElicitRecorder:
    """Async MCP elicitation callback returning a fixed ElicitResult and recording calls."""

    def __init__(self, result: types.ElicitResult) -> None:
        self._result = result
        self.calls: int = 0
        self.messages: list[str] = []

    async def __call__(
        self,
        _ctx: Any,
        params: types.ElicitRequestParams,
    ) -> types.ElicitResult:
        self.calls += 1
        self.messages.append(params.message)
        return self._result


def elicit_result(
    action: Literal["accept", "decline", "cancel"] = "accept",
    content: dict[str, Any] | None = None,
) -> ElicitRecorder:
    """Return a recording MCP elicitation callback producing a fixed ``ElicitResult``."""
    return ElicitRecorder(types.ElicitResult(action=action, content=content))


def elicit_accept() -> ElicitRecorder:
    """Return a recording MCP elicitation callback that accepts with ``approved=True``."""
    return elicit_result("accept", {"approved": True})


def elicit_decline() -> ElicitRecorder:
    """Return a recording MCP elicitation callback that declines."""
    return elicit_result("decline")


def should_not_be_called() -> ElicitRecorder:
    """Return an elicitation spy whose ``calls`` must stay 0 (accepts if wrongly invoked)."""
    return elicit_accept()


class ApprovalRecorder:
    """Async Harness Approve callback returning a fixed bool and recording requests."""

    def __init__(self, approved: bool) -> None:
        self._approved = approved
        self.requests: list[ApprovalRequest] = []

    @property
    def calls(self) -> int:
        return len(self.requests)

    async def __call__(self, request: ApprovalRequest) -> bool:
        self.requests.append(request)
        return self._approved


def fixed_approval(approved: bool) -> ApprovalRecorder:
    """Return a recording Harness approval callback with a fixed boolean decision."""
    return ApprovalRecorder(approved)


class EventCollector:
    """Async Harness Emit callback collecting emitted ``RunEvent`` items."""

    def __init__(self) -> None:
        self.events: list[RunEvent] = []

    async def __call__(self, event: RunEvent) -> None:
        self.events.append(event)


async def noop_emit(_event: RunEvent) -> None:
    """Async Harness Emit callback that ignores all emitted events."""


# Fake MVTec LOCO layout: category -> source split -> label dir -> image count.
FAKE_LOCO_LAYOUT: dict[str, dict[str, dict[str, int]]] = {
    "splicing_connectors": {
        "train": {"good": 4},
        "test": {"good": 10, "logical_anomalies": 6, "structural_anomalies": 5},
    },
    "pushpins": {
        "train": {"good": 3},
        "test": {"good": 8, "structural_anomalies": 4},
    },
}


def _tiny_png(index: int) -> bytes:
    color = (index * 37 % 256, index * 91 % 256, index * 53 % 256)
    buf = io.BytesIO()
    Image.new("RGB", (8 + index % 5, 8), color).save(buf, format="PNG")
    return buf.getvalue()


def build_fake_mvtec_loco(
    storage_dir: Path,
    *,
    seed_files: tuple[str, ...] = (),
) -> Path:
    """Write a tiny fake ``datasets/mvtec-loco-full`` tree of distinct PNGs; return its root.

    ``seed_files`` are relative paths (``splicing_connectors/test/good/000.png``) copied into the
    seed-source cache ``datasets/mvtec-loco`` together with a slice manifest naming the source.
    """
    root = storage_dir / "datasets" / "mvtec-loco-full"
    counter = 0
    for category, splits in FAKE_LOCO_LAYOUT.items():
        for split, labels in splits.items():
            for label, count in labels.items():
                for idx in range(count):
                    data = _tiny_png(counter)
                    counter += 1
                    dest = root / category / split / label / f"{idx:03d}.png"
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    dest.write_bytes(data)
    if seed_files:
        cache = storage_dir / "datasets" / "mvtec-loco"
        for rel in seed_files:
            _category, _, rest = rel.partition("/")
            dest = cache / rest
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(root / rel, dest)
        manifest = {"assembly-eval-01": {"source": "mvtec-loco", "role": "holdout"}}
        (storage_dir / "slice_manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return root


# Stand-in for `python -m src.main batch`: argv = batch_id spec_file events_file mode, where
# mode "finish" writes events + a completed report, "crash" exits 3 after two events, and
# "hang" spawns a grandchild (pid in grandchild.pid) and sleeps until killed.
FAKE_BATCH = r'''
import json, subprocess, sys, time
from pathlib import Path

batch_id, spec_file, events_file, mode = sys.argv[1:5]
spec = json.loads(Path(spec_file).read_text())
ts = "2026-11-28T00:00:00Z"
samples = [
    {"sample_id": f"s{i}", "category": "c", "split": "dev", "label": "good",
     "anomaly_kind": "none"}
    for i in range(3)
]
item = dict(samples[0], status="scored", predicted_defect=False, anomaly_score=0.1)

def emit(seq, kind, payload):
    with open(events_file, "a") as fh:
        fh.write(json.dumps({"batch_id": batch_id, "seq": seq, "type": kind,
                             "payload": payload, "ts": ts}) + "\n")

emit(1, "started", {"total": 3, "samples": samples})
emit(2, "item", {"item": item, "done": 1, "total": 3})
if mode == "finish":
    emit(3, "finished", {"status": "completed"})
    report = {"batch_id": batch_id, "spec": spec, "status": "completed", "started_at": ts,
              "finished_at": ts, "items": [item]}
    Path(spec_file).with_name(f"{batch_id}.json").write_text(json.dumps(report))
elif mode == "crash":
    sys.exit(3)
else:
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
    Path(spec_file).with_name("grandchild.pid").write_text(str(child.pid))
    time.sleep(120)
'''
