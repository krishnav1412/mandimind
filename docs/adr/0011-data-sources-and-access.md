# 0011. Data sources and how we access them

- Status: accepted
- Date: 2026-12-24

## Context

BUILD_PROMPT §3 names the sources and §0.8 says: follow each site's terms and robots.txt,
rate-limit, cache raw downloads, record provenance, never block the pipeline on one source. Before
writing connectors we checked every source live (2026-12-24). What we found decides the design.

## Findings and decisions

| Data | Source used | Access | Why / limits |
|---|---|---|---|
| Daily mandi prices | data.gov.in resource `35985678-…` (Agmarknet via DMI) | Documented REST API, free key | GODL-India licence. ~4.7 M rows for the six pulses since 2010, current within days. **No arrival quantities.** |
| Arrivals (tonnes) | Agmarknet / CEDA exports | **Manual** drop into `data/raw/agmarknet/manual/` | Agmarknet 2.0 has an internal API behind its web app, but no published terms for automated use, so we do not call it. CEDA needs a login. |
| District crop statistics | data.gov.in resource `35be999b-…` (DES) | Same API | Static table (latest year 2014–15); used only to pick growing districts. |
| District boundaries | geoBoundaries gbOpen IND ADM1/ADM2 (simplified) | Download, robots-checked | ADM2 ODbL 1.0 (share-alike on derived databases: matters for the M9 dataset licence); ADM1 CC BY 2.5 IN. |
| Weather | Open-Meteo historical archive, ERA5 | Documented API, no key | CC BY 4.0. Fair use: 10,000 calls/day, and a call is weighted `max(1, vars/10) × max(1, days/14)`. |
| NDVI | Google Earth Engine: Sentinel-2 SR + Cloud Score+, MODIS MOD13Q1, ESA WorldCover | EE Python API, registered non-commercial project | Needs the user's own Earth Engine registration; skipped with a clear status until then. |
| Policy documents | DGFT notification / public-notice / trade-notice listings and PDFs | HTML + PDF, robots-checked | robots.txt allows `/CP/`. |
| News | GDELT DOC 2.0 article search | Documented API | Metadata only in M1; GDELT asks for ≥5 s between calls and throttles this address harder, so we space calls 10 s, back off 60 s once, and stop for the run after 2 refused months in a row (the next run resumes). |
| CBIC customs, PIB, Dept. of Consumer Affairs | — | **Manual** drop into `data/raw/policy/manual/` | PIB answers automated clients with "Access Denied"; consumeraffairs.nic.in did not answer; CBIC has no documented listing endpoint. |

### robots.txt and documented APIs

`archive-api.open-meteo.com/robots.txt` says `Disallow: /`, and `power.larc.nasa.gov` disallows
`/api/`. robots.txt (RFC 9309) tells *crawlers* which pages to index. The Open-Meteo archive is an
API whose documentation and terms invite programmatic, rate-limited, non-commercial use, and the
build spec names it as the weather source. We therefore:

- honour robots.txt for **every page that is not a documented API** (listings, PDFs, boundary
  files, news articles). An unreachable robots.txt is treated as "disallow"; a missing one (4xx)
  as "allow", per RFC 9309;
- call **documented APIs** (data.gov.in, Open-Meteo, GDELT) under their published terms and rate
  limits instead, and record that choice here so a reviewer can disagree with it.

We did **not** use NASA POWER as a substitute, because its robots.txt singles out the API path.

### Weather history and the quota

Fetching 1981–present for ~55 districts would cost ~64,000 weighted Open-Meteo calls: a week of the
free quota. We start weather in **2001** (nine years before the price data) and measure anomalies
against **earlier years only**, never a fixed normal that overlaps the forecast period. The fetcher
keeps a daily ledger (`data/raw/openmeteo/_budget.json`, 9,000 calls/day), fetches recent years
first, and resumes on the next run. The first full weather fetch takes 3–4 daily runs.

IMD's 0.25° gridded rainfall (the reference product for Indian rainfall studies) was considered and
rejected for now: its yearly files end in 2024, so it cannot feed a daily refresh. It is a good
candidate for a robustness check in the paper.

## Consequences

- Prices and crop statistics need a free data.gov.in key (`MM_DATAGOVIN_API_KEY`); NDVI needs
  `MM_EE_PROJECT` plus `earthengine authenticate`. Without them the build still runs and the quality
  report shows each source as `not_configured`.
- `arrivals_tonnes` is empty until someone drops Agmarknet/CEDA exports. Mandi selection therefore
  uses coverage only, and says so in its report.
- Policy history before what the DGFT listing shows, and all CBIC/PIB/DoCA documents, depend on
  manual collection in M4.
