"""``GET /v1/health``: what the service can actually see right now.

Returns 200 when the database is reachable and has PostGIS, 503 otherwise. Every field is
measured on this request; nothing is cached or assumed.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, Field

from mandimind.api import __version__
from mandimind.common import Settings, check_database

router = APIRouter(tags=["health"])


class DatabaseHealth(BaseModel):
    reachable: bool
    latency_ms: float | None = Field(description="Round trip for the probe queries, milliseconds.")
    server_version: str | None
    postgis_version: str | None
    schema_revision: str | None = Field(description="Alembic revision applied to the database.")
    error: str | None = Field(description="Exception class if the probe failed.")


class HealthResponse(BaseModel):
    status: Literal["ok", "degraded"]
    service: Literal["mandimind-api"] = "mandimind-api"
    version: str
    git_sha: str | None
    environment: Literal["dev", "test", "prod"]
    checked_at: datetime
    database: DatabaseHealth


@router.get(
    "/health",
    response_model=HealthResponse,
    responses={503: {"model": HealthResponse, "description": "A dependency is unavailable."}},
)
async def get_health(request: Request, response: Response) -> HealthResponse:
    settings: Settings = request.app.state.settings
    db = await check_database(request.app.state.engine)
    postgis = db.extensions.get("postgis")
    healthy = db.reachable and postgis is not None

    response.status_code = 200 if healthy else 503
    response.headers["Cache-Control"] = "no-store"
    return HealthResponse(
        status="ok" if healthy else "degraded",
        version=__version__,
        git_sha=settings.git_sha,
        environment=settings.env,
        checked_at=datetime.now(UTC),
        database=DatabaseHealth(
            reachable=db.reachable,
            latency_ms=db.latency_ms,
            server_version=db.server_version,
            postgis_version=postgis,
            schema_revision=db.schema_revision,
            error=db.error,
        ),
    )
