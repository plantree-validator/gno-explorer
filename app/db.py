"""Async database layer (psycopg 3 + pool).

Queries live in the routers; this module only exposes the pool + a few
startup helpers (schema migration, network state upsert).
"""
from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import AsyncIterator, Optional

from psycopg import AsyncConnection
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

log = logging.getLogger("gno-explorer.db")

SCHEMA_PATH = Path(__file__).resolve().parent / "schema.sql"


def database_url() -> str:
    """Build a libpq conninfo string from env vars.

    Expected vars (with sensible defaults for docker-compose):
        PGHOST / PGPORT / PGDATABASE / PGUSER / PGPASSWORD
    or the single DATABASE_URL env var.
    """
    url = os.environ.get("DATABASE_URL")
    if url:
        return url
    host = os.environ.get("PGHOST", "postgres")
    port = os.environ.get("PGPORT", "5432")
    user = os.environ.get("PGUSER", "gno")
    pw = os.environ.get("PGPASSWORD", "gno")
    db = os.environ.get("PGDATABASE", "gno_explorer")
    return f"host={host} port={port} user={user} password={pw} dbname={db}"


class DB:
    """Thin wrapper around a psycopg AsyncConnectionPool with row_factory dict."""

    def __init__(self, conninfo: str, min_size: int = 1, max_size: int = 8):
        self.conninfo = conninfo
        self._pool: Optional[AsyncConnectionPool] = None
        self.min_size = min_size
        self.max_size = max_size

    async def open(self) -> None:
        self._pool = AsyncConnectionPool(
            self.conninfo,
            min_size=self.min_size,
            max_size=self.max_size,
            open=False,
            kwargs={"row_factory": dict_row, "autocommit": False},
        )
        await self._pool.open(wait=True, timeout=30)

    async def close(self) -> None:
        if self._pool is not None:
            await self._pool.close()
            self._pool = None

    @asynccontextmanager
    async def connection(self) -> AsyncIterator[AsyncConnection]:
        assert self._pool is not None, "DB.open() not called"
        async with self._pool.connection() as conn:
            yield conn

    async def migrate(self) -> None:
        """Apply schema.sql under a session-level advisory lock so concurrent
        callers (multiple gunicorn workers, indexer starting simultaneously)
        don't race CREATE TABLE IF NOT EXISTS and trip a unique constraint."""
        ddl = SCHEMA_PATH.read_text(encoding="utf-8")
        async with self.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute("SELECT pg_advisory_lock(%s)", (0x676E6F65787031,))  # 'gnoexp1'
                try:
                    await cur.execute(ddl)
                finally:
                    await cur.execute("SELECT pg_advisory_unlock(%s)", (0x676E6F65787031,))
            await conn.commit()
        log.info("database schema applied")

    async def seed_network(self, network_id: str, chain_id: str) -> None:
        async with self.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    INSERT INTO network_state (network_id, chain_id, tip_height, indexed_height)
                    VALUES (%s, %s, 0, 0)
                    ON CONFLICT (network_id) DO UPDATE SET chain_id = EXCLUDED.chain_id
                    """,
                    (network_id, chain_id),
                )
            await conn.commit()

    async def fetch_one(self, sql: str, params: tuple = ()):
        async with self.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(sql, params)
                return await cur.fetchone()

    async def fetch_all(self, sql: str, params: tuple = ()):
        async with self.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(sql, params)
                return await cur.fetchall()

    async def execute(self, sql: str, params: tuple = ()) -> None:
        async with self.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(sql, params)
            await conn.commit()


async def build_and_open(min_size: int = 1, max_size: int = 8) -> DB:
    db = DB(database_url(), min_size=min_size, max_size=max_size)
    await db.open()
    return db
