"""``healthcheck`` flow: probe the serving database on a schedule.

It exists so the worker has a real job from day one and so a broken database shows up as a
failed flow run in the Prefect UI, not as silence.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict
from typing import Any

from prefect import flow, get_run_logger
from sqlalchemy.ext.asyncio import AsyncEngine

from mandimind.common import DatabaseStatus, check_database, create_engine


class DatabaseUnreachableError(RuntimeError):
    """Raised so Prefect marks the run as failed."""


async def run_healthcheck(
    engine_factory: Callable[[], AsyncEngine] = create_engine,
) -> DatabaseStatus:
    """Probe once, always disposing the engine. Raises if the database is unreachable."""
    engine = engine_factory()
    try:
        status = await check_database(engine)
    finally:
        await engine.dispose()
    if not status.reachable:
        msg = f"database unreachable ({status.error})"
        raise DatabaseUnreachableError(msg)
    return status


@flow(name="healthcheck", retries=1, retry_delay_seconds=10)
async def healthcheck_flow() -> dict[str, Any]:
    status = await run_healthcheck()
    get_run_logger().info(
        "database ok: postgres %s, postgis %s, schema %s, %.1f ms",
        status.server_version,
        status.extensions.get("postgis"),
        status.schema_revision,
        status.latency_ms,
    )
    return asdict(status)
