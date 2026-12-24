# Architecture

> Status: Milestone 0. This document describes what exists now; later sections appear as each
> milestone lands.

## Running services (`make dev`)

```mermaid
flowchart LR
  browser([Browser])
  subgraph compose[Docker Compose]
    web[web<br/>Next.js standalone :3000]
    api[api<br/>FastAPI :8000]
    db[(db<br/>Postgres 17 + PostGIS)]
    prefect[prefect<br/>server + UI :4200]
    worker[worker<br/>Prefect flows]
    mlflow[mlflow<br/>tracking :5000]
  end
  browser -->|HTML, JS| web
  browser -->|/v1/* JSON, CORS| api
  api -->|async SQLAlchemy| db
  api -. "alembic upgrade on start" .-> db
  worker -->|healthcheck flow, every 15 min| db
  worker -->|runs, logs| prefect
  browser -->|UI| prefect
  browser -->|UI| mlflow
```

The services start in dependency order: `db` → `api`, which runs migrations → `web` and
`worker`. `prefect` and `mlflow` have no upstream dependencies.

## Code layout

| Path | Owner | What it is |
|---|---|---|
| `packages/common` | all | settings, structured logging, DB engine + probe |
| `packages/ingest` | Shreyash | source connectors (M1) |
| `packages/features` | Shreyash | as-of joins, features (M1–M3) |
| `packages/models` | Krishnav | forecasting models (M2–M3) |
| `packages/eval` | Krishnav | rolling-origin harness, metrics, DM tests (M2) |
| `packages/decision` | Krishnav | decision engine + backtester (M5) |
| `packages/agent` | Hridham | policy & news extraction (M4) |
| `apps/api` | Hridham | FastAPI service, Alembic migrations |
| `apps/web` | Hridham | Next.js app, design tokens |
| `pipelines` | Shreyash | Prefect flows |
| `infra` | Hridham | Dockerfiles; Terraform in M8 |

Dependency rule: everything may depend on `common`, but `common` depends on nothing internal.
`apps/` and `pipelines/` may depend on `packages/`, never the reverse. Nothing imports
`notebooks/`.

## Contracts

See [ADR 0008](adr/0008-data-contracts.md). The API's OpenAPI document is generated into
`apps/web/src/lib/schemas/openapi.json` (`make openapi`), and a Vitest contract test compares it
field by field with the web app's Zod schemas.
