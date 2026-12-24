from __future__ import annotations

import os
import socket

import pytest
from pydantic import SecretStr

from mandimind.common.config import Settings
from mandimind.common.db import check_database, create_engine


def _closed_port() -> int:
    """A localhost port with nothing listening on it."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port: int = s.getsockname()[1]
    return port


async def test_unreachable_database_is_reported_not_raised() -> None:
    url = f"postgresql+asyncpg://mm:secret-pw@127.0.0.1:{_closed_port()}/mm"
    engine = create_engine(Settings(_env_file=None, database_url=SecretStr(url)))
    try:
        status = await check_database(engine, timeout_s=5)
    finally:
        await engine.dispose()
    assert status.reachable is False
    assert status.latency_ms is None
    assert status.error  # exception class name
    assert "secret-pw" not in status.error


@pytest.mark.integration
async def test_real_database_reports_postgis() -> None:
    url = os.environ.get("MM_TEST_DATABASE_URL")
    if not url:
        pytest.skip("MM_TEST_DATABASE_URL not set")
    engine = create_engine(Settings(_env_file=None, database_url=SecretStr(url)))
    try:
        status = await check_database(engine)
    finally:
        await engine.dispose()
    assert status.reachable is True
    assert status.latency_ms is not None
    assert status.server_version
    assert "postgis" in status.extensions
