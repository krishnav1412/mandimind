# data/

The local data lake. Contents are **not** committed (see `.gitignore`); only this layout is.

- `raw/`: source files exactly as downloaded or dropped in by hand, each with a provenance
  record (`url`, `retrieved_at`, `sha256`). Never edited.
- `interim/`: cleaned, schema-validated Parquet, one table per source.
- `processed/`: joined, feature-ready Parquet that models and the API read.

`make fetch-history` fills `raw/` (network); `make backfill` rebuilds `interim/` and `processed/`
from `raw/` without touching the network. Table contracts and layout: `docs/adr/0012-*.md`.

Files you can drop in by hand (with an optional `<file>.source.json` sidecar for provenance):

- `raw/agmarknet/manual/*.csv|xlsx`: Agmarknet or CEDA price/arrival exports.
- `raw/policy/manual/*.pdf|html|txt`: CBIC, PIB or Department of Consumer Affairs documents.
