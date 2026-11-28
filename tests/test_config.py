"""Unit tests for logging settings and setup_logging in evoskill.config."""

from __future__ import annotations

import logging
import os
import re
from collections.abc import Iterator
from pathlib import Path

import pydantic
import pytest

from evoskill.config import (
    _MANAGED_HANDLER_ATTR,
    _UVICORN_LOGGERS,
    Settings,
    get_settings,
    setup_logging,
)
from evoskill.errors import ValidationError


@pytest.fixture(autouse=True)
def _restore_logging_state() -> Iterator[None]:
    """Restore root and uvicorn logger state after each logging test."""
    root = logging.getLogger()
    orig_level = root.level
    orig_uv_state = {
        name: (logging.getLogger(name).level, logging.getLogger(name).propagate)
        for name in _UVICORN_LOGGERS
    }
    try:
        yield
    finally:
        for handler in list(root.handlers):
            if getattr(handler, _MANAGED_HANDLER_ATTR, False):
                root.removeHandler(handler)
                handler.close()
        root.setLevel(orig_level)
        for name, (lvl, prop) in orig_uv_state.items():
            uv_logger = logging.getLogger(name)
            for handler in list(uv_logger.handlers):
                uv_logger.removeHandler(handler)
                handler.close()
            uv_logger.setLevel(lvl)
            uv_logger.propagate = prop


def test_settings_log_defaults_env_and_validation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("EVOSKILL_LOG_FILE", raising=False)
    monkeypatch.delenv("EVOSKILL_LOG_LEVEL", raising=False)
    get_settings.cache_clear()
    try:
        default_cfg = Settings(_env_file=None)
        assert default_cfg.log_file == "app.log"
        assert default_cfg.log_level == "INFO"

        custom_log = tmp_path / "custom.log"
        monkeypatch.setenv("EVOSKILL_LOG_FILE", str(custom_log))
        monkeypatch.setenv("EVOSKILL_LOG_LEVEL", "warning")
        get_settings.cache_clear()
        cfg = get_settings()
        assert cfg.log_file == str(custom_log)
        assert cfg.log_level == "WARNING"

        monkeypatch.setenv("EVOSKILL_LOG_FILE", "   ")
        monkeypatch.setenv("EVOSKILL_LOG_LEVEL", "debug")
        get_settings.cache_clear()
        cfg_no_file = get_settings()
        assert cfg_no_file.log_file == ""
        assert cfg_no_file.log_level == "DEBUG"
    finally:
        get_settings.cache_clear()

    for valid_level in ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL", "info", "Error"):
        assert Settings(log_level=valid_level, _env_file=None).log_level == valid_level.upper()

    for invalid_level in ("", "VERBOSE", "TRACE", "WARN", "FATAL", "NOTSET", "20", 20):
        with pytest.raises(pydantic.ValidationError):
            Settings(log_level=invalid_level, _env_file=None)  # type: ignore[arg-type]


def test_setup_logging_writes_formatted_line_to_file_and_stderr(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    log_path = tmp_path / "app.log"
    settings = Settings(log_file=str(log_path), log_level="INFO", _env_file=None)
    setup_logging(settings, "probe")

    logging.getLogger("evoskill.probe").info("hello world")

    content = log_path.read_text(encoding="utf-8")
    lines = content.splitlines()
    assert len(lines) == 1
    expected_re = re.compile(
        rf"^\d{{4}}-\d{{2}}-\d{{2}} \d{{2}}:\d{{2}}:\d{{2}},\d{{3}} "
        rf"INFO \[probe {os.getpid()}\] evoskill\.probe: hello world$"
    )
    assert expected_re.match(lines[0]), f"Unexpected log format: {lines[0]!r}"

    err = capsys.readouterr().err
    assert f"INFO [probe {os.getpid()}] evoskill.probe: hello world" in err


def test_setup_logging_idempotent_no_duplicate_handlers(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    log_path = tmp_path / "app.log"
    settings = Settings(log_file=str(log_path), log_level="INFO", _env_file=None)

    setup_logging(settings, "api")
    setup_logging(settings, "api")

    logging.getLogger("evoskill.dup_check").info("once only")

    lines = log_path.read_text(encoding="utf-8").splitlines()
    matching = [line for line in lines if "once only" in line]
    assert len(matching) == 1

    err_lines = [line for line in capsys.readouterr().err.splitlines() if "once only" in line]
    assert len(err_lines) == 1

    # Reconfiguring to a different file closes/replaces the previous handler cleanly
    second_path = tmp_path / "second.log"
    setup_logging(Settings(log_file=str(second_path), log_level="INFO", _env_file=None), "mcp")
    logging.getLogger("evoskill.dup_check").info("second target")

    assert "second target" not in log_path.read_text(encoding="utf-8")
    second_lines = second_path.read_text(encoding="utf-8").splitlines()
    assert len(second_lines) == 1
    assert f"[mcp {os.getpid()}] evoskill.dup_check: second target" in second_lines[0]


def test_setup_logging_empty_log_file_does_not_create_file(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.chdir(tmp_path)
    settings = Settings(log_file="", log_level="INFO", _env_file=None)
    setup_logging(settings, "seed")

    logging.getLogger("evoskill.stderr_only").info("stderr only message")

    assert list(tmp_path.iterdir()) == []
    err = capsys.readouterr().err
    assert f"INFO [seed {os.getpid()}] evoskill.stderr_only: stderr only message" in err


def test_setup_logging_respects_log_level(tmp_path: Path) -> None:
    log_path = tmp_path / "warn.log"
    settings = Settings(log_file=str(log_path), log_level="WARNING", _env_file=None)
    setup_logging(settings, "demo")

    test_logger = logging.getLogger("evoskill.level_check")
    test_logger.info("should not be logged")
    test_logger.warning("should be logged")

    content = log_path.read_text(encoding="utf-8")
    assert "should not be logged" not in content
    assert f"WARNING [demo {os.getpid()}] evoskill.level_check: should be logged" in content


def test_setup_logging_creates_missing_parent_directories(tmp_path: Path) -> None:
    log_path = tmp_path / "nested" / "logs" / "app.log"
    assert not log_path.parent.exists()

    settings = Settings(log_file=str(log_path), log_level="INFO", _env_file=None)
    setup_logging(settings, "mcp")
    logging.getLogger("evoskill.mkdir_check").info("created parent dirs")

    assert log_path.is_file()
    assert "created parent dirs" in log_path.read_text(encoding="utf-8")


def test_setup_logging_appends_and_routes_uvicorn_logs(tmp_path: Path) -> None:
    log_path = tmp_path / "shared.log"

    # Simulate uvicorn having installed its own non-propagating handler beforehand
    uv_access = logging.getLogger("uvicorn.access")
    uv_access.propagate = False
    uv_access.addHandler(logging.NullHandler())

    settings = Settings(log_file=str(log_path), log_level="INFO", _env_file=None)
    setup_logging(settings, "mcp")
    logging.getLogger("uvicorn.error").info("Uvicorn running on http://127.0.0.1:8790")

    setup_logging(settings, "api")
    logging.getLogger("uvicorn.access").info(
        '%s - "%s %s HTTP/%s" %d', "127.0.0.1:50000", "GET", "/api/sessions", "1.1", 200
    )

    content = log_path.read_text(encoding="utf-8")
    pid = os.getpid()
    assert (
        f"INFO [mcp {pid}] uvicorn.error: Uvicorn running on http://127.0.0.1:8790" in content
    )
    assert (
        f'INFO [api {pid}] uvicorn.access: 127.0.0.1:50000 - "GET /api/sessions HTTP/1.1" 200'
        in content
    )


def test_setup_logging_rejects_empty_component(tmp_path: Path) -> None:
    settings = Settings(log_file=str(tmp_path / "app.log"), _env_file=None)
    with pytest.raises(ValidationError):
        setup_logging(settings, "   ")


def test_settings_embedding_input_types_defaults_env_and_empty_string(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("EVOSKILL_EMBEDDING_QUERY_TYPE", raising=False)
    monkeypatch.delenv("EVOSKILL_EMBEDDING_DOCUMENT_TYPE", raising=False)
    get_settings.cache_clear()
    try:
        default_cfg = Settings(_env_file=None)
        assert default_cfg.embedding_query_type is None
        assert default_cfg.embedding_document_type is None

        empty_cfg = Settings(
            embedding_query_type="",
            embedding_document_type="   ",
            _env_file=None,
        )
        assert empty_cfg.embedding_query_type is None
        assert empty_cfg.embedding_document_type is None

        monkeypatch.setenv("EVOSKILL_EMBEDDING_QUERY_TYPE", "  query  ")
        monkeypatch.setenv("EVOSKILL_EMBEDDING_DOCUMENT_TYPE", "passage")
        env_cfg = Settings(_env_file=None)
        assert env_cfg.embedding_query_type == "query"
        assert env_cfg.embedding_document_type == "passage"

        monkeypatch.setenv("EVOSKILL_EMBEDDING_QUERY_TYPE", "")
        monkeypatch.setenv("EVOSKILL_EMBEDDING_DOCUMENT_TYPE", "  ")
        cleared_cfg = Settings(_env_file=None)
        assert cleared_cfg.embedding_query_type is None
        assert cleared_cfg.embedding_document_type is None
    finally:
        get_settings.cache_clear()
