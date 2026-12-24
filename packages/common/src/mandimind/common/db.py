"""Database engine factory and a connectivity probe used by health checks.

The probe reports what it actually measured (server version, installed extensions, applied
schema revision, latency). It never raises: a health check has to describe a failure, not crash.
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from mandimind.common.config import Settings, get_settings


@dataclass(frozen=True, slots=True)
class DatabaseStatus:
    """Result of one probe against the serving database."""

    reachable: bool
    latency_ms: float | None = None
    server_version: str | None = None
    extensions: dict[str, str] = field(default_factory=dict)
    schema_revision: str | None = None
    #: Exception class name only, so a DSN or password can never leak into a response.
    error: str | None = None


def create_engine(settings: Settings | None = None) -> AsyncEngine:
    """An async SQLAlchemy engine for the configured database."""
    s = settings or get_settings()
    return create_async_engine(
        s.database_url.get_secret_value(),
        pool_pre_ping=True,
        pool_size=5,
        max_overflow=5,
        connect_args={"timeout": s.db_connect_timeout_s},
    )


async def check_database(engine: AsyncEngine, *, timeout_s: float = 3.0) -> DatabaseStatus:
    """Connect, read server version, extensions and Alembic revision; time the round trip."""
    start = time.perf_counter()
    try:
        async with asyncio.timeout(timeout_s), engine.connect() as conn:
            version = (await conn.execute(text("SHOW server_version"))).scalar_one()
            ext_rows = (
                await conn.execute(text("SELECT extname, extversion FROM pg_extension"))
            ).all()
            has_alembic = (
                await conn.execute(text("SELECT to_regclass('public.alembic_version') IS NOT NULL"))
            ).scalar_one()
            revision = None
            if has_alembic:
                revision = (
                    await conn.execute(text("SELECT version_num FROM alembic_version LIMIT 1"))
                ).scalar_one_or_none()
    except Exception as exc:  # noqa: BLE001 - the probe reports failures, it never raises them
        return DatabaseStatus(reachable=False, error=type(exc).__name__)

    return DatabaseStatus(
        reachable=True,
        latency_ms=round((time.perf_counter() - start) * 1000, 1),
        server_version=str(version),
        extensions={str(name): str(ver) for name, ver in ext_rows},
        schema_revision=None if revision is None else str(revision),
    )
