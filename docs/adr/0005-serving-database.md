# 0005. Serving database: PostgreSQL 17 + PostGIS (TimescaleDB not adopted)

- Status: accepted
- Date: 2026-12-22

## Context

The API serves prices, forecasts, NDVI by district, and policy events. Market and district
geometry needs spatial queries. The spec allows TimescaleDB "if helpful".

## Decision

We use **PostgreSQL 17 with PostGIS 3.7** (`postgis/postgis:17-3.7` locally). Alembic owns the
schema. Migration `0001` enables PostGIS.

TimescaleDB is **not** adopted. The M0 proposal included it, but the numbers don't justify it.
About 25 mandis × 6 pulses × ~15 years × 365 days comes to roughly 0.8 M price rows; forecasts
add a few million at most. Plain Postgres with a `(commodity, market_id, date)` B-tree index
serves that in milliseconds. Leaving Timescale out also keeps **Amazon RDS** open for
production, because RDS does not offer the Timescale extension.

## Alternatives considered

- *Postgres + PostGIS + Timescale (`timescale/timescaledb-ha`).* This is a much larger image, and
  it forces self-hosted Postgres in production for a feature we don't need at this scale.
- *DuckDB only.* That is excellent for the analytical lake (and we use it there), but not as a
  concurrent serving store behind an API.

## Consequences

- If tables ever grow by orders of magnitude (for example all commodities and all mandis), we
  revisit this with native partitioning first, then Timescale.
- RDS versus Postgres on EC2 is decided in M8 on cost (`docs/cost.md`).
