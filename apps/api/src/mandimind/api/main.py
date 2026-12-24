"""Application factory. Run with ``uvicorn --factory mandimind.api.main:create_app``."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from mandimind.api import __version__
from mandimind.api.routes import health
from mandimind.common import Settings, configure_logging, create_engine, get_logger, get_settings


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level, json=settings.log_json)
    log = get_logger("mandimind.api")

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engine = create_engine(settings)
        app.state.engine = engine
        app.state.settings = settings
        log.info("api_started", version=__version__, env=settings.env, git_sha=settings.git_sha)
        try:
            yield
        finally:
            await engine.dispose()

    app = FastAPI(
        title="MandiMind API",
        version=__version__,
        summary="Price intelligence for Indian pulse markets.",
        lifespan=lifespan,
        docs_url="/docs",
        redoc_url=None,
        openapi_url="/v1/openapi.json",
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_methods=["GET"],
        allow_headers=["*"],
    )
    app.include_router(health.router, prefix="/v1")
    return app
