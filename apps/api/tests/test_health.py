from __future__ import annotations

import os
import socket

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from mandimind.api.main import create_app
from mandimind.api.routes.health import HealthResponse
from mandimind.common import Settings


def _closed_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port: int = s.getsockname()[1]
    return port


def _settings(url: str) -> Settings:
    return Settings(_env_file=None, env="test", log_json=True, database_url=SecretStr(url))


def test_health_reports_unreachable_database_as_503() -> None:
    app = create_app(_settings(f"postgresql+asyncpg://mm:pw@127.0.0.1:{_closed_port()}/mm"))
    with TestClient(app) as client:
        r = client.get("/v1/health")
    assert r.status_code == 503
    assert r.headers["cache-control"] == "no-store"
    body = HealthResponse.model_validate(r.json())
    assert body.status == "degraded"
    assert body.environment == "test"
    assert body.database.reachable is False
    assert body.database.postgis_version is None
    assert body.database.error


def test_openapi_is_versioned_and_lists_health() -> None:
    app = create_app(_settings(f"postgresql+asyncpg://mm:pw@127.0.0.1:{_closed_port()}/mm"))
    with TestClient(app) as client:
        spec = client.get("/v1/openapi.json").json()
    assert "/v1/health" in spec["paths"]
    assert spec["info"]["title"] == "MandiMind API"


def test_cors_allows_only_configured_origins() -> None:
    s = _settings(f"postgresql+asyncpg://mm:pw@127.0.0.1:{_closed_port()}/mm")
    app = create_app(s)
    with TestClient(app) as client:
        ok = client.get("/v1/health", headers={"Origin": "http://localhost:3000"})
        bad = client.get("/v1/health", headers={"Origin": "https://evil.example"})
    assert ok.headers.get("access-control-allow-origin") == "http://localhost:3000"
    assert "access-control-allow-origin" not in bad.headers


@pytest.mark.integration
def test_health_ok_against_migrated_database() -> None:
    url = os.environ.get("MM_TEST_DATABASE_URL")
    if not url:
        pytest.skip("MM_TEST_DATABASE_URL not set")
    with TestClient(create_app(_settings(url))) as client:
        r = client.get("/v1/health")
    assert r.status_code == 200, r.text
    body = HealthResponse.model_validate(r.json())
    assert body.status == "ok"
    assert body.database.postgis_version
    assert body.database.schema_revision == "0001"
