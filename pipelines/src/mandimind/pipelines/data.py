"""Data-layer jobs (Milestone 1). Plain functions; the Prefect flows in ``data_flows`` only wrap them.

- ``build``          offline. Cached raw files -> interim/processed Parquet + quality report.
                     This is ``make backfill``: it never touches the network.
- ``fetch_history``  network, resumable. Fills the raw cache from 2010 (prices), 2001 (weather,
                     MODIS) and 2017 (Sentinel-2, GDELT). Safe to re-run; cached final periods are skipped.
- ``refresh``        network. Re-fetches the recent, still-revisable window of every source, then builds.
- ``select_mandis``  writes config/mandis.json + docs/data/mandi-selection.md from processed prices.

A source that fails is logged in ``quality/fetch_log.jsonl`` and shown in the quality report; it
never stops the other sources (BUILD_PROMPT §0.8).
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import polars as pl
from shapely import wkt
from shapely.geometry import mapping

from mandimind.common.config import Settings
from mandimind.common.logging import get_logger, redact
from mandimind.features.ndvi import load_windows, ndvi_anomalies, season_progress
from mandimind.features.previews import write_previews
from mandimind.features.weather import weather_features
from mandimind.ingest import crops, geo, ndvi, policy, quality, schemas, weather
from mandimind.ingest.catalog import Catalog
from mandimind.ingest.http import FetchError, HostPolicy, PoliteClient
from mandimind.ingest.prices import datagovin, manual
from mandimind.ingest.prices.clean import Aliases, CleaningConfig, clean_prices
from mandimind.ingest.prices.selection import (
    SelectionConfig,
    series_coverage,
    write_selection,
)
from mandimind.ingest.prices.selection import select_mandis as choose
from mandimind.ingest.raw import RawStore

log = get_logger(__name__)

WEATHER_START_YEAR = 2001
WEATHER_DAILY_BUDGET = 9000.0  # of Open-Meteo's 10,000 fair-use calls/day, leaving headroom


@dataclass(frozen=True, slots=True)
class Lake:
    root: Path

    @property
    def raw(self) -> Path:
        return self.root / "raw"

    @property
    def interim(self) -> Path:
        return self.root / "interim"

    @property
    def processed(self) -> Path:
        return self.root / "processed"

    @property
    def quality_dir(self) -> Path:
        return self.processed / "quality"

    @property
    def store(self) -> RawStore:
        return RawStore(self.raw)

    def out(self, name: str) -> Path:
        return self.processed / f"{name}.parquet"

    def read(self, name: str) -> pl.DataFrame | None:
        path = self.out(name)
        return pl.read_parquet(path) if path.exists() else None


def write_parquet(df: pl.DataFrame, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".part")
    df.write_parquet(tmp, compression="zstd", statistics=True)
    tmp.replace(path)


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def make_client(settings: Settings) -> PoliteClient:
    api = {"respect_robots": False}  # documented APIs used under their own terms (ADR 0011)
    return PoliteClient(
        settings.http_user_agent,
        policies={
            datagovin.HOST: HostPolicy(min_interval_s=1.0, **api),
            weather.HOST: HostPolicy(min_interval_s=1.0, **api),
            policy.GDELT_HOST: HostPolicy(min_interval_s=10.0, respect_robots=True),
            "www.geoboundaries.org": HostPolicy(min_interval_s=1.0, respect_robots=True),
            "www.dgft.gov.in": HostPolicy(min_interval_s=3.0, respect_robots=True),
            "content.dgft.gov.in": HostPolicy(min_interval_s=3.0, respect_robots=True),
        },
        default_policy=HostPolicy(min_interval_s=2.0, respect_robots=True),
    )


@dataclass
class RunLog:
    kind: str
    started_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    results: dict[str, Any] = field(default_factory=dict)
    failures: list[str] = field(default_factory=list)

    def note(self, step: str, result: Any, failures: list[str] | tuple[str, ...] = ()) -> None:
        self.results[step] = result
        self.failures.extend(redact(f"{step}: {f}") for f in failures)

    def save(self, lake: Lake) -> None:
        lake.quality_dir.mkdir(parents=True, exist_ok=True)
        rec = {
            "kind": self.kind,
            "started_at": self.started_at.isoformat(),
            "finished_at": datetime.now(UTC).isoformat(),
            "results": self.results,
            "failures": self.failures,
        }
        with (lake.quality_dir / "fetch_log.jsonl").open("a", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps(rec, default=str) + "\n")


def last_fetch_failures(lake: Lake) -> list[str]:
    path = lake.quality_dir / "fetch_log.jsonl"
    if not path.exists():
        return []
    lines = [ln for ln in path.read_text("utf-8").splitlines() if ln.strip()]
    return list(json.loads(lines[-1]).get("failures", [])) if lines else []


# ================================================================================ fetch


async def fetch_prices(
    lake: Lake,
    settings: Settings,
    client: PoliteClient,
    run: RunLog,
    *,
    start: date,
    today: date,
    force: bool = False,
) -> None:
    key = settings.datagovin_api_key
    if key is None:
        run.note(
            "prices",
            "skipped",
            ["MM_DATAGOVIN_API_KEY is not set (data.gov.in sample key returns 10 rows per call)"],
        )
        return
    cfg = CleaningConfig.load(settings.config_dir)
    codes = [c.agmarknet_code for c in Catalog.load(settings.config_dir).commodities]
    summary = await datagovin.fetch_range(
        client,
        lake.store,
        api_key=key.get_secret_value(),
        codes=codes,
        start=start,
        end=today,
        today=today,
        revision_days=cfg.revision_days,
        force=force,
    )
    run.note(
        "prices",
        {"fetched": summary.fetched, "skipped_cached": summary.skipped_cached},
        summary.failed,
    )


async def fetch_reference(
    lake: Lake, settings: Settings, client: PoliteClient, run: RunLog
) -> None:
    try:
        await geo.fetch_boundaries(client, lake.store)
        run.note("boundaries", "ok")
    except FetchError as exc:
        run.note("boundaries", "failed", [str(exc)])
    key = settings.datagovin_api_key
    if key is None:
        run.note("crop_stats", "skipped", ["MM_DATAGOVIN_API_KEY is not set"])
        return
    counts: dict[str, int] = {}
    failures: list[str] = []
    for c in Catalog.load(settings.config_dir).commodities:
        try:
            counts[c.slug] = await crops.fetch_crop(
                client, lake.store, api_key=key.get_secret_value(), crop=c.crop_stats_name
            )
        except FetchError as exc:
            failures.append(f"{c.slug}: {exc}")
    run.note("crop_stats", counts, failures)


async def fetch_weather(lake: Lake, client: PoliteClient, run: RunLog, *, today: date) -> None:
    locations = lake.read("weather_locations")
    if locations is None or locations.is_empty():
        run.note(
            "weather",
            "skipped",
            ["no weather locations yet (needs selected mandis or growing districts)"],
        )
        return
    budget = weather.Budget(lake.raw / weather.SOURCE / "_budget.json", WEATHER_DAILY_BUDGET)
    s = await weather.fetch_locations(
        client,
        lake.store,
        locations.select("location_id", "lat", "lon"),
        start_year=WEATHER_START_YEAR,
        today=today,
        budget=budget,
    )
    run.note(
        "weather",
        {
            "fetched": s.fetched,
            "skipped_cached": s.skipped_cached,
            "deferred_budget": s.deferred_budget,
        },
        s.failed,
    )


def ndvi_geojson(lake: Lake) -> dict[str, Any] | None:
    growing = lake.read("growing_districts")
    districts = lake.read("districts")
    if growing is None or districts is None:
        return None
    ids = sorted(set(growing["district_id"].drop_nulls().to_list()))
    feats = [
        {
            "type": "Feature",
            "properties": {"district_id": r["district_id"]},
            "geometry": mapping(wkt.loads(r["geometry_wkt"]).simplify(0.005)),
        }
        for r in districts.filter(pl.col("district_id").is_in(ids))
        .sort("district_id")
        .iter_rows(named=True)
    ]
    return {"type": "FeatureCollection", "features": feats} if feats else None


def fetch_ndvi(lake: Lake, settings: Settings, run: RunLog, *, today: date) -> None:
    fc = ndvi_geojson(lake)
    if fc is None:
        run.note("ndvi", "skipped", ["no growing districts yet (needs crop statistics)"])
        return
    dhash = ndvi.districts_hash(fc)
    done, failures = 0, []
    for product in ndvi.PRODUCTS:
        for year in range(today.year, ndvi.FIRST_YEAR[product] - 1, -1):
            final = year < today.year - (1 if today.month == 1 else 0)
            if final and lake.store.latest(ndvi.SOURCE, ndvi.year_key(product, year, dhash)):
                continue
            try:
                ndvi.fetch_year(
                    lake.store,
                    project=settings.ee_project,
                    product=product,
                    year=year,
                    districts_geojson=fc,
                )
                done += 1
            except ndvi.EarthEngineUnavailableError as exc:
                run.note("ndvi", "skipped", [str(exc)])
                return
            except Exception as exc:  # noqa: BLE001  Earth Engine raises its own exception types
                failures.append(f"{product}/{year}: {exc}")
    run.note("ndvi", {"computed": done}, failures)


async def fetch_policy(
    lake: Lake,
    settings: Settings,
    client: PoliteClient,
    run: RunLog,
    *,
    today: date,
    start: date | None = None,
) -> None:
    cfg = policy.PolicyConfig.load(settings.config_dir)
    new, f1 = await policy.fetch_dgft(client, lake.store, cfg)
    got, f2 = await policy.fetch_gdelt(client, lake.store, cfg, today=today, start=start)
    run.note("policy", {"dgft_new_pdfs": new, "gdelt_months": got}, [*f1, *f2])


async def fetch_history(settings: Settings, *, today: date | None = None) -> RunLog:
    """Fill the raw cache. Resumable: run it again (e.g. next day for weather) to continue."""
    today = today or datetime.now(UTC).date()
    lake, run = Lake(settings.data_dir), RunLog("fetch_history")
    cfg = CleaningConfig.load(settings.config_dir)
    async with make_client(settings) as client:
        await fetch_prices(lake, settings, client, run, start=cfg.history_start, today=today)
        await fetch_reference(lake, settings, client, run)
        await fetch_policy(lake, settings, client, run, today=today)
        build(settings, today=today)  # prices, districts and growing districts are needed next
        if not (settings.config_dir / "mandis.json").exists() and lake.out("prices_daily").exists():
            select_mandis(settings)
            build(settings, today=today)
        await fetch_weather(lake, client, run, today=today)
    fetch_ndvi(lake, settings, run, today=today)
    run.save(lake)
    return run


async def refresh(settings: Settings, *, today: date | None = None) -> RunLog:
    """Re-fetch everything still revisable, then rebuild."""
    today = today or datetime.now(UTC).date()
    lake, run = Lake(settings.data_dir), RunLog("refresh")
    cfg = CleaningConfig.load(settings.config_dir)
    async with make_client(settings) as client:
        await fetch_prices(
            lake,
            settings,
            client,
            run,
            start=today - timedelta(days=cfg.revision_days + 31),
            today=today,
        )
        await fetch_weather(lake, client, run, today=today)
        await fetch_policy(
            lake, settings, client, run, today=today, start=today - timedelta(days=40)
        )
    fetch_ndvi(lake, settings, run, today=today)
    run.save(lake)
    build(settings, today=today)
    return run


# ================================================================================ build


@dataclass
class BuildSummary:
    tables: dict[str, int] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)


def _market_districts(
    markets: pl.DataFrame, districts: pl.DataFrame | None, config_dir: Path
) -> tuple[pl.DataFrame, pl.DataFrame]:
    if districts is None or markets.is_empty():
        empty = pl.DataFrame(
            schema={
                "state": pl.String,
                "district": pl.String,
                "district_id": pl.String,
                "suggestions": pl.List(pl.String),
            }
        )
        return markets.with_columns(pl.lit(None, dtype=pl.String).alias("district_id")), empty
    matches = geo.match_districts(markets.select("state", "district"), districts, config_dir)
    return markets.join(
        matches.select("state", "district", "district_id"), on=["state", "district"], how="left"
    ), matches


def build(settings: Settings, *, today: date | None = None) -> BuildSummary:
    """Rebuild every lake table from the raw cache. Offline and deterministic (except timestamps)."""
    today = today or datetime.now(UTC).date()
    lake, out = Lake(settings.data_dir), BuildSummary()
    store, cdir = lake.store, settings.config_dir
    catalog, ccfg = Catalog.load(cdir), CleaningConfig.load(cdir)

    # -- prices -------------------------------------------------------------------------
    manual.register_drops(store, lake.raw)
    raw_prices = pl.concat(
        [datagovin.load_cached(store), manual.load_cached(store, catalog=catalog, config_dir=cdir)]
    )
    res = clean_prices(raw_prices, catalog, Aliases.load(cdir), ccfg)
    schemas.PricesDaily.validate(res.prices)
    write_parquet(res.prices, lake.out("prices_daily"))
    write_parquet(res.quarantine, lake.interim / "prices_quarantine.parquet")
    out.tables["prices_daily"] = res.prices.height

    # -- districts ----------------------------------------------------------------------
    districts = geo.load_districts(store)
    if districts is not None:
        schemas.Districts.validate(districts)
        write_parquet(districts, lake.out("districts"))
        out.tables["districts"] = districts.height
    markets, market_matches = _market_districts(res.markets, districts, cdir)
    schemas.Markets.validate(markets)
    write_parquet(markets, lake.out("markets"))
    out.tables["markets"] = markets.height

    # -- crop statistics and growing districts -----------------------------------------
    stats = crops.load_crop_stats(store, catalog)
    growing = pl.DataFrame()
    growing_matches = pl.DataFrame(
        schema={
            "state": pl.String,
            "district": pl.String,
            "district_id": pl.String,
            "suggestions": pl.List(pl.String),
        }
    )
    if not stats.is_empty():
        n = stats.height
        stats = stats.unique(
            ["commodity", "state", "district", "crop_year", "season"], keep="first"
        )
        if stats.height != n:
            out.notes.append(f"crop statistics: {n - stats.height} duplicate rows removed")
        write_parquet(stats, lake.interim / "crop_stats.parquet")
        growing = crops.growing_districts(stats, crops.GrowingConfig.load(cdir))
        if districts is not None:
            growing_matches = geo.match_districts(
                growing.select("state", "district"), districts, cdir
            )
            growing = growing.join(
                growing_matches.select("state", "district", "district_id"),
                on=["state", "district"],
                how="left",
            )
        else:
            growing = growing.with_columns(pl.lit(None, dtype=pl.String).alias("district_id"))
        schemas.GrowingDistricts.validate(growing)
        write_parquet(growing, lake.out("growing_districts"))
        out.tables["growing_districts"] = growing.height

    # -- weather locations: selected mandi districts + growing districts --------------------
    selected = _selected_market_ids(cdir)
    loc_ids: dict[str, set[str]] = {}
    for r in markets.filter(
        pl.col("market_id").is_in(selected) & pl.col("district_id").is_not_null()
    ).iter_rows(named=True):
        loc_ids.setdefault(r["district_id"], set()).add("mandi")
    if not growing.is_empty():
        for r in growing.filter(pl.col("district_id").is_not_null()).iter_rows(named=True):
            loc_ids.setdefault(r["district_id"], set()).add("growing")
    if districts is not None and loc_ids:
        locations = (
            districts.filter(pl.col("district_id").is_in(list(loc_ids)))
            .select(pl.col("district_id").alias("location_id"), "district", "state", "lat", "lon")
            .with_columns(
                pl.col("location_id")
                .replace_strict({k: "+".join(sorted(v)) for k, v in loc_ids.items()})
                .alias("role")
            )
        )
        write_parquet(locations.sort("location_id"), lake.out("weather_locations"))
        out.tables["weather_locations"] = locations.height

    # -- weather ------------------------------------------------------------------------
    wx_raw = weather.load_cached(store)
    wx = pl.DataFrame()
    if not wx_raw.is_empty():
        wx = weather_features(wx_raw)
        schemas.WeatherDaily.validate(wx)
        write_parquet(wx, lake.out("weather_daily"))
        out.tables["weather_daily"] = wx.height

    # -- NDVI -----------------------------------------------------------------------------
    nd_raw = ndvi.load_cached(store)
    nd = pl.DataFrame()
    if not nd_raw.is_empty():
        nd = ndvi_anomalies(nd_raw).drop("year")
        schemas.NdviDekad.validate(nd)
        write_parquet(nd, lake.out("ndvi_dekad"))
        out.tables["ndvi_dekad"] = nd.height
        if not growing.is_empty():
            seasons = growing.filter(pl.col("district_id").is_not_null()).select(
                "commodity", "district_id", "dominant_season"
            )
            sp = season_progress(nd, seasons, load_windows(cdir))
            write_parquet(sp, lake.out("ndvi_season"))
            out.tables["ndvi_season"] = sp.height
            if districts is not None:
                labels = {c.slug: c.label for c in catalog.commodities}
                write_previews(nd, growing, districts, labels, lake.processed / "previews")

    # -- policy documents -----------------------------------------------------------------
    policy.register_manual(store, lake.raw, policy.PolicyConfig.load(cdir))
    docs = policy.build_documents(store)
    schemas.PolicyDocuments.validate(docs)
    write_parquet(docs, lake.out("policy_documents"))
    out.tables["policy_documents"] = docs.height

    # -- quality report ---------------------------------------------------------------------
    report = quality_report(
        lake,
        settings,
        today=today,
        prices=res.prices,
        quarantine=res.quarantine,
        markets=markets,
        selected=selected,
        weather_df=wx,
        ndvi_df=nd,
        docs=docs,
        stats=stats,
        unmatched=[
            *quality.unmatched("markets", market_matches),
            *quality.unmatched("growing_districts", growing_matches),
        ],
    )
    lake.quality_dir.mkdir(parents=True, exist_ok=True)
    body = report.model_dump_json(indent=2)
    (lake.quality_dir / "quality_report.json").write_text(
        body + "\n", encoding="utf-8", newline="\n"
    )
    (lake.quality_dir / f"quality_report_{today.isoformat()}.json").write_text(
        body + "\n", encoding="utf-8", newline="\n"
    )
    log.info("build.done", tables=out.tables, notes=out.notes)
    return out


def _selected_market_ids(config_dir: Path) -> list[str]:
    path = config_dir / "mandis.json"
    if not path.exists():
        return []
    return [m["market_id"] for m in json.loads(path.read_text("utf-8"))["markets"]]


def quality_report(
    lake: Lake,
    settings: Settings,
    *,
    today: date,
    prices: pl.DataFrame,
    quarantine: pl.DataFrame,
    markets: pl.DataFrame,
    selected: list[str],
    weather_df: pl.DataFrame,
    ndvi_df: pl.DataFrame,
    docs: pl.DataFrame,
    stats: pl.DataFrame,
    unmatched: list[quality.UnmatchedName],
) -> quality.QualityReport:
    real = prices.filter(~pl.col("imputed")) if not prices.is_empty() else prices
    has_key = settings.datagovin_api_key is not None
    sources = [
        quality.freshness(
            "data.gov.in",
            "Agmarknet daily prices (DMI), via data.gov.in",
            real.filter(pl.col("source").str.contains("data.gov.in"))
            if not real.is_empty()
            else None,
            date_col="date",
            as_of=today,
            stale_after_days=7,
            configured=has_key or not real.is_empty(),
            note=None if has_key else "set MM_DATAGOVIN_API_KEY to fetch",
        ),
        quality.freshness(
            "agmarknet-manual",
            "Agmarknet/CEDA files with arrivals, dropped by hand",
            real.filter(pl.col("source").str.contains("agmarknet-manual"))
            if not real.is_empty()
            else None,
            date_col="date",
            as_of=today,
            stale_after_days=45,
            note="only source of arrival quantities",
        ),
        quality.freshness(
            "open-meteo",
            "ERA5 daily weather per district (Open-Meteo)",
            weather_df if not weather_df.is_empty() else None,
            date_col="date",
            as_of=today,
            stale_after_days=14,
        ),
        quality.freshness(
            "earthengine",
            "Cropland NDVI per district and dekad (Sentinel-2, MODIS)",
            ndvi_df if not ndvi_df.is_empty() else None,
            date_col="dekad_end",
            as_of=today,
            stale_after_days=30,
            configured=settings.ee_project is not None or not ndvi_df.is_empty(),
            note=None
            if settings.ee_project
            else "set MM_EE_PROJECT and run earthengine authenticate",
        ),
        quality.freshness(
            "des-crop-stats",
            "District crop area and production (DES), via data.gov.in",
            stats.with_columns(pl.date(pl.col("crop_year"), 1, 1).alias("d"))
            if not stats.is_empty()
            else None,
            date_col="d",
            as_of=today,
            stale_after_days=100_000,
            note="static reference table; latest year 2014-15",
        ),
        quality.freshness(
            "dgft",
            "DGFT notifications and trade notices (pulses)",
            docs.filter(pl.col("source") == "dgft") if not docs.is_empty() else None,
            date_col="published_at",
            as_of=today,
            stale_after_days=400,
        ),
        quality.freshness(
            "gdelt",
            "News article metadata (GDELT DOC 2.0)",
            docs.filter(pl.col("source") == "gdelt") if not docs.is_empty() else None,
            date_col="published_at",
            as_of=today,
            stale_after_days=14,
        ),
        quality.freshness(
            "policy-manual",
            "CBIC, PIB and DoCA documents dropped by hand",
            docs.filter(pl.col("source") == "manual") if not docs.is_empty() else None,
            date_col="published_at",
            as_of=today,
            stale_after_days=100_000,
        ),
    ]
    miss = []
    if not prices.is_empty():
        miss += quality.missingness(
            "prices_daily", real, ["min_price", "max_price", "arrivals_tonnes"]
        )
    if not weather_df.is_empty():
        miss += quality.missingness(
            "weather_daily", weather_df, ["precip_mm", "tmax_c", "tmin_c", "soil_moisture_m3m3"]
        )
    if not ndvi_df.is_empty():
        miss += quality.missingness("ndvi_dekad", ndvi_df, ["ndvi_mean"])
    ids = selected or (
        prices.filter(~pl.col("imputed"))
        .group_by("market_id")
        .len()
        .sort(["len", "market_id"], descending=[True, False])
        .head(25)["market_id"]
        .to_list()
        if not prices.is_empty()
        else []
    )
    return quality.QualityReport(
        generated_at=datetime.now(UTC),
        cleaning_version=CleaningConfig.load(settings.config_dir).version,
        as_of=today,
        sources=sources,
        prices=quality.price_quality(prices, quarantine)
        if not prices.is_empty()
        else quality.PriceQuality(
            rows=0,
            markets=0,
            series=0,
            real_rows=0,
            imputed_rows=0,
            outlier_rows=0,
            price_order_violations=0,
            conflicting_keys=0,
            rows_with_arrivals=0,
            quarantined={},
            outliers_by_commodity={},
        ),
        missingness=miss,
        coverage=quality.coverage_matrix(prices, markets, ids),
        unmatched_districts=unmatched,
        fetch_failures=last_fetch_failures(lake),
    )


def select_mandis(settings: Settings) -> Path:
    lake = Lake(settings.data_dir)
    prices, markets = lake.read("prices_daily"), lake.read("markets")
    if prices is None or markets is None or prices.is_empty():
        msg = "no processed prices yet: run `make fetch-history` (needs MM_DATAGOVIN_API_KEY) or drop files, then `make backfill`"
        raise FileNotFoundError(msg)
    cfg = SelectionConfig.load(settings.config_dir)
    commodities = list(Catalog.load(settings.config_dir).slugs)
    sel = choose(series_coverage(prices, markets, cfg), commodities, cfg)
    out = settings.config_dir / "mandis.json"
    write_selection(
        sel,
        markets,
        cfg,
        out_json=out,
        out_report=settings.config_dir.resolve().parent / "docs" / "data" / "mandi-selection.md",
        prices_sha256=file_sha256(lake.out("prices_daily")),
    )
    log.info("mandis.selected", n=len(sel.markets), path=str(out))
    return out
