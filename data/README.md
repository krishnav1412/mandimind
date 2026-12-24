# data/

The local data lake. Contents are **not** committed (see `.gitignore`); only this layout is.

- `raw/`: source files exactly as downloaded or dropped in by hand, each with a provenance
  record (`url`, `retrieved_at`, `sha256`). Never edited.
- `interim/`: cleaned, schema-validated Parquet, one table per source.
- `processed/`: joined, feature-ready Parquet that models and the API read.

`make backfill` (Milestone 1) rebuilds `interim/` and `processed/` from `raw/`.
