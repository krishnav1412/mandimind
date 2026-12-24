# Module: `pipelines` (`mandimind.pipelines`)

**Owner:** Shreyash Gavhane

## What it does (M0)

- The **`healthcheck` flow** probes the serving database every 15 minutes. If the database is
  unreachable it raises `DatabaseUnreachableError`, so the run shows as *Failed* in the Prefect
  UI instead of passing silently.
- **`serve.py`** is the worker entry point. It serves every scheduled deployment from one
  process: `python -m mandimind.pipelines.serve`.

## Why it is designed this way

- **Logic in plain functions, orchestration in decorators.** `run_healthcheck()` is an ordinary
  async function that takes an engine factory. Tests call it directly, with no Prefect server.
  `@flow` adds only retries, logging and scheduling. Every M1+ flow follows this pattern.
- **`serve()` instead of work pools.** One long-running process with cron schedules has the
  fewest moving parts that still gives run history, retries and a UI. See
  [ADR 0003](../adr/0003-orchestration-prefect.md).

## Likely viva questions

**Why fail the flow instead of logging a warning?**
The M8 requirement is "alert on failure, keep serving the last good forecasts". Alerts hang off
failed runs, so a warning nobody reads is how stale data goes unnoticed.

**Why does the worker wait for the API in Compose?**
The API container runs the migrations. Waiting for it means the worker never probes a database
whose schema hasn't been created yet.
