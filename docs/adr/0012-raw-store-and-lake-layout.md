# 0012. Raw store, provenance and lake layout

- Status: accepted
- Date: 2026-12-24

## Decision

**Raw (`data/raw/<source>/`) is append-only and content-addressed.** Every download is written once
to `<source>/<key>/<sha256[:16]><suffix>[.gz]` and described by one JSON line in
`<source>/_manifest.jsonl`: `url`, `retrieved_at` (UTC), `sha256` of the bytes exactly as the
provider sent them, licence, request parameters (never API keys) and a note. Fetching the same
key again adds a *version*; nothing is overwritten. The build reads the newest version of each key
and verifies its checksum on every read.

**Paging is part of provenance.** data.gov.in months are split into date windows small enough to
return in one page (offset paging over date-sorted results is unstable on ties), and a small
`_batch` record lists the pages that make up each month. A window whose row count differs from the
API's `total` fails loudly instead of truncating.

**Lake tables** are Parquet (zstd), each with a Pandera contract (ADR 0008):

| Table | Grain | Notes |
|---|---|---|
| `processed/prices_daily` | commodity × market × variety × grade × day | Rs/quintal; flags: `imputed`, `outlier`, `price_order_violation`, `conflict`; `source`, `retrieved_at` |
| `processed/markets` | market | names seen across the 2025 rename; matched `district_id` |
| `processed/districts` | geoBoundaries ADM2 | state, representative point, area, simplified WKT |
| `processed/growing_districts` | pulse × district | DES area share, dominant season |
| `processed/weather_locations` | district | why it is fetched: `mandi`, `growing` |
| `processed/weather_daily` | district × day | `available_on` = day + 6; anomalies vs earlier years |
| `processed/ndvi_dekad`, `ndvi_season` | district × product × dekad | `available_on` = dekad end + 5 (S2) / 12 (MODIS) |
| `processed/policy_documents` | document | index of raw policy/news files |
| `processed/quality/quality_report.json` | build | coverage, missingness, outliers, freshness |
| `interim/prices_quarantine`, `interim/crop_stats` | | rows set aside with a reason; parsed DES table |

**Reviewed configuration lives in `config/`** (commodity names and codes, header aliases, market and
district aliases, cleaning thresholds, selection rule, seasons, policy sources, and the generated
`mandis.json`). It is code-reviewed like code; a change to a threshold is a visible diff.

## Consequences

- `make backfill` is offline and deterministic: the same raw cache gives the same tables (apart
  from build timestamps), which is what makes results reproducible for the paper.
- Raw grows with every refresh of revisable periods. That is the price of never losing what a past
  model run saw; old versions can be pruned later with a tool that keeps any version referenced by
  a recorded run.
