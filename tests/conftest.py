"""Pytest configuration and real PostgreSQL test database fixtures."""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path
from urllib.parse import urlparse, urlunparse

import psycopg
import pytest
from psycopg import sql

from src.core.config import Settings, get_settings
from src.db.repos import Repositories

DEFAULT_TEST_DATABASE_URL = "postgresql://evoskill:evoskill@localhost:5433/evoskill_test"
SCHEMA_PATH = Path(__file__).resolve().parents[1] / "src" / "db" / "schema.sql"


@pytest.fixture(autouse=True)
def _isolate_settings_env(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Isolate Settings from user .env and external EVOSKILL_* env vars during tests."""
    for key in list(os.environ):
        if key.upper().startswith("EVOSKILL_") and key.upper() != "EVOSKILL_TEST_DATABASE_URL":
            monkeypatch.delenv(key, raising=False)
    monkeypatch.setitem(Settings.model_config, "env_file", None)
    get_settings.cache_clear()
    try:
        yield
    finally:
        get_settings.cache_clear()


def _ensure_test_database(database_url: str) -> None:
    parsed = urlparse(database_url)
    db_name = parsed.path.lstrip("/")
    if not db_name:
        raise ValueError(f"Test database URL is missing database name: {database_url!r}")

    admin_url = urlunparse(parsed._replace(path="/postgres"))
    with psycopg.connect(admin_url, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", (db_name,))
            if cur.fetchone() is None:
                cur.execute(
                    sql.SQL("CREATE DATABASE {}").format(sql.Identifier(db_name))
                )

    schema_sql = SCHEMA_PATH.read_text(encoding="utf-8")
    with psycopg.connect(database_url, autocommit=True) as conn:
        conn.execute(schema_sql)


@pytest.fixture(scope="session")
def test_database_url() -> str:
    url = os.environ.get("EVOSKILL_TEST_DATABASE_URL", DEFAULT_TEST_DATABASE_URL)
    _ensure_test_database(url)
    return url


@pytest.fixture()
def repo(test_database_url: str) -> Iterator[Repositories]:
    repository = Repositories(test_database_url)
    repository.reset()
    yield repository
