# Module: `pipelines` (`mandimind.pipelines`)

**Owner:** Shreyash Gavhane

## What it does (M0)

- The **`healthcheck` flow** probes the serving database every 15 minutes. If the database is
  unreachable it raises `DatabaseUnreachableError`, so the run shows as *Failed* in the Prefect
  UI instead of passing silently.
- **`serve.py`** is the worker entry point. It serves every scheduled deployment from one
  process: `python -m mandimind.pipelines.serve`.

## What it does (M1): data jobs

`mandimind.pipelines.data` holds the jobs as plain functions. `data_flows` wraps them for Prefect
and the command line (`python -m mandimind.pipelines.data_flows <command>`).

| Command | Network | What it does |
|---|---|---|
| `make fetch-history` | yes | Fills `data/raw` from 2010 (prices), 2001 (weather, MODIS), 2017 (Sentinel-2, GDELT). Resumable: final periods already cached are skipped, and weather stops at its daily budget and continues on the next run. On the first run it also writes `config/mandis.json` if there isn't one. |
| `make backfill` | **no** | Rebuilds `data/interim` and `data/processed` from cached raw files, validates every table with Pandera, writes the quality report. |
| `make refresh` | yes | Re-fetches the still-revisable window (prices: last 45 days + a month), the current weather year, the current NDVI year and recent policy documents, then runs the build. |
| `make select-mandis` | no | Re-runs mandi selection and rewrites `config/mandis.json` + `docs/data/mandi-selection.md`. Review the diff before committing. |

The worker serves `refresh` daily at 07:00 IST (`serve.py`). A source that fails is logged in
`data/processed/quality/fetch_log.jsonl` and listed in the quality report. It never stops the
other sources.

## Why it is designed this way

- **Logic in plain functions, orchestration in decorators.** `run_healthcheck()` is an ordinary
  async function that takes an engine factory. Tests call it directly, with no Prefect server.
  `@flow` adds only retries, logging and scheduling. Every M1+ flow follows this pattern.
- **`serve()` instead of work pools.** One long-running process with cron schedules has the
  fewest moving parts that still gives run history, retries and a UI. See
  [ADR 0003](../adr/0003-orchestration-prefect.md).

## Likely viva questions

**Why is `backfill` offline?**
Reproducibility. Anyone with the same raw cache gets the same tables, without depending on what
a website serves today. Fetching and building are separate, so a flaky source can never corrupt
a build.

**Why doesn't `build` pick the mandis itself?**
The forecast universe is a decision someone should review. `build` reads `config/mandis.json`.
Only `select-mandis` writes it, so a change shows up as a diff in code review.

**Why fail the flow instead of logging a warning?**
The M8 requirement is "alert on failure, keep serving the last good forecasts". Alerts hang off
failed runs, so a warning nobody reads is how stale data goes unnoticed.

**Why does the worker wait for the API in Compose?**
The API container runs the migrations. Waiting for it means the worker never probes a database
whose schema hasn't been created yet.
