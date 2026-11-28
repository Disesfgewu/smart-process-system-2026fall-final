"""Integration tests for FastAPI/SSE backend (evoskill.api) with real Postgres and in-memory MCP."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import httpx
import mcp.types as types
import pyarrow.parquet as pq
import pytest
from mcp import ClientSession
from mcp.shared.memory import create_connected_server_and_client_session
from pydantic import TypeAdapter

from evoskill.api import MAX_UPLOAD_BYTES, create_app
from evoskill.config import Settings, storage_path, storage_uri
from evoskill.domain import (
    ApprovalKind,
    ApprovalRequest,
    AuditLog,
    BBox,
    Detection,
    InspectionAnswer,
    InspectionSession,
    RagChunk,
    RiskLevel,
    RunEvent,
    RunEventType,
    SensorReading,
    SessionStatus,
    Skill,
    SkillSpec,
    Verdict,
)
from evoskill.embedding import HashEmbedder
from evoskill.errors import BackendError, SafetyError
from evoskill.harness import Connect, ElicitationFn, Harness
from evoskill.llm import RuleReasoner
from evoskill.mcp_server import build_server
from evoskill.repository import Repository
from evoskill.skills import cp_score, render_skill_md, skill_uri

FIXTURE_PARQUET = Path(__file__).resolve().parent / "fixtures" / "tl_caxton_sample.parquet"
TEACHING_BBOX = BBox(x1=110, y1=175, x2=240, y2=295)


class _QueueByteStream(httpx.AsyncByteStream):
    def __init__(
        self,
        chunks: asyncio.Queue[bytes | BaseException | None],
        task: asyncio.Task[None],
        disconnect: asyncio.Event,
    ) -> None:
        self._chunks = chunks
        self._task = task
        self._disconnect = disconnect

    async def __aiter__(self) -> AsyncIterator[bytes]:
        while True:
            item = await self._chunks.get()
            if item is None:
                break
            if isinstance(item, BaseException):
                raise item
            yield item

    async def aclose(self) -> None:
        self._disconnect.set()
        if not self._task.done():
            await asyncio.gather(self._task, return_exceptions=True)


class _StreamingASGITransport(httpx.ASGITransport):
    """ASGITransport subclass that streams ASGI SSE chunks incrementally."""

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if request.method != "GET" or not request.url.path.endswith("/events"):
            return await super().handle_async_request(request)

        scope = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": request.method,
            "headers": [(k.lower(), v) for (k, v) in request.headers.raw],
            "scheme": request.url.scheme,
            "path": request.url.path,
            "raw_path": request.url.raw_path.split(b"?")[0],
            "query_string": request.url.query,
            "server": (request.url.host, request.url.port),
            "client": self.client,
            "root_path": self.root_path,
        }
        started = asyncio.Event()
        disconnect = asyncio.Event()
        chunks: asyncio.Queue[bytes | BaseException | None] = asyncio.Queue()
        status_holder: dict[str, Any] = {}
        sent_request = False

        async def receive() -> dict[str, Any]:
            nonlocal sent_request
            if not sent_request:
                sent_request = True
                return {"type": "http.request", "body": b"", "more_body": False}
            await disconnect.wait()
            return {"type": "http.disconnect"}

        async def send(message: dict[str, Any]) -> None:
            if message["type"] == "http.response.start":
                status_holder["status"] = message["status"]
                status_holder["headers"] = message.get("headers", [])
                started.set()
            elif message["type"] == "http.response.body":
                body = message.get("body", b"")
                if body:
                    await chunks.put(body)
                if not message.get("more_body", False):
                    await chunks.put(None)

        async def _run_app() -> None:
            try:
                await self.app(scope, receive, send)
            except BaseException as exc:
                if not started.is_set():
                    status_holder["error"] = exc
                    started.set()
                else:
                    await chunks.put(exc)
            finally:
                await chunks.put(None)

        task = asyncio.create_task(_run_app())
        await started.wait()
        if "error" in status_holder:
            await task
            raise status_holder["error"]

        return httpx.Response(
            status_code=status_holder["status"],
            headers=status_holder["headers"],
            stream=_QueueByteStream(chunks, task, disconnect),
        )


def _load_fixture_image_bytes(count: int = 3) -> list[bytes]:
    table = pq.read_table(FIXTURE_PARQUET)
    rows = table["image"].to_pylist()
    return [bytes(entry["bytes"]) for entry in rows[:count]]


def _make_settings(tmp_path: Path, database_url: str) -> Settings:
    storage_dir = tmp_path / "storage"
    storage_dir.mkdir(parents=True, exist_ok=True)
    return Settings(
        database_url=database_url,
        storage_dir=storage_dir,
        mcp_url="http://127.0.0.1:8790/mcp",
        embedder="hash",
        reasoner="rule",
        vision_backend="template",
    )


def _in_memory_connect(
    settings: Settings,
    repo: Repository,
    embedder: HashEmbedder,
) -> Connect:
    server = build_server(settings, repo, embedder)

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


def _seed_api_workspace(
    repo: Repository,
    settings: Settings,
    embedder: HashEmbedder,
) -> dict[str, Any]:
    raw_images = _load_fixture_image_bytes(count=3)
    images_dir = settings.storage_dir / "images"
    images_dir.mkdir(parents=True, exist_ok=True)
    now = datetime.now(UTC)

    for idx, flow in enumerate((98.0, 100.0, 102.0)):
        rel = f"images/am_ref_{idx + 1:02d}.jpg"
        (settings.storage_dir / rel).write_bytes(raw_images[idx % len(raw_images)])
        ref = repo.create_session(
            InspectionSession(
                session_id=uuid4(),
                asset_code=f"am-ref-{idx + 1:02d}",
                process_type="am",
                image_uri=storage_uri(rel),
                status=SessionStatus.GOOD,
                created_at=now + timedelta(seconds=idx),
            )
        )
        repo.add_readings(
            [
                SensorReading(
                    reading_id=uuid4(),
                    session_id=ref.session_id,
                    ts=now + timedelta(seconds=idx),
                    flow_rate_pct=flow,
                )
            ]
        )

    teach_rel = "images/am_teach_01.jpg"
    (settings.storage_dir / teach_rel).write_bytes(raw_images[0])
    teach_session = repo.create_session(
        InspectionSession(
            session_id=uuid4(),
            asset_code="am-teach-01",
            process_type="am",
            image_uri=storage_uri(teach_rel),
            status=SessionStatus.PENDING,
            created_at=now + timedelta(seconds=10),
        )
    )
    repo.add_readings(
        [
            SensorReading(
                reading_id=uuid4(),
                session_id=teach_session.session_id,
                ts=now + timedelta(seconds=10),
                flow_rate_pct=152.0,
            )
        ]
    )

    rag_chunk = RagChunk(
        chunk_id=uuid4(),
        doc_title="NIST.AMS.300-1",
        page_no=12,
        content_text=(
            "Additive manufacturing over-extrusion occurs when volumetric flow exceeds nominal."
        ),
    )
    repo.add_chunks([(rag_chunk, embedder.embed_text(rag_chunk.content_text))])

    base_spec = SkillSpec(
        name="general-inspection",
        description="General manufacturing inspection baseline across all process types.",
        version="1.0.0",
        requires=[],
        risk_level=RiskLevel.L0,
        process_type=None,
        rag_query="additive manufacturing flow rate monitoring guidelines",
    )
    base_md = render_skill_md(
        base_spec,
        "# General Inspection\n\nInspect telemetry and NIST guidelines.",
    )
    base_skill = repo.publish_skill(
        Skill(
            skill_id=uuid4(),
            spec=base_spec,
            mcp_uri=skill_uri(base_spec.name),
            body_md=base_md,
            cp_score=cp_score(base_spec, base_md),
            created_at=now,
        ),
        embedder.embed_text(base_spec.description),
    )

    return {
        "teach_session": teach_session,
        "teach_rel": teach_rel,
        "teach_bytes": raw_images[0],
        "extra_image_bytes": raw_images[1],
        "base_skill": base_skill,
    }


def _build_test_app(
    repo: Repository,
    settings: Settings,
    embedder: HashEmbedder,
    *,
    approval_timeout: float = 300.0,
):
    reasoner = RuleReasoner()
    harness = Harness(
        settings,
        repo,
        reasoner,
        embedder,
        connect=_in_memory_connect(settings, repo, embedder),
    )
    return create_app(
        settings,
        repo,
        harness,
        approval_timeout=approval_timeout,
    )


async def _collect_sse_events(client: httpx.AsyncClient, run_id: str) -> list[RunEvent]:
    events: list[RunEvent] = []
    async with client.stream("GET", f"/api/runs/{run_id}/events") as resp:
        assert resp.status_code == 200
        assert "text/event-stream" in resp.headers["content-type"]
        async for line in resp.aiter_lines():
            if not line:
                continue
            assert line.startswith("data: ")
            events.append(RunEvent.model_validate_json(line[len("data: ") :]))
    return events


@pytest.mark.asyncio
async def test_sessions_list_upload_with_csv_and_reject_invalid(
    repo: Repository,
    test_database_url: str,
    tmp_path: Path,
) -> None:
    settings = _make_settings(tmp_path, test_database_url)
    embedder = HashEmbedder()
    ws = _seed_api_workspace(repo, settings, embedder)
    app = _build_test_app(repo, settings, embedder)

    async with httpx.AsyncClient(
        transport=_StreamingASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        # GET /api/sessions parses cleanly as list[InspectionSession]
        resp = await client.get("/api/sessions")
        assert resp.status_code == 200
        sessions = TypeAdapter(list[InspectionSession]).validate_python(resp.json())
        assert len(sessions) == 4
        assert any(s.session_id == ws["teach_session"].session_id for s in sessions)

        # POST /api/sessions with real fixture image and telemetry_csv
        csv_payload = (
            b"ts,bed_temp_c,flow_rate_pct,z_offset_mm,spindle_amp\n"
            b"2026-11-28T00:00:00Z,60.2,148.5,0.15,\n"
            b"2026-11-28T00:00:05Z,60.5,151.0,0.16,\n"
        )

        upload_resp = await client.post(
            "/api/sessions",
            data={"asset_code": "am-upload-01", "process_type": "am"},
            files={
                "image": ("../../user-evil-name.jpg", ws["extra_image_bytes"], "image/jpeg"),
                "telemetry_csv": ("telemetry.csv", csv_payload, "text/csv"),
            },
        )
        assert upload_resp.status_code == 200
        created = InspectionSession.model_validate(upload_resp.json())
        assert created.asset_code == "am-upload-01"
        assert created.process_type == "am"
        assert created.status == SessionStatus.PENDING
        assert "user-evil-name" not in created.image_uri
        assert created.image_uri.startswith("storage://images/")

        stored_file = storage_path(created.image_uri, settings)
        assert stored_file.is_file()
        assert stored_file.read_bytes() == ws["extra_image_bytes"]

        stored_readings = repo.list_readings(created.session_id)
        assert len(stored_readings) == 2
        assert stored_readings[0].flow_rate_pct == pytest.approx(148.5)
        assert stored_readings[1].bed_temp_c == pytest.approx(60.5)
        assert stored_readings[0].spindle_amp is None

        # Non-image upload returns 422 with consistent error shape
        bad_resp = await client.post(
            "/api/sessions",
            data={"asset_code": "am-bad-01", "process_type": "am"},
            files={"image": ("fake.png", b"this is definitely not an image", "image/png")},
        )
        assert bad_resp.status_code == 422
        err_body = bad_resp.json()
        assert set(err_body.keys()) == {"error"}
        assert err_body["error"]["type"] == "ValidationError"
        assert err_body["error"]["message"]

        # Oversized upload (> 10 MB) returns 422
        oversized_resp = await client.post(
            "/api/sessions",
            data={"asset_code": "am-big-01", "process_type": "am"},
            files={"image": ("huge.bin", b"0" * (MAX_UPLOAD_BYTES + 1), "image/jpeg")},
        )
        assert oversized_resp.status_code == 422
        assert oversized_resp.json()["error"]["type"] == "ValidationError"

        # GET /api/sessions/{id}/detections returns [] for fresh session and 404 for unknown
        det_resp = await client.get(f"/api/sessions/{created.session_id}/detections")
        assert det_resp.status_code == 200
        assert TypeAdapter(list[Detection]).validate_python(det_resp.json()) == []

        missing_det = await client.get(f"/api/sessions/{uuid4()}/detections")
        assert missing_det.status_code == 404
        assert missing_det.json()["error"]["type"] == "NotFoundError"


@pytest.mark.asyncio
async def test_inspect_run_sse_stream_replay_and_missing_run(
    repo: Repository,
    test_database_url: str,
    tmp_path: Path,
) -> None:
    settings = _make_settings(tmp_path, test_database_url)
    embedder = HashEmbedder()
    ws = _seed_api_workspace(repo, settings, embedder)
    app = _build_test_app(repo, settings, embedder)

    async with httpx.AsyncClient(
        transport=_StreamingASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        run_resp = await client.post(
            "/api/runs",
            json={
                "session_id": str(ws["teach_session"].session_id),
                "question": "Check AM extrusion flow anomalies.",
            },
        )
        assert run_resp.status_code == 200
        run_id = run_resp.json()["run_id"]
        run_uuid = UUID(run_id)

        first_events = await _collect_sse_events(client, run_id)
        event_types = [ev.type for ev in first_events]
        assert event_types[0] == RunEventType.RUN_STARTED
        assert RunEventType.SKILLS_SELECTED in event_types
        assert event_types[-2:] == [RunEventType.ANSWER, RunEventType.RUN_FINISHED]
        assert [ev.seq for ev in first_events] == list(range(1, len(first_events) + 1))
        assert all(ev.run_id == run_uuid for ev in first_events)

        answer = InspectionAnswer.model_validate(first_events[-2].payload)
        assert answer.verdict == Verdict.INCONCLUSIVE
        assert answer.skill_names == ["general-inspection"]

        # Replaying the completed run yields the exact same event sequence
        replay_events = await _collect_sse_events(client, run_id)
        assert replay_events == first_events

        # Non-existent run_id returns 404
        missing_resp = await client.get(f"/api/runs/{uuid4()}/events")
        assert missing_resp.status_code == 404
        assert missing_resp.json()["error"]["type"] == "NotFoundError"


@pytest.mark.asyncio
async def test_distill_approve_publishes_skill_and_subsequent_inspect_detects(
    repo: Repository,
    test_database_url: str,
    tmp_path: Path,
) -> None:
    settings = _make_settings(tmp_path, test_database_url)
    embedder = HashEmbedder()
    ws = _seed_api_workspace(repo, settings, embedder)
    app = _build_test_app(repo, settings, embedder)

    async with httpx.AsyncClient(
        transport=_StreamingASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        distill_resp = await client.post(
            "/api/distillations",
            json={
                "session_id": str(ws["teach_session"].session_id),
                "defect_name": "over-extrusion",
                "description": "Excess filament blob beneath nozzle with elevated flow rate.",
                "bbox": TEACHING_BBOX.model_dump(mode="json"),
                "requires": ["general-inspection"],
            },
        )
        assert distill_resp.status_code == 200
        run_id = distill_resp.json()["run_id"]

        events: list[RunEvent] = []
        approval_id: str | None = None

        async with client.stream("GET", f"/api/runs/{run_id}/events") as resp:
            assert resp.status_code == 200
            async for line in resp.aiter_lines():
                if not line:
                    continue
                ev = RunEvent.model_validate_json(line[len("data: ") :])
                events.append(ev)
                if ev.type == RunEventType.APPROVAL_REQUIRED:
                    parsed_req = ApprovalRequest.model_validate(ev.payload)
                    assert parsed_req.kind == ApprovalKind.PUBLISH_SKILL
                    assert parsed_req.previous_md is None
                    approval_id = str(ev.payload["approval_id"])
                    assert "report" in ev.payload
                    assert "rule_md" in ev.payload
                    approve_resp = await client.post(
                        f"/api/approvals/{approval_id}",
                        json={"approved": True},
                    )
                    assert approve_resp.status_code == 204

        assert approval_id is not None
        event_types = [ev.type for ev in events]
        idx_req = event_types.index(RunEventType.APPROVAL_REQUIRED)
        idx_res = event_types.index(RunEventType.APPROVAL_RESOLVED)
        idx_pub = event_types.index(RunEventType.SKILL_PUBLISHED)
        idx_fin = event_types.index(RunEventType.RUN_FINISHED)
        assert idx_req < idx_res < idx_pub < idx_fin
        assert events[idx_res].payload == {"approval_id": approval_id, "approved": True}
        assert events[idx_fin].payload["published"] is True

        # GET /api/skills contains the newly published skill
        skills_resp = await client.get("/api/skills")
        assert skills_resp.status_code == 200
        skills = TypeAdapter(list[Skill]).validate_python(skills_resp.json())
        assert {s.spec.name for s in skills} == {"general-inspection", "over-extrusion"}

        # Already-resolved approval_id and unknown approval_id both return 404
        dup_resp = await client.post(f"/api/approvals/{approval_id}", json={"approved": True})
        assert dup_resp.status_code == 404
        assert dup_resp.json()["error"]["type"] == "NotFoundError"

        unknown_resp = await client.post(f"/api/approvals/{uuid4()}", json={"approved": True})
        assert unknown_resp.status_code == 404
        assert unknown_resp.json()["error"]["type"] == "NotFoundError"

        # Subsequent inspect uses the distilled skill and stores a detection + overlay
        run2_resp = await client.post(
            "/api/runs",
            json={
                "session_id": str(ws["teach_session"].session_id),
                "question": "Check over-extrusion defect beneath nozzle.",
            },
        )
        assert run2_resp.status_code == 200
        run2_events = await _collect_sse_events(client, run2_resp.json()["run_id"])
        answer2 = InspectionAnswer.model_validate(
            next(ev.payload for ev in run2_events if ev.type == RunEventType.ANSWER)
        )
        assert answer2.verdict == Verdict.DEFECT_CONFIRMED
        assert answer2.detection is not None
        assert answer2.detection.overlay_uri is not None

        dets_resp = await client.get(f"/api/sessions/{ws['teach_session'].session_id}/detections")
        assert dets_resp.status_code == 200
        dets = TypeAdapter(list[Detection]).validate_python(dets_resp.json())
        assert len(dets) == 1
        assert dets[0].overlay_uri == answer2.detection.overlay_uri


@pytest.mark.asyncio
async def test_distill_reject_records_unapproved_audit_and_bbox_oob_returns_422(
    repo: Repository,
    test_database_url: str,
    tmp_path: Path,
) -> None:
    settings = _make_settings(tmp_path, test_database_url)
    embedder = HashEmbedder()
    ws = _seed_api_workspace(repo, settings, embedder)
    app = _build_test_app(repo, settings, embedder)

    async with httpx.AsyncClient(
        transport=_StreamingASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        # BBox exceeding 350x350 image dimensions returns 422 synchronously
        oob_resp = await client.post(
            "/api/distillations",
            json={
                "session_id": str(ws["teach_session"].session_id),
                "defect_name": "over-extrusion",
                "description": "Out of bounds bbox test.",
                "bbox": {"x1": 10, "y1": 10, "x2": 999, "y2": 999},
                "requires": ["general-inspection"],
            },
        )
        assert oob_resp.status_code == 422
        assert oob_resp.json()["error"]["type"] == "ValidationError"

        # Reject distillation approval -> no new skill, audit log has approved=False
        distill_resp = await client.post(
            "/api/distillations",
            json={
                "session_id": str(ws["teach_session"].session_id),
                "defect_name": "over-extrusion",
                "description": "Excess filament blob beneath nozzle with elevated flow rate.",
                "bbox": TEACHING_BBOX.model_dump(mode="json"),
                "requires": ["general-inspection"],
            },
        )
        assert distill_resp.status_code == 200
        run_id = distill_resp.json()["run_id"]

        events: list[RunEvent] = []
        async with client.stream("GET", f"/api/runs/{run_id}/events") as resp:
            assert resp.status_code == 200
            async for line in resp.aiter_lines():
                if not line:
                    continue
                ev = RunEvent.model_validate_json(line[len("data: ") :])
                events.append(ev)
                if ev.type == RunEventType.APPROVAL_REQUIRED:
                    aid = str(ev.payload["approval_id"])
                    rej_resp = await client.post(
                        f"/api/approvals/{aid}",
                        json={"approved": False},
                    )
                    assert rej_resp.status_code == 204

        event_types = [ev.type for ev in events]
        assert RunEventType.APPROVAL_RESOLVED in event_types
        assert RunEventType.SKILL_PUBLISHED not in event_types
        assert event_types[-1] == RunEventType.RUN_FINISHED
        assert events[-1].payload["published"] is False

        skills_resp = await client.get("/api/skills")
        skills = TypeAdapter(list[Skill]).validate_python(skills_resp.json())
        assert [s.spec.name for s in skills] == ["general-inspection"]

        logs_resp = await client.get(
            "/api/audit-logs",
            params={"session_id": str(ws["teach_session"].session_id)},
        )
        assert logs_resp.status_code == 200
        session_logs = TypeAdapter(list[AuditLog]).validate_python(logs_resp.json())
        session_tools = {log.tool_trace.get("tool") for log in session_logs}
        assert {"register_exemplar", "query_sensor_and_rag"}.issubset(session_tools)
        assert all(log.router_backend == "evoskill-harness:rule" for log in session_logs)

        # Empty query param session_id= returns all logs including distill_and_publish_skill
        all_logs_resp = await client.get("/api/audit-logs?session_id=")
        assert all_logs_resp.status_code == 200
        all_logs = TypeAdapter(list[AuditLog]).validate_python(all_logs_resp.json())
        distill_logs = [
            log for log in all_logs if log.tool_trace.get("tool") == "distill_and_publish_skill"
        ]
        assert len(distill_logs) == 1
        assert distill_logs[0].approved is False
        assert distill_logs[0].risk_level == RiskLevel.L2
        assert distill_logs[0].router_backend == "evoskill-harness:rule"


@pytest.mark.asyncio
async def test_distill_approval_timeout_rejects_and_finishes_cleanly(
    repo: Repository,
    test_database_url: str,
    tmp_path: Path,
) -> None:
    settings = _make_settings(tmp_path, test_database_url)
    embedder = HashEmbedder()
    ws = _seed_api_workspace(repo, settings, embedder)
    app = _build_test_app(repo, settings, embedder, approval_timeout=0.15)

    async with httpx.AsyncClient(
        transport=_StreamingASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        distill_resp = await client.post(
            "/api/distillations",
            json={
                "session_id": str(ws["teach_session"].session_id),
                "defect_name": "over-extrusion",
                "description": "Timeout rejection test.",
                "bbox": TEACHING_BBOX.model_dump(mode="json"),
                "requires": ["general-inspection"],
            },
        )
        assert distill_resp.status_code == 200
        run_id = distill_resp.json()["run_id"]

        events = await asyncio.wait_for(_collect_sse_events(client, run_id), timeout=5.0)
        event_types = [ev.type for ev in events]
        assert RunEventType.APPROVAL_REQUIRED in event_types
        assert RunEventType.APPROVAL_RESOLVED in event_types
        assert RunEventType.SKILL_PUBLISHED not in event_types
        assert event_types[-1] == RunEventType.RUN_FINISHED
        assert events[-1].payload["published"] is False

        req_event = next(ev for ev in events if ev.type == RunEventType.APPROVAL_REQUIRED)
        res_event = next(ev for ev in events if ev.type == RunEventType.APPROVAL_RESOLVED)
        assert res_event.payload["approved"] is False

        # No new skill published
        skills = TypeAdapter(list[Skill]).validate_python((await client.get("/api/skills")).json())
        assert [s.spec.name for s in skills] == ["general-inspection"]

        # Late approval after timeout returns 404
        late_resp = await client.post(
            f"/api/approvals/{req_event.payload['approval_id']}",
            json={"approved": True},
        )
        assert late_resp.status_code == 404
        assert late_resp.json()["error"]["type"] == "NotFoundError"


@pytest.mark.asyncio
async def test_storage_serving_traversal_protection_frontend_and_error_mapping(
    repo: Repository,
    test_database_url: str,
    tmp_path: Path,
) -> None:
    settings = _make_settings(tmp_path, test_database_url)
    embedder = HashEmbedder()
    ws = _seed_api_workspace(repo, settings, embedder)

    # Place a secret .env sibling outside storage_dir to verify traversal cannot read it
    secret_env = tmp_path / ".env"
    secret_env.write_text("SECRET_TOKEN=do-not-leak\n", encoding="utf-8")

    app = _build_test_app(repo, settings, embedder)

    # Register ephemeral test routes on the same app to verify unified SafetyError/BackendError map
    @app.get("/_test/safety-error")
    def _raise_safety() -> None:
        raise SafetyError("Blocked L3 action")

    @app.get("/_test/backend-error")
    def _raise_backend() -> None:
        raise BackendError("Upstream MCP unavailable")

    async with httpx.AsyncClient(
        transport=_StreamingASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        # GET /storage/<valid> returns exact file bytes
        img_resp = await client.get(f"/storage/{ws['teach_rel']}")
        assert img_resp.status_code == 200
        assert img_resp.content == ws["teach_bytes"]

        # Traversal attempts (raw and URL-encoded) return 404 or 422 and never leak .env
        for bad_path in (
            "/storage/../.env",
            "/storage/%2e%2e/.env",
            "/storage/%2e%2e%2f.env",
            "/storage/images/%2e%2e/%2e%2e/.env",
            "/storage/%252e%252e/.env",
            "/storage/..%5c.env",
        ):
            trav = await client.get(bad_path)
            assert trav.status_code in (404, 422), f"Unexpected {trav.status_code} for {bad_path}"
            assert "do-not-leak" not in trav.text
            body = trav.json()
            assert set(body.keys()) == {"error"}
            assert set(body["error"].keys()) == {"type", "message"}

        # GET / returns frontend/index.html
        root_resp = await client.get("/")
        assert root_resp.status_code == 200
        assert "text/html" in root_resp.headers["content-type"]
        assert "EvoSkill-MCP" in root_resp.text

        # Unified EvoSkillError -> HTTP status mapping (403, 502) and JSON error shape
        safety_resp = await client.get("/_test/safety-error")
        assert safety_resp.status_code == 403
        assert safety_resp.json() == {
            "error": {"type": "SafetyError", "message": "Blocked L3 action"}
        }

        backend_resp = await client.get("/_test/backend-error")
        assert backend_resp.status_code == 502
        assert backend_resp.json() == {
            "error": {"type": "BackendError", "message": "Upstream MCP unavailable"}
        }


@pytest.mark.asyncio
@pytest.mark.parametrize("bad_value", ["1e100", "nan"])
async def test_upload_session_rejects_overflow_and_nan_csv_without_side_effects(
    bad_value: str,
    repo: Repository,
    test_database_url: str,
    tmp_path: Path,
) -> None:
    settings = _make_settings(tmp_path, test_database_url)
    embedder = HashEmbedder()
    ws = _seed_api_workspace(repo, settings, embedder)
    app = _build_test_app(repo, settings, embedder)

    images_dir = settings.storage_dir / "images"
    before_images = sorted(p.name for p in images_dir.iterdir())
    bad_csv = (
        "ts,bed_temp_c,flow_rate_pct,z_offset_mm,spindle_amp\n"
        f"2026-11-28T00:00:00Z,60.2,{bad_value},0.15,\n"
    ).encode()

    async with httpx.AsyncClient(
        transport=_StreamingASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        before_resp = await client.get("/api/sessions")
        assert before_resp.status_code == 200
        before_count = len(before_resp.json())

        upload_resp = await client.post(
            "/api/sessions",
            data={"asset_code": f"am-bad-csv-{bad_value}", "process_type": "am"},
            files={
                "image": ("sample.jpg", ws["extra_image_bytes"], "image/jpeg"),
                "telemetry_csv": ("bad.csv", bad_csv, "text/csv"),
            },
        )
        assert upload_resp.status_code == 422
        err_body = upload_resp.json()
        assert set(err_body.keys()) == {"error"}
        assert err_body["error"]["type"] == "ValidationError"
        assert err_body["error"]["message"]

        after_resp = await client.get("/api/sessions")
        assert after_resp.status_code == 200
        assert len(after_resp.json()) == before_count

    after_images = sorted(p.name for p in images_dir.iterdir())
    assert after_images == before_images


@pytest.mark.asyncio
async def test_open_maintenance_ticket_sse_approve_and_audit_log(
    repo: Repository,
    test_database_url: str,
    tmp_path: Path,
) -> None:
    settings = _make_settings(tmp_path, test_database_url)
    embedder = HashEmbedder()
    ws = _seed_api_workspace(repo, settings, embedder)
    app = _build_test_app(repo, settings, embedder)
    session_id = ws["teach_session"].session_id
    summary = "Schedule nozzle extrusion inspection and flow calibration."

    async with httpx.AsyncClient(
        transport=_StreamingASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        # Invalid requests return 422 / 404 synchronously
        blank_resp = await client.post(
            "/api/tickets",
            json={"session_id": str(session_id), "summary": "   "},
        )
        assert blank_resp.status_code == 422
        assert blank_resp.json()["error"]["type"] == "ValidationError"

        missing_resp = await client.post(
            "/api/tickets",
            json={"session_id": str(uuid4()), "summary": summary},
        )
        assert missing_resp.status_code == 404
        assert missing_resp.json()["error"]["type"] == "NotFoundError"

        # Valid ticket request -> SSE approval_required (maintenance_ticket) -> approve -> finished
        ticket_resp = await client.post(
            "/api/tickets",
            json={"session_id": str(session_id), "summary": summary},
        )
        assert ticket_resp.status_code == 200
        run_id = ticket_resp.json()["run_id"]

        events: list[RunEvent] = []
        approval_id: str | None = None

        async with client.stream("GET", f"/api/runs/{run_id}/events") as resp:
            assert resp.status_code == 200
            async for line in resp.aiter_lines():
                if not line:
                    continue
                ev = RunEvent.model_validate_json(line[len("data: ") :])
                events.append(ev)
                if ev.type == RunEventType.APPROVAL_REQUIRED:
                    parsed_req = ApprovalRequest.model_validate(ev.payload)
                    assert parsed_req.kind == ApprovalKind.MAINTENANCE_TICKET
                    assert parsed_req.tool == "open_maintenance_ticket"
                    assert parsed_req.risk_level == RiskLevel.L2
                    assert parsed_req.summary == summary
                    assert parsed_req.report is None
                    assert parsed_req.rule_md is None
                    assert parsed_req.previous_md is None
                    approval_id = str(parsed_req.approval_id)
                    approve_resp = await client.post(
                        f"/api/approvals/{approval_id}",
                        json={"approved": True},
                    )
                    assert approve_resp.status_code == 204

        assert approval_id is not None
        event_types = [ev.type for ev in events]
        idx_req = event_types.index(RunEventType.APPROVAL_REQUIRED)
        idx_res = event_types.index(RunEventType.APPROVAL_RESOLVED)
        idx_fin = event_types.index(RunEventType.RUN_FINISHED)
        assert idx_req < idx_res < idx_fin
        assert events[idx_res].payload == {"approval_id": approval_id, "approved": True}
        assert events[idx_fin].payload["mode"] == "ticket"
        assert events[idx_fin].payload["opened"] is True
        ticket_id = events[idx_fin].payload["ticket_id"]
        assert UUID(ticket_id)

        logs_resp = await client.get(
            "/api/audit-logs",
            params={"session_id": str(session_id)},
        )
        assert logs_resp.status_code == 200
        logs = TypeAdapter(list[AuditLog]).validate_python(logs_resp.json())
        ticket_logs = [
            log for log in logs if log.tool_trace.get("tool") == "open_maintenance_ticket"
        ]
        assert len(ticket_logs) == 1
        assert ticket_logs[0].risk_level == RiskLevel.L2
        assert ticket_logs[0].approved is True
        assert ticket_logs[0].tool_trace["result"]["ticket_id"] == ticket_id
        assert ticket_logs[0].tool_trace["result"]["summary"] == summary
