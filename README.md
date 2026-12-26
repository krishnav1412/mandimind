# MandiMind

[![ci](https://github.com/krishnav1412/mandimind/actions/workflows/ci.yml/badge.svg)](https://github.com/krishnav1412/mandimind/actions/workflows/ci.yml)

**AI-driven price intelligence for Indian pulse markets.** MandiMind is a final-year capstone at
VIT Vellore, built to publication standard by Krishnav Agarwal, Shreyash Gavhane and Hridham Saha
(guide: Banupriya R.).

For six pulses (masur, tur, chana, moong, urad, dry peas) across about 25 major mandis, MandiMind
will:
- build a multi-source daily dataset (prices and arrivals, weather, satellite NDVI, policy events);
- forecast modal prices 7, 30 and 90 days ahead with P10/P50/P90 intervals;
- turn those forecasts into risk-aware storage and selling decisions;
- serve all of it through a web app and a public API.

## Status

| Milestone | State |
|---|---|
| M0: repo, tooling, CI, Docker Compose, ADRs, design tokens | done: CI green, including the full Compose stack |
| M1: data layer + quality report | code done; first real backfill needs the data.gov.in key and Earth Engine (see below) |
| M2–M9 | not started |

No market data, forecasts or results exist yet. This README will show real numbers only once
the pipelines have produced them.

| Status page | Design system |
|---|---|
| ![Status page, dark](docs/screenshots/m0/status-dark-desktop.png) | ![Design system, light](docs/screenshots/m0/design-light-desktop.png) |

## Research gaps addressed

1. Price-only models dominate the literature.
2. There is no satellite link to Indian mandi prices.
3. Policy and news are ignored.
4. Pulses are under-studied.
5. Forecasts are point-only and narrow in scope.
6. There is no layer that turns forecasts into decisions.

## Quickstart

Prerequisites: [uv](https://docs.astral.sh/uv/), Node 22, GNU make and Docker Desktop. On
Windows, install the first three with winget:

```powershell
winget install astral-sh.uv ezwinports.make OpenJS.NodeJS.LTS
```

```bash
make install   # Python workspace (uv) + web dependencies (npm)
make dev       # db, api, web, mlflow, prefect, worker; waits for every healthcheck
make check     # lint, type-check, tests, OpenAPI contract
make e2e       # Playwright: every page, both themes, desktop + mobile, axe checks
```

### Data (Milestone 1)

Copy `.env.example` to `.env` and set:

- `MM_DATAGOVIN_API_KEY`: free key from [data.gov.in](https://data.gov.in) (prices and crop statistics);
- `MM_EE_PROJECT`: a Google Cloud project registered for non-commercial
  [Earth Engine](https://earthengine.google.com/noncommercial/) use; then run `uv run earthengine authenticate` once (NDVI).

```bash
make fetch-history   # download raw history (resumable; weather spreads over 3-4 daily runs)
make backfill        # rebuild every lake table from the raw cache, offline
make refresh         # daily: re-fetch the recent window, then rebuild
```

Missing keys don't break anything: the build still runs, and the quality report
(`data/processed/quality/quality_report.json`) marks those sources `not_configured`. Sources and why
they are accessed the way they are: [ADR 0011](docs/adr/0011-data-sources-and-access.md).

| Service | URL |
|---|---|
| Web | http://localhost:3000 |
| API docs | http://localhost:8000/docs |
| Prefect UI | http://localhost:4200 |
| MLflow | http://localhost:5000 |

## Repository layout

```
apps/web        Next.js + TypeScript frontend
apps/api        FastAPI service (/v1) + Alembic migrations
packages/       common · ingest · features · models · agent · decision · eval
pipelines/      Prefect flows
infra/          Dockerfiles (Terraform in M8)
docs/           architecture, ADRs, module explainers, screenshots
```

Start with [docs/architecture.md](docs/architecture.md), the [ADRs](docs/adr/) and the
[module explainers](docs/modules/). The full specification is
[docs/BUILD_PROMPT.md](docs/BUILD_PROMPT.md).

## License

Code: [MIT](LICENSE). Data sources keep their own licenses; the dataset card (M9) will list them.
