"""階段 1 基礎環境與資料庫驗證測試。"""

from __future__ import annotations

import logging
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import inspect, text

from app.applog import log_error, log_event, request_id_var, setup_logging
from app.config import get_settings
from app.db.models import ModelEntry, ToolSetting
from app.db.session import get_session_factory, seed_initial_data
from app.main import app


EXPECTED_RELATIONAL_TABLES = {
    "part_class",
    "sample_image",
    "expected_list",
    "expected_item",
    "uploaded_image",
    "conversation",
    "provider_credential",
    "model",
    "message",
    "inspection",
    "detection",
    "candidate",
    "candidate_image",
    "tool_setting",
    "tool_call",
    "approval",
    "eval_task",
    "eval_run",
    "eval_result",
}

EXPECTED_VECTOR_TABLES = {
    "sample_embedding_vits14",
    "class_prototype_vits14",
    "detection_embedding_vits14",
    "sample_embedding_vitb14",
    "class_prototype_vitb14",
    "detection_embedding_vitb14",
}


def test_database_tables_and_indexes() -> None:
    db = get_session_factory()()
    try:
        inspector = inspect(db.bind)
        tables = set(inspector.get_table_names())
        missing = (EXPECTED_RELATIONAL_TABLES | EXPECTED_VECTOR_TABLES) - tables
        assert not missing, f"缺少資料表: {missing}"

        # 驗證部分欄位與 SPEC 第 4 節一致
        part_class_cols = {c["name"] for c in inspector.get_columns("part_class")}
        assert part_class_cols == {
            "class_id",
            "status",
            "merged_into",
            "dataset_object_id",
            "dataset_id",
            "source_label",
            "created_at",
        }
        assert "dataset" in tables
        assert "dataset_id" in {c["name"] for c in inspector.get_columns("expected_list")}

        detection_cols = {c["name"] for c in inspector.get_columns("detection")}
        assert detection_cols == {
            "detection_id",
            "inspection_id",
            "class_id",
            "decision",
            "similarity",
            "bbox_x",
            "bbox_y",
            "bbox_w",
            "bbox_h",
            "mask_path",
            "find_mode",
        }

        # 驗證 HNSW 索引與 active partial unique index 存在
        rows = db.execute(
            text(
                "SELECT indexname, indexdef FROM pg_indexes WHERE schemaname = 'public'"
            )
        ).fetchall()
        index_map = {r[0]: r[1] for r in rows}
        assert "uq_model_active_kind" in index_map
        assert "uq_dataset_single_active" in index_map
        assert "ix_sample_embedding_vits14_hnsw" in index_map
        assert "ix_detection_embedding_vits14_hnsw" in index_map
        assert "ix_sample_embedding_vitb14_hnsw" in index_map
        assert "ix_detection_embedding_vitb14_hnsw" in index_map
    finally:
        db.close()


def test_seed_initial_data_idempotent() -> None:
    db = get_session_factory()()
    try:
        seed_initial_data(db)
        second = seed_initial_data(db)
        assert second == {"inserted_tools": 0, "inserted_models": 0}

        tools = db.query(ToolSetting).all()
        assert len(tools) == 9
        tool_effects = {t.tool_name: t.effect for t in tools}
        assert tool_effects["list_classes"] == "read"
        assert tool_effects["propose_class"] == "write"
        assert tool_effects["add_sample"] == "write"
        assert tool_effects["locate_parts"] == "read"

        models = db.query(ModelEntry).filter(ModelEntry.kind == "image_feature").all()
        assert {m.name for m in models} == {"dinov2_vits14", "dinov2_vitb14"}
        active = [m for m in models if m.is_active]
        assert len(active) == 1
    finally:
        db.close()


def test_applog_format_secret_redaction_and_traceback() -> None:
    setup_logging()
    log_file: Path = get_settings().log_path / "app.log"
    fake_secret = "sk-test-never-leak-1234567890"
    fake_nv = "nvapi-never-leak-abcdef123456"

    token = request_id_var.set("tstlog01")
    try:
        log_event(
            "test.redaction",
            {"api_key": fake_secret, "payload": f"Bearer {fake_nv}"},
            {"ok": True},
            12.3,
        )
        try:
            raise ValueError("故意測試失敗紀錄")
        except ValueError as exc:
            log_error("test.traceback", {"step": 1}, exc, 1.5)
    finally:
        request_id_var.reset(token)

    for h in logging.getLogger("part_inspector").handlers:
        h.flush()

    content = log_file.read_text(encoding="utf-8")
    assert fake_secret not in content
    assert fake_nv not in content
    assert " | INFO | tstlog01 | [test.redaction]: " in content
    assert " | ERROR | tstlog01 | [test.traceback]: " in content
    assert "ValueError: 故意測試失敗紀錄" in content
    assert "Traceback (most recent call last):" in content


def test_health_endpoint_and_request_id_logging() -> None:
    with TestClient(app) as client:
        resp = client.get("/api/health")
        assert resp.status_code == 200
        rid = resp.headers.get("X-Request-Id")
        assert rid and re.fullmatch(r"[0-9a-f]{8}", rid)
        body = resp.json()
        assert body["status"] == "ok"
        assert body["db_connected"] is True
        assert isinstance(body["class_count"], int)
        assert isinstance(body["pending_candidates"], int)
        assert "updated_at" in body

    log_file: Path = get_settings().log_path / "app.log"
    lines = [ln for ln in log_file.read_text(encoding="utf-8").splitlines() if f" | {rid} | " in ln]
    assert len(lines) >= 2
    assert any("[API GET /api/health]" in ln and "phase='enter'" in ln for ln in lines)
    assert any("[API GET /api/health]" in ln and "status_code=200" in ln for ln in lines)
