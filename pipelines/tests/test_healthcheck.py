from __future__ import annotations

import os
import socket
from collections.abc import Callable

import pytest
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncEngine

from mandimind.common import Settings, create_engine
from mandimind.pipelines.healthcheck import (
    DatabaseUnreachableError,
    healthcheck_flow,
    run_healthcheck,
)


def _closed_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port: int = s.getsockname()[1]
    return port


def _engine_for(url: str) -> Callable[[], AsyncEngine]:
    return lambda: create_engine(Settings(_env_file=None, database_url=SecretStr(url)))


async def test_unreachable_database_fails_the_run() -> None:
    factory = _engine_for(f"postgresql+asyncpg://mm:pw@127.0.0.1:{_closed_port()}/mm")
    with pytest.raises(DatabaseUnreachableError):
        await run_healthcheck(factory)


def test_flow_is_registered_under_its_public_name() -> None:
    assert healthcheck_flow.name == "healthcheck"


@pytest.mark.integration
async def test_reachable_database_returns_status() -> None:
    url = os.environ.get("MM_TEST_DATABASE_URL")
    if not url:
        pytest.skip("MM_TEST_DATABASE_URL not set")
    status = await run_healthcheck(_engine_for(url))
    assert status.reachable
    assert "postgis" in status.extensions
