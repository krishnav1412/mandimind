# Module: `ingest` (`mandimind.ingest`)

**Owner:** Shreyash Gavhane

## What it does (M1)

Gets every outside byte into the lake with provenance, then turns raw prices into `prices_daily`.

| File | Job |
|---|---|
| `raw.py` | Append-only, content-addressed raw store; one manifest line per download (url, retrieved_at, sha256, licence). |
| `http.py` | Polite client: identifies itself, spaces requests per host, retries 429/5xx with back-off, honours robots.txt for non-API pages. |
| `catalog.py` | The six pulses from `config/commodities.toml`; name folding. |
| `prices/datagovin.py` | data.gov.in price API by commodity **code**, month by month, window-split so each response is one complete page. |
| `prices/manual.py` | Agmarknet/CEDA files dropped by hand (the only source of arrivals); units read from headers. |
| `prices/clean.py` | Normalise → market ids → deduplicate → outlier flags → short-gap fill. |
| `prices/selection.py` | Chooses the ~25 forecast mandis from coverage, as code, with a written report. |
| `geo.py` | geoBoundaries districts; state by point-in-polygon; name matching with reviewed aliases. |
| `crops.py` | DES district crop table; growing districts per pulse. |
| `weather.py` | Open-Meteo ERA5 daily per district, with a daily call budget. |
| `ndvi.py` | Earth Engine cropland NDVI per district and dekad (Sentinel-2 + Cloud Score+, MODIS). |
| `policy.py` | DGFT listings/PDFs, GDELT article metadata, manual policy drops; the `policy_documents` index. |
| `quality.py` | The quality report model and its calculations. |
| `schemas.py` | Pandera contracts for every lake table. |

Why each source is accessed the way it is: [ADR 0011](../adr/0011-data-sources-and-access.md).
Raw store and table layout: [ADR 0012](../adr/0012-raw-store-and-lake-layout.md).

## Cleaning, step by step

1. **Normalise.** Commodity code → slug (`49` → `tur`). Text is trimmed and whitespace collapsed. A
   price ≤ 0 becomes missing, because Agmarknet writes `0` for "not reported", never a real price.
   Rows that can't be used are **quarantined with a reason**, never dropped silently. The reasons
   are `unknown_commodity`, `no_date`, `date_after_retrieval`, `no_modal_price` and `no_market`.
2. **Market identity.** In late 2025 Agmarknet 2.0 renamed markets: "Sironj" became "Sironj APMC",
   with trailing spaces and capitals. `market_id = slug(state).slug(district).slug(core)`, where
   `core` removes the word *APMC*, case and spacing. Renames the rule can't see go in
   `config/market_aliases.toml`, with evidence.
3. **Deduplicate** on (commodity, market, variety, grade, date). The newest retrieval wins for
   prices, arrivals come from any row that has them, and `conflict` marks keys whose rows disagree.
4. **Outliers: a trailing robust z-score.** For each series, with $x_t = \log(\text{modal}_t)$ and
   the previous $W=60$ observations (at least 10):

   $$ z_t = \frac{x_t - \operatorname{median}(x_{t-W..t-1})}{\max\big(\operatorname{IQR}(x_{t-W..t-1})/1.349,\ 0.01\big)} $$

   A row is flagged when $|z_t| > 3.5$. IQR/1.349 equals σ for normal data but ignores the tails,
   so earlier spikes don't inflate the scale. The window never includes $t$ or anything after it,
   so the flag is safe to use as a model feature. A property test changes future prices and
   checks that past scores don't move. Outliers are **flagged, not removed**.
5. **Short-gap fill.** A market's *trading days* are the days it reported any of the six pulses. A
   series gap of $g \le 3$ trading days, between observations $a$ and $b$, is filled linearly:
   $p_k = p_a + (p_b - p_a)\,k/(g+1)$. The filled rows have `imputed = true` and
   `source = "interpolated"`, and the schema rejects any row where those two disagree. Days the
   market didn't trade are never invented.

## Mandi selection

Coverage of a market-pulse series is the share of ISO weeks since 2016-01-01 with at least one
real (non-imputed) price. Weeks are used because markets keep different weekly calendars. A series
is *eligible* if all of these hold:

- coverage ≥ 60%;
- it started within a year of the window;
- it reported in the last 60 days.

Pulses with the fewest eligible markets are served first, up to 4 markets each. The rest of the 25
places go by summed coverage across pulses, with at most 7 markets per state. The result is
`config/mandis.json`, which is reviewed and committed, and `docs/data/mandi-selection.md`.
Trading volume would be the natural tie-breaker, but the automatic source has no arrivals, and
the report says so.

## Growing districts

Districts are ranked by mean sown area over the last 5 years of the DES table. They are added
until they cover 50% of national area, with at least 3 and at most 8 per pulse. The dominant
season by area sets the NDVI season window. Dry peas use DES's "Peas & beans (Pulses)", which
also includes other beans; the report notes this.

## NDVI on Earth Engine: how it is computed and tested

Each request covers a batch of districts for one year: 1 district for Sentinel-2, 20 for MODIS.
Each batch's answers are merged into one raw file per product-year. Source scenes are limited to
the batch's area with `filterBounds`. Without it, Earth Engine would composite every scene on the
planet and run out of memory.

Unit tests can't run Earth Engine's server-side image graph. A live test covers it instead:
`MM_TEST_EE=1 uv run pytest packages/ingest/tests/test_ndvi_live.py`. It needs `MM_EE_PROJECT`
and `earthengine authenticate`. The first live run found three bugs the unit tests had missed:

- MODIS date arithmetic mixed Earth Engine and Python numbers.
- Dekads with no image crashed the masking step.
- Sentinel-2 NDVI lost each scene's date, so every dekad came back empty.

**What about the dekad that is still running?** The current year is computed while it is under
way. On 27 Dec, the 21–31 Dec dekad would average only six days of images. `parse_year` drops
every dekad that had not ended when the result was computed. The previous year is recomputed
through January, so the full dekad arrives later. `available_on` already kept the partial value
out of joins until 5 Jan, but a missed refresh could have exposed it then; now it is never stored.

First real run, 27 Dec 2026: 37 growing districts, S2 2017–2026 and MODIS 2001–2026, in about
three hours, with no failures. Mean S2 cropland NDVI is highest in Jan–Feb (0.49, rabi pulses),
lowest in May–Jun (0.21) and peaks again in Sep (0.56, kharif). That is the expected cycle.

## Likely viva questions

**Why query data.gov.in by code and not by name?**
The names changed in 2025. For example, "Lentil (Masur)(Whole)" became "Lentil(Masur)(Whole)",
and tur became "Red gram/Arhar/Tur(whole)". The `Commodity_Code` did not change. Querying by name
would silently miss half the history.

**Why not page through results with offsets?**
The API sorts only by date, and many rows share a date. Offset pages over tied sort keys can skip
or repeat rows between requests. Shrinking the date window until a whole window fits one page
avoids paging entirely, and a count check proves nothing was cut off.

**Why a trailing window for outliers and not a centred one?**
A centred window uses tomorrow's price to judge today's. If a model ever uses the outlier flag,
or drops flagged rows, that would leak future information into training.

**What if the source answers "no data" when it does have data?**
This really happened. During a few degraded minutes on 25 Dec 2026, data.gov.in answered every
tur request for Feb to Dec 2026 with `status: ok` and zero rows. Two safeguards now handle it:

- An empty window is asked again once after 30 s before it is believed.
- A month cached with zero rows is never treated as done, so the next run asks again.

The mandi selection report also lists every pulse and adds a warning when one falls short. Tur
had silently disappeared from the first selection, and that is how it was caught.

**Why quarantine instead of drop?**
Dropped rows are invisible, while quarantined rows are counted by reason in the quality report.
A reviewer can see that, for example, 2% of rows had no modal price, and decide whether it
matters.

**How do you know a raw file wasn't edited?**
Its sha256 was recorded when it was downloaded, and every read re-hashes it.
`RawIntegrityError` stops the build if they differ.

**Why is weather from 2001 and not 1981?**
Open-Meteo's free quota weights long requests, and 45 years for ~55 districts would take about a
week. Anomalies use only earlier years anyway (see `features.md`), so 2001–2009 gives the
baseline before prices begin in 2010.
