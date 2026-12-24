# 0003. Orchestration: Prefect 3

- Status: accepted
- Date: 2026-12-22

## Context

The work runs as flows: a daily refresh (ingest → quality → features → forecast → decisions →
agent → cache warm), backfills, and a weekly or monthly retrain. We need retries, schedules, a
run history UI, failure alerts, and something three students can learn quickly.

## Decision

We use **Prefect 3**.
- Flows are plain decorated Python functions that are also callable in tests.
- Locally, the `prefect` Compose service runs the server and UI on port 4200. The `worker`
  service serves the scheduled deployments with `prefect.serve(...)`, so there is no separate
  work-pool infrastructure to run.
- In production the same worker image runs on ECS or EC2 (ADR to follow in M8).

## Alternatives considered

- **Dagster.** Its asset-centric model and lineage are excellent for a data platform, but they
  bring more concepts (assets, resources, IO managers, definitions) than a 6-commodity pipeline
  needs. Its learning curve competes with the actual research.
- **Airflow.** It is heavy to run locally, and DAG files are awkward to unit-test.
- **cron + scripts.** No run history, retries or UI. Failures would be silent, which breaks the
  "keep serving last good forecasts and alert" requirement.

## Consequences

- Flow logic stays in plain async functions (for example `run_healthcheck`) that tests call
  directly, without a Prefect server. The `@flow` wrapper only adds retries, logging and
  scheduling.
- Prefect is a large dependency. Only the worker image carries it.
