# syntax=docker/dockerfile:1.7
# Python services. Targets: `api` (FastAPI + migrations) and `worker` (Prefect flows and server).
# Build context is the repository root.

ARG PYTHON_IMAGE=python:3.12-slim-bookworm

FROM ${PYTHON_IMAGE} AS base
COPY --from=ghcr.io/astral-sh/uv:0.14.0 /uv /uvx /bin/
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    PYTHONUNBUFFERED=1
WORKDIR /app

# Lockfile and every workspace member's pyproject first, so dependency layers cache across code edits.
FROM base AS manifests
COPY pyproject.toml uv.lock ./
COPY packages/common/pyproject.toml packages/common/
COPY packages/ingest/pyproject.toml packages/ingest/
COPY packages/features/pyproject.toml packages/features/
COPY packages/models/pyproject.toml packages/models/
COPY packages/agent/pyproject.toml packages/agent/
COPY packages/decision/pyproject.toml packages/decision/
COPY packages/eval/pyproject.toml packages/eval/
COPY apps/api/pyproject.toml apps/api/
COPY pipelines/pyproject.toml pipelines/

FROM manifests AS build-api
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-install-workspace --package mandimind-api
COPY packages packages
COPY apps/api apps/api
COPY pipelines pipelines
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-editable --package mandimind-api

FROM manifests AS build-worker
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-install-workspace --package mandimind-pipelines
COPY packages packages
COPY apps/api apps/api
COPY pipelines pipelines
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-editable --package mandimind-pipelines

FROM ${PYTHON_IMAGE} AS runtime
ARG GIT_SHA=""
ENV PATH="/app/.venv/bin:${PATH}" \
    PYTHONUNBUFFERED=1 \
    MM_GIT_SHA=${GIT_SHA}
RUN useradd --create-home --uid 10001 mandimind \
 && mkdir -p /data/prefect \
 && chown -R mandimind /data
WORKDIR /app

FROM runtime AS api
COPY --from=build-api /app/.venv /app/.venv
COPY apps/api/alembic.ini apps/api/alembic.ini
COPY apps/api/migrations apps/api/migrations
USER mandimind
EXPOSE 8000
CMD ["sh", "-c", "alembic -c apps/api/alembic.ini upgrade head && exec uvicorn --factory mandimind.api.main:create_app --host 0.0.0.0 --port 8000 --proxy-headers"]

FROM runtime AS worker
COPY --from=build-worker /app/.venv /app/.venv
# Reviewed configuration (commodity names, aliases, mandi selection, seasons) travels with the code.
COPY config config
RUN mkdir -p /data/lake && chown mandimind /data/lake
USER mandimind
ENV PREFECT_HOME=/data/prefect \
    MM_DATA_DIR=/data/lake \
    MM_CONFIG_DIR=/app/config
CMD ["python", "-m", "mandimind.pipelines.serve"]
