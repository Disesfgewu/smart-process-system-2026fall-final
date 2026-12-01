"""Base repository: psycopg connection handling, error mapping and query helpers."""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from typing import Any

import psycopg
from pgvector.psycopg import register_vector
from psycopg.rows import dict_row

from src.core.errors import BackendError, NotFoundError, ValidationError

logger = logging.getLogger("src.db.repos")


class BaseRepository:
    """Template-method base providing psycopg connection handling and query helpers."""

    def __init__(self, database_url: str) -> None:
        self._database_url = database_url

    @contextmanager
    def _cursor(self) -> Iterator[psycopg.Cursor[dict[str, Any]]]:
        try:
            with psycopg.connect(self._database_url, row_factory=dict_row) as conn:
                register_vector(conn)
                with conn.cursor() as cur:
                    yield cur
        except (
            psycopg.errors.UniqueViolation,
            psycopg.errors.ForeignKeyViolation,
            psycopg.errors.DataError,
        ) as exc:
            raise ValidationError(f"Database constraint violation: {exc}") from exc
        except psycopg.Error as exc:
            logger.error("Database operation failed: %s", exc)
            raise BackendError(f"Database error: {exc}") from exc

    def _fetch_one[T](
        self,
        sql: str,
        params: Sequence[Any],
        mapper: Callable[[dict[str, Any]], T],
        not_found: str,
    ) -> T:
        with self._cursor() as cur:
            cur.execute(sql, params)
            row = cur.fetchone()
        if row is None:
            raise NotFoundError(not_found)
        return mapper(row)

    def _fetch_optional[T](
        self,
        sql: str,
        params: Sequence[Any],
        mapper: Callable[[dict[str, Any]], T],
    ) -> T | None:
        with self._cursor() as cur:
            cur.execute(sql, params)
            row = cur.fetchone()
        return mapper(row) if row is not None else None

    def _fetch_all[T](
        self,
        sql: str,
        params: Sequence[Any],
        mapper: Callable[[dict[str, Any]], T],
    ) -> list[T]:
        with self._cursor() as cur:
            cur.execute(sql, params)
            rows = cur.fetchall()
        return [mapper(row) for row in rows]

    def _insert_returning[T](
        self,
        sql: str,
        params: Sequence[Any],
        mapper: Callable[[dict[str, Any]], T],
    ) -> T:
        with self._cursor() as cur:
            cur.execute(sql, params)
            row = cur.fetchone()
        assert row is not None
        return mapper(row)
