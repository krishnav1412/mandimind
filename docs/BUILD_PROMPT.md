# MandiMind — Master Build Prompt for Claude Code

> How to use: create an empty folder `mandimind/`, `git init`, open Claude Code in it, switch to **plan mode**, and paste everything below the line. Let it plan Milestone 0 first, approve, then go milestone by milestone. Keep this file in the repo as `docs/BUILD_PROMPT.md`.

---

You are the lead engineer and product designer for **MandiMind: AI-Driven Price Intelligence for Indian Pulse Markets**, a final-year capstone at VIT Vellore that must also be good enough to publish (open-source repo, public dataset, research paper, live demo).

Team (each owns modules and must be able to explain them in a viva):
- **Krishnav Agarwal** — forecasting engine, decision engine, evaluation
- **Shreyash Gavhane** — data pipelines, cleaning, Sentinel-2 / NDVI module
- **Hridham Saha** — policy & news LLM agent, API, frontend, deployment

Guide: Banupriya R.

Build the whole thing end to end, to production quality. Read this entire prompt before planning.

## 0. Non-negotiable rules

1. **No fake anything in the product.** No invented prices, no made-up metrics, no placeholder charts, no lorem ipsum, no "coming soon" pages. Every number on screen must trace back to a stored row with a source and a timestamp. Synthetic data is allowed only inside unit tests and must be clearly named `synthetic_*`.
2. **No AI-slop design.** No purple/blue gradients, no glassmorphism, no emoji used as icons, no "AI-powered" sparkle badges, no generic SaaS hero with three feature cards, no default shadcn look left untouched. Follow the design system in section 6 exactly.
3. **No data leakage.** Every feature must be available as of the forecast date (as-of joins). Policy events enter on their announcement date, NDVI on its realistic availability date (acquisition + processing lag), and arrivals on the day they are published.
4. **Honest evaluation.** All models are compared on the same rolling-origin splits; no tuning on test windows; report results even when the fancy model loses.
5. **Work in milestones.** For each milestone: plan, implement, write tests, run them, show me what changed, and commit with a clear message. Don't start the next milestone until the acceptance criteria pass.
6. **Ask before spending money** (cloud resources, paid APIs) or before anything irreversible. Never commit secrets; use `.env` + `.env.example`.
7. **Explainability for humans.** For every module, write `docs/modules/<module>.md`: what it does, why it's designed that way, key equations, and likely viva questions with answers.
8. **Respect data sources.** Follow each site's terms and robots.txt, rate-limit scrapers, cache raw downloads, and record provenance (URL, retrieved_at, checksum) for every raw file.

## 1. What MandiMind does

For six pulses (masur/lentil, tur/arhar, chana/gram, moong, urad, dry peas) across ~25 major mandis in India, MandiMind:
1. Builds a clean, multi-source daily dataset: mandi prices and arrivals, weather, satellite crop health (NDVI) and policy events.
2. Forecasts modal prices 7, 30 and 90 days ahead with prediction intervals (P10 / P50 / P90).
3. Uses satellite vegetation indices for growing districts as an early supply signal before harvest arrivals.
4. Uses an LLM agent to extract structured policy events (import duty changes, MSP announcements, stock limits, import/export restrictions) from government notifications and news.
5. Turns forecasts into buy / hold / sell and storage recommendations, with risk-aware cost-benefit.
6. Serves all of this in a beautiful, fast web app and a public API.

Research gaps this addresses (keep these in the README and paper): price-only models; no satellite link to Indian mandi prices; policy/news ignored; pulses under-studied; point forecasts and narrow scope; no forecast-to-decision layer.

## 2. Architecture and stack

Monorepo:

```
mandimind/
  apps/
    web/            Next.js (App Router) + TypeScript frontend
    api/            FastAPI service
  packages/
    ingest/         data source connectors (agmarknet, weather, satellite, policy)
    features/       feature engineering + as-of joins
    models/         baselines, LightGBM, TFT, Chronos wrapper, ensembling
    agent/          policy & news LLM extraction pipeline
    decision/       storage / trading decision engine + backtester
    eval/           metrics, rolling-origin CV, DM tests, ablations, report generation
    common/         config, logging, schemas, DB access
  pipelines/        orchestration flows (daily refresh, retrain, backfill)
  infra/            Terraform for AWS, Docker files
  data/             gitignored local lake: raw/ interim/ processed/
  notebooks/        exploration only; nothing the product depends on
  paper/            LaTeX paper (IEEE template) with auto-generated tables/figures
  docs/             architecture, ADRs, module explainers, datasheet, model cards
```

Stack (justify any deviation in an ADR under `docs/adr/`):
- **Python 3.12**, `uv` for envs, `ruff` + `mypy` (strict on packages), `pytest` + `hypothesis`.
- **Data**: Polars for transforms, Parquet for the lake, DuckDB for analytics, **PostgreSQL + PostGIS** (plus TimescaleDB if helpful) as the serving DB. Pydantic v2 / Pandera schemas on every table.
- **Orchestration**: Prefect (or Dagster: pick one, write an ADR) for daily refresh, backfill and retrain flows.
- **Experiment tracking**: MLflow (local file store in dev, S3 in prod).
- **Models**: `statsforecast` (seasonal naive, AutoARIMA/SARIMA, ETS), LightGBM with lag/rolling features and quantile objectives, **Temporal Fusion Transformer** (PyTorch Forecasting or NeuralForecast; ADR), Chronos (latest available checkpoint on Hugging Face, zero-shot) as a foundation-model baseline. SHAP for LightGBM; TFT variable-selection weights and attention for interpretability.
- **Satellite**: Google Earth Engine Python API. Sentinel-2 SR Harmonized with Cloud Score+ masking for 2017 onwards; **MODIS MOD13Q1 NDVI** for longer history so backtests can go back further. Mask to cropland with ESA WorldCover. Aggregate to district level using an open India districts boundary file (document the source and license).
- **Weather**: Open-Meteo historical archive API (ERA5-based) and/or IMD gridded rainfall via `imdlib`; aggregate to growing districts and to mandi locations.
- **LLM agent**: Anthropic Claude API with structured outputs (tool-use JSON schema). Model name comes from config, never hardcoded. Cache every LLM call (hash of prompt + document) so reruns are free and reproducible.
- **API**: FastAPI, async SQLAlchemy 2, Pydantic models, OpenAPI docs, rate limiting, ETag caching, versioned routes `/v1/...`.
- **Frontend**: Next.js + TypeScript (strict), Tailwind with custom tokens (no default theme), **MapLibre GL + deck.gl** for maps, **visx / D3** for bespoke charts, `motion` (Framer Motion) for purposeful animation, TanStack Query for data fetching, Zod for runtime validation of API responses. Radix primitives allowed for accessibility, but restyle everything.
- **Infra**: Docker Compose for local dev (db, api, web, mlflow, worker). Production on AWS via **Terraform**: S3 (lake + artifacts), RDS Postgres with PostGIS (or Postgres on EC2 if cheaper; ADR), ECS Fargate or a single EC2 for api/worker, EventBridge schedules for daily flows, CloudFront for the web app, Secrets Manager for keys. Keep monthly cost minimal and document an estimate in `docs/cost.md`. **Ask before `terraform apply`.**
- **CI/CD**: GitHub Actions: lint, type-check, tests, frontend build, Playwright visual tests, Docker build, deploy on tag.

## 3. Data layer (Milestone 1)

### 3.1 Mandi prices and arrivals
- Sources: Agmarknet (Ministry of Agriculture) historical data; the CEDA (Ashoka University) Agmarknet portal for bulk historical downloads; the data.gov.in "daily price of various commodities from various markets" API for fresh daily data.
- Build connectors that (a) accept manually downloaded CSV/Excel files dropped into `data/raw/agmarknet/manual/`, and (b) fetch automatically where the terms allow. Never block the pipeline on one source.
- Clean: normalise commodity and variety names (build a mapping table with tests), units (Rs/quintal), dates and market names; remove duplicates; flag (don't silently drop) outliers using robust z-scores per market-commodity; record missingness. Gap-fill only short gaps (configurable, e.g. ≤3 trading days) and keep an `imputed` flag.
- Pick the ~25 mandis by data coverage and trading volume for the six pulses; write the selection logic as code, and save the result as a versioned config with a justification report.
- Output: `prices_daily(commodity, variety, market_id, date, min_price, max_price, modal_price, arrivals_tonnes, imputed, source, retrieved_at)`.

### 3.2 Weather
- Daily rainfall, Tmax, Tmin, (optionally) soil moisture for each mandi location and each major growing district; compute anomalies vs a long-term baseline and cumulative season rainfall.

### 3.3 Satellite crop health
- For each commodity, define growing districts and seasons (kharif / rabi) from public crop statistics (document the source). Compute 10-day composite NDVI per district over cropland, plus anomaly vs the multi-year mean for that dekad, and a season-progress curve.
- Record `available_on` = acquisition end + processing lag so features are leakage-safe.
- Export small preview tiles/thumbnails for the UI (district NDVI anomaly maps).

### 3.4 Policy and news documents (raw only; extraction is Milestone 4)
- Sources: DGFT notifications and trade notices, CBIC customs tariff notifications, Department of Consumer Affairs orders (stock limits), PIB press releases, CACP/MSP announcements, plus news via GDELT or RSS from reputable outlets. Store raw text/PDF with URL, title, published_at and checksum.

### 3.5 Data quality
- A `quality_report` flow: coverage heatmap (market × date), missingness by source, outlier counts, freshness per source. Saved as JSON for the UI's Data Quality page.

**Acceptance:** one command (`make backfill`) builds the full historical lake from cached raw files; `make refresh` adds today's data; Pandera schemas pass; tests cover name normalisation, as-of joins and outlier flagging.

## 4. Modelling and evaluation (Milestones 2–3)

- **Targets:** modal price per (commodity, market) at horizons h ∈ {7, 30, 90} days. Also train on log-returns and compare.
- **Evaluation harness first** (Milestone 2): rolling-origin backtests with expanding windows over several years; metrics MAE, RMSE, MAPE, sMAPE, **MASE**, pinball loss / CRPS, and P10–P90 **interval coverage**; Diebold-Mariano tests vs the seasonal-naive baseline; results logged to MLflow and written to `reports/` as tables and figures.
- **Models** in order: seasonal naive → SARIMA/ETS (statsforecast) → LightGBM (quantile) → TFT (quantile loss; static covariates such as market/commodity, known-future covariates such as calendar/season, observed covariates such as arrivals, weather, NDVI, policy flags) → Chronos zero-shot → a simple ensemble.
- **Ablation study** (the paper's core result): TFT/LightGBM with (a) price only, (b) + arrivals and weather, (c) + NDVI, (d) + policy events, (e) everything. Report by horizon and commodity.
- **Interpretability artifacts** for the UI: SHAP summaries per commodity, TFT variable-importance per forecast, and a short "why this forecast" explanation generated from these numbers (templated text, not free LLM prose).
- **Model registry:** promote the best model per commodity/horizon by validation CRPS; store forecasts in `forecasts(commodity, market_id, issue_date, horizon, p10, p50, p90, model_version)`.

**Acceptance:** `make evaluate` reproduces every table and figure from scratch; the leaderboard is honest; a model card exists for each promoted model.

## 5. Agent, decision engine, API (Milestones 4–6)

### 5.1 Policy & news agent
- Pipeline: fetch → relevance classifier (cheap model or rules) → **structured extraction** with a strict JSON schema: `{commodity[], action_type (import_duty_change | MSP | stock_limit | import_restriction | export_restriction | procurement | other), direction, magnitude, unit, effective_date, announced_date, geography, source_url, quote}` → validation (the quoted span must appear in the source; dates must parse; commodities must map to the taxonomy) → human-review queue for low confidence.
- Build a gold set of 100+ hand-labelled documents; report precision/recall/F1 per field. The README must state these numbers.
- **Event study:** average price response (with confidence bands) in the days after each event type, per commodity. Show it in the UI.
- Policy events become features (days since event, cumulative duty change, active stock limit flag) and plain-English alerts.

### 5.2 Decision engine
- Inputs: current price, forecast distribution at each horizon, storage cost (Rs/quintal/month), interest rate, expected storage loss %, quantity, and the user's risk preference.
- Hold if expected net gain over the holding period is positive after costs **and** the downside (P10-based, or CVaR) is within the risk limit; otherwise sell. Output the action, expected margin, break-even date and a P&L distribution.
- **Backtester:** simulate the rule historically vs naive strategies (sell at harvest; hold a fixed N months); report returns, hit rate, max drawdown. No look-ahead.

### 5.3 API (`/v1`)
`/commodities`, `/markets`, `/prices`, `/forecasts`, `/explanations`, `/ndvi`, `/events`, `/event-study`, `/decision` (POST), `/backtests`, `/quality`, `/health`. Pagination, filtering, caching, OpenAPI docs, and contract tests against the frontend's Zod schemas.

## 6. Frontend and design system (Milestone 7)

### 6.1 Design direction: "agri-market terminal"
Editorial and data-dense, like a serious financial terminal crossed with a well-designed newspaper data desk. Calm, confident, earthy. The data is the decoration.

- **Palette** (define as CSS variables; light and dark themes, dark is default):
  - Soil (background, dark): `#0F1A15`; Surface: `#16241D`; Line: `#24362C`
  - Paper (background, light): `#F7F6F2`; Ink: `#1C2621`
  - Forest (primary): `#1F6B4F`; Turmeric (accent/highlight): `#C8892B`; Masur (negative/alert): `#B4532F`; Sage (muted data): `#6E8F7A`; Slate (secondary data): `#3B5566`
  - Up/down in charts: forest for up, masur for down, never pure red/green; check colour-blind safety and WCAG AA contrast.
- **Type:** Fraunces (display headings, used sparingly), IBM Plex Sans (UI and body), IBM Plex Mono (numbers, tickers, tables; use tabular figures everywhere numbers align).
- **Grid and spacing:** 4px base scale; 12-column grid; generous whitespace on narrative pages, dense on data pages.
- **Icons:** one consistent line icon set (Lucide or Phosphor), restyled to 1.5px stroke. No emoji.
- **Motion:** purposeful only: chart transitions between horizons, map time-scrubbing, number tickers on update. 150–300 ms ease-out. Honour `prefers-reduced-motion`.
- **States:** design real loading (skeletons shaped like the content), empty and error states for every component.

### 6.2 Pages and signature features
1. **Market Pulse (home):** full-bleed India map (MapLibre + deck.gl). Mandis appear as dots sized by arrivals and coloured by forecast 30-day change. A **time scrubber** replays history and animates price moves across the country. Side rail: commodity switcher, a live ticker strip of modal prices with sparklines, and the latest policy alerts.
2. **Commodity desk** (`/c/[commodity]`): hero **fan chart** with actuals plus a P10–P90 band and P50 line, smooth horizon toggle (7/30/90), policy events as annotated markers on the timeline, arrivals as a subtle bar layer beneath. A "Why this forecast" panel shows top drivers (SHAP/TFT importances) as a horizontal bar chart plus templated plain-English text. Market comparison small multiples.
3. **Crop Health:** district choropleth of NDVI anomaly with a season slider; season-progress curve for the selected district vs the multi-year band; before/after satellite preview tiles.
4. **Policy Radar:** vertical timeline of extracted events with source links, the extracted fields, confidence, and the event-study chart ("what usually happens to prices after a duty cut").
5. **Decision Desk:** storage simulator. Inputs: quantity, purchase price, storage cost, interest, risk slider. Outputs: recommended action with confidence, break-even date, an animated P&L distribution histogram, and a "what would have happened" historical replay of the same rule.
6. **Backtest Lab:** model leaderboard by horizon/commodity, ablation chart (value of NDVI and policy features), strategy equity curves vs naive strategies.
7. **Data Quality:** coverage heatmap, freshness badges per source, provenance table.
8. **Methodology:** architecture diagram, model cards, datasheet, links to the paper, dataset and code. Written for a non-expert.
9. **API docs** page and a public status page.
10. Global: command palette (Ctrl/Cmd-K) to jump to any commodity, market or page; shareable URLs that encode state; export any chart as PNG/SVG and any table as CSV; English and Hindi UI strings (i18n-ready); fully responsive, with a good mobile layout for the commodity desk and decision desk.

### 6.3 Quality bar
- Lighthouse ≥ 90 on performance and accessibility for key pages; keyboard navigable; screen-reader labels on charts (with data-table fallbacks).
- **Visual review loop:** after building each page, run Playwright to screenshot it in light/dark and desktop/mobile, look at the screenshots, list concrete visual defects (alignment, spacing, contrast, overflow, chart readability), fix them, and repeat until clean. Keep the final screenshots in `docs/screenshots/` for the README and report.

## 7. Deployment and operations (Milestone 8)
- Terraform modules for everything in section 2; separate `dev` and `prod` workspaces.
- Daily flow: ingest → quality checks → features → forecast → decisions → agent → cache warm; on failure, alert by email and keep serving the last good forecasts with a visible "as of" date.
- Weekly or monthly retrain flow with automatic comparison against the champion model; promote only if it wins on validation.
- Observability: structured JSON logs, request metrics, flow run history, a data-freshness check.
- Security: least-privilege IAM, secrets in Secrets Manager, CORS locked down, input validation, dependency scanning in CI.

## 8. Publishing (Milestone 9)
- **Open-source repo:** MIT license for code; polished README with hero screenshot, architecture diagram, quickstart, results table and links.
- **Dataset release:** the cleaned multi-source pulse dataset on Hugging Face Datasets with a datasheet (sources, licenses, processing, known limitations); respect source licenses and link to originals where redistribution isn't allowed.
- **Models:** model cards and weights on Hugging Face Hub.
- **Paper:** `paper/` in IEEE conference LaTeX. Sections: Introduction, Related Work (use the team's 23-paper review), Data, Methods, Experiments (ablation is the headline), Decision-layer backtest, Limitations, Conclusion. Every table and figure is generated by `make paper-assets` from `reports/`. Target a suitable conference/journal; aim for an arXiv preprint.
- **Archive:** a GitHub release with a Zenodo DOI.
- **Demo:** a live URL plus a 2-minute screen-recorded walkthrough script.

## 9. Milestone plan and acceptance

| # | Milestone | Owner | Done when |
|---|---|---|---|
| M0 | Repo, tooling, CI, Docker Compose, CLAUDE.md, ADRs, design tokens | All | `make dev` brings up all services; CI green |
| M1 | Data layer + quality report | Shreyash | `make backfill` works from cached raw; schemas + tests pass |
| M2 | Evaluation harness + baselines | Krishnav | Leaderboard for naive/SARIMA/ETS reproducible |
| M3 | LightGBM, TFT, Chronos, ablation | Krishnav | Ablation tables/figures generated; model cards |
| M4 | Policy agent + gold set + event study | Hridham | Extraction F1 reported; events table populated |
| M5 | Decision engine + backtester | Krishnav | Strategy backtests vs naive reported |
| M6 | API | Hridham | All endpoints with contract tests and OpenAPI docs |
| M7 | Frontend (all pages) + visual review loop | Hridham (+ all) | Lighthouse and visual review pass; screenshots saved |
| M8 | AWS deploy, schedules, monitoring | Hridham | Live URL; daily flow runs unattended for 7 days |
| M9 | Dataset, models, paper, release | All | HF dataset + models live; paper PDF builds; DOI minted |

Map these to VIT reviews: Review 2 ≈ M0–M5 done with results; Final review ≈ everything, with the live demo.

## 10. First steps right now
1. Create `CLAUDE.md` summarising sections 0, 2 and 6 as standing rules for all future sessions.
2. Propose the repo scaffold, the ADR list and the exact Milestone 0 task list. Wait for my approval.
3. Then build M0 and stop for review.

When in doubt, choose the option that is more honest, more reproducible and more beautiful, in that order.
