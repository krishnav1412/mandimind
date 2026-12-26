"""Raw price rows -> ``prices_daily``.

Steps, in order (each is a pure function, tested on its own):

1. ``normalise``: commodity code -> slug; tidy text; Rs/quintal already; non-positive prices -> null;
   rows that cannot be used go to a quarantine frame with a reason (never silently dropped).
2. ``market_id``: one id per physical market across the 2025 Agmarknet rename ("Sironj" and
   "Sironj APMC" are the same market), plus a reviewed alias table for the cases rules can't see.
3. ``deduplicate``: one row per (commodity, market, variety, grade, date); disagreements flagged.
4. ``flag_outliers``: trailing robust z-score per series (see config/cleaning.toml).
5. ``fill_short_gaps``: linear fill of gaps up to N trading days, ``imputed = true``.
"""

from __future__ import annotations

import re
import tomllib
import unicodedata
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import polars as pl

from mandimind.ingest.catalog import Catalog, fold

SERIES = ["commodity", "market_id", "variety", "grade"]
KEY = [*SERIES, "date"]

_APMC = re.compile(r"\bapmc\b")
_BEFORE_BRACKET = re.compile(r"\s+\(")
_NON_ALNUM = re.compile(r"[^a-z0-9]+")


@dataclass(frozen=True, slots=True)
class CleaningConfig:
    version: int
    history_start: date
    revision_days: int
    window_obs: int
    min_obs: int
    z_threshold: float
    scale_floor: float
    max_gap_trading_days: int

    @classmethod
    def load(cls, config_dir: Path) -> CleaningConfig:
        with (config_dir / "cleaning.toml").open("rb") as fh:
            c = tomllib.load(fh)
        return cls(
            version=int(c["version"]),
            history_start=c["history"]["start"],
            revision_days=int(c["history"]["revision_days"]),
            window_obs=int(c["outliers"]["window_obs"]),
            min_obs=int(c["outliers"]["min_obs"]),
            z_threshold=float(c["outliers"]["z_threshold"]),
            scale_floor=float(c["outliers"]["scale_floor"]),
            max_gap_trading_days=int(c["gap_fill"]["max_trading_days"]),
        )


# ------------------------------------------------------------------------------- names


def market_core(name: str) -> str:
    """The part of a market name that survived the 2025 rename: no "APMC", no case or spacing."""
    text = fold(name)
    text = _APMC.sub(" ", text)
    text = _BEFORE_BRACKET.sub("(", text)
    return " ".join(text.split())


def slug(text: str) -> str:
    ascii_text = unicodedata.normalize("NFKD", fold(text)).encode("ascii", "ignore").decode()
    return _NON_ALNUM.sub("-", ascii_text).strip("-")


@dataclass(frozen=True, slots=True)
class Aliases:
    """Reviewed renames: ``config/market_aliases.toml``."""

    districts: dict[tuple[str, str], str]  # (state, district) folded -> canonical district
    markets: dict[tuple[str, str, str], str]  # (state, district, market core) -> canonical core

    @classmethod
    def load(cls, config_dir: Path) -> Aliases:
        path = config_dir / "market_aliases.toml"
        raw: dict[str, Any] = {}
        if path.exists():
            with path.open("rb") as fh:
                raw = tomllib.load(fh)
        districts = {(fold(a["state"]), fold(a["from"])): a["to"] for a in raw.get("district", [])}
        markets = {
            (fold(a["state"]), fold(a["district"]), market_core(a["from"])): market_core(a["to"])
            for a in raw.get("market", [])
        }
        return cls(districts, markets)

    def district(self, state: str, district: str) -> str:
        return self.districts.get((fold(state), fold(district)), district)

    def market(self, state: str, district: str, core: str) -> str:
        return self.markets.get((fold(state), fold(district), core), core)


def market_id(state: str, district: str, market: str, aliases: Aliases) -> str:
    d = aliases.district(state, district)
    core = aliases.market(state, d, market_core(market))
    return f"{slug(state)}.{slug(d)}.{slug(core)}"


# ------------------------------------------------------------------------------- step 1


def _tidy(col: str, default: str) -> pl.Expr:
    return (
        pl.col(col)
        .str.replace_all(r"\s+", " ")
        .str.strip_chars()
        .replace("", None)
        .fill_null(default)
        .alias(col)
    )


def normalise(
    raw: pl.DataFrame, catalog: Catalog, aliases: Aliases
) -> tuple[pl.DataFrame, pl.DataFrame]:
    """Returns (usable rows, quarantined rows with a ``reason``)."""
    codes = {c.agmarknet_code: c.slug for c in catalog.commodities}
    df = raw.with_columns(
        pl.col("commodity_code")
        .replace_strict(codes, default=None, return_dtype=pl.String)
        .alias("commodity"),
        _tidy("state", ""),
        _tidy("district", ""),
        _tidy("market", ""),
        _tidy("variety", "unspecified"),
        _tidy("grade", "unspecified"),
        *[
            pl.when(pl.col(c) > 0).then(pl.col(c)).otherwise(None).alias(c)
            for c in ("min_price", "max_price", "modal_price", "arrivals_tonnes")
        ],
    )
    reason = (
        pl.when(pl.col("commodity").is_null())
        .then(pl.lit("unknown_commodity"))
        .when(pl.col("date").is_null())
        .then(pl.lit("no_date"))
        .when(pl.col("date") > pl.col("retrieved_at").dt.date())
        .then(pl.lit("date_after_retrieval"))
        .when(pl.col("modal_price").is_null())
        .then(pl.lit("no_modal_price"))
        .when((pl.col("state") == "") | (pl.col("market") == ""))
        .then(pl.lit("no_market"))
        .otherwise(None)
        .alias("reason")
    )
    df = df.with_columns(reason)
    quarantine = df.filter(pl.col("reason").is_not_null())
    ok = df.filter(pl.col("reason").is_null()).drop("reason")

    triples = ok.select("state", "district", "market").unique()
    ids = triples.with_columns(
        pl.struct("state", "district", "market")
        .map_elements(
            lambda r: market_id(r["state"], r["district"], r["market"], aliases),
            return_dtype=pl.String,
        )
        .alias("market_id")
    )
    ok = ok.join(ids, on=["state", "district", "market"], how="left")
    return ok, quarantine


# ------------------------------------------------------------------------------- step 3


def deduplicate(df: pl.DataFrame) -> pl.DataFrame:
    """One row per key. The newest retrieval wins for prices; arrivals come from any row that has
    them; ``conflict`` marks keys whose rows disagree on the modal price."""
    ordered = df.sort([*KEY, "retrieved_at"], descending=[False] * len(KEY) + [True])
    return ordered.group_by(KEY, maintain_order=True).agg(
        pl.col("state").first(),
        pl.col("district").first(),
        pl.col("market").first(),
        pl.col("min_price").first(),
        pl.col("max_price").first(),
        pl.col("modal_price").first(),
        pl.col("arrivals_tonnes").drop_nulls().first(),
        (pl.col("modal_price").n_unique() > 1).alias("conflict"),
        pl.len().alias("n_raw_rows"),
        pl.col("source").unique().sort().str.join("+").alias("source"),
        pl.col("retrieved_at").max(),
    )


# ------------------------------------------------------------------------------- step 4


def flag_outliers(df: pl.DataFrame, cfg: CleaningConfig) -> pl.DataFrame:
    """Robust z of log(modal) vs the series' previous ``window_obs`` observations."""
    x = pl.col("modal_price").log()
    prev = x.shift(1)
    w, m = cfg.window_obs, cfg.min_obs
    med = prev.rolling_median(window_size=w, min_samples=m)
    q75 = prev.rolling_quantile(0.75, "linear", window_size=w, min_samples=m)
    q25 = prev.rolling_quantile(0.25, "linear", window_size=w, min_samples=m)
    iqr = q75 - q25
    scale = pl.max_horizontal(iqr / 1.349, pl.lit(cfg.scale_floor))
    z = ((x - med) / scale).over(SERIES, order_by="date")
    return df.with_columns(z.alias("outlier_z")).with_columns(
        (pl.col("outlier_z").abs() > cfg.z_threshold).fill_null(False).alias("outlier"),
        (
            (pl.col("min_price") > pl.col("modal_price"))
            | (pl.col("modal_price") > pl.col("max_price"))
        )
        .fill_null(False)
        .alias("price_order_violation"),
    )


# ------------------------------------------------------------------------------- step 5


def trading_calendar(df: pl.DataFrame) -> pl.DataFrame:
    """(market_id, date, day_idx): the days each market reported any pulse, numbered."""
    return (
        df.select("market_id", "date")
        .unique()
        .sort("market_id", "date")
        .with_columns(pl.int_range(pl.len()).over("market_id").alias("day_idx"))
    )


def fill_short_gaps(df: pl.DataFrame, cfg: CleaningConfig) -> pl.DataFrame:
    cal = trading_calendar(df)
    obs = df.join(cal, on=["market_id", "date"], how="left").sort([*SERIES, "date"])
    obs = obs.with_columns(
        pl.col("day_idx").shift(1).over(SERIES).alias("prev_idx"),
        *[
            pl.col(c).shift(1).over(SERIES).alias(f"prev_{c}")
            for c in ("min_price", "max_price", "modal_price")
        ],
        pl.col("retrieved_at").shift(1).over(SERIES).alias("prev_retrieved_at"),
    )
    gaps = obs.with_columns((pl.col("day_idx") - pl.col("prev_idx") - 1).alias("gap")).filter(
        pl.col("gap").is_between(1, cfg.max_gap_trading_days)
    )
    if gaps.is_empty():
        return df.with_columns(pl.lit(False).alias("imputed"))
    filled = (
        gaps.with_columns(pl.int_ranges(1, pl.col("gap") + 1).alias("k"))
        .explode("k")
        .with_columns((pl.col("prev_idx") + pl.col("k")).alias("day_idx"))
        .drop("date")
        .join(cal, on=["market_id", "day_idx"], how="inner")
    )
    frac = pl.col("k") / (pl.col("gap") + 1)
    filled = filled.select(
        *KEY,
        "state",
        "district",
        "market",
        *[
            (pl.col(f"prev_{c}") + (pl.col(c) - pl.col(f"prev_{c}")) * frac).alias(c)
            for c in ("min_price", "max_price", "modal_price")
        ],
        pl.lit(None, dtype=pl.Float64).alias("arrivals_tonnes"),
        pl.lit(False).alias("conflict"),
        pl.lit(0, dtype=pl.UInt32).alias("n_raw_rows"),
        pl.lit("interpolated").alias("source"),
        pl.max_horizontal("retrieved_at", "prev_retrieved_at").alias("retrieved_at"),
        pl.lit(None, dtype=pl.Float64).alias("outlier_z"),
        pl.lit(False).alias("outlier"),
        pl.lit(False).alias("price_order_violation"),
        pl.lit(True).alias("imputed"),
    )
    base = df.with_columns(pl.lit(False).alias("imputed"))
    return pl.concat([base, filled.select(base.columns)], how="vertical").sort(KEY)


# ------------------------------------------------------------------------------- all


@dataclass(frozen=True, slots=True)
class CleanResult:
    prices: pl.DataFrame
    quarantine: pl.DataFrame
    markets: pl.DataFrame


def clean_prices(
    raw: pl.DataFrame, catalog: Catalog, aliases: Aliases, cfg: CleaningConfig
) -> CleanResult:
    ok, quarantine = normalise(raw, catalog, aliases)
    deduped = deduplicate(ok)
    flagged = flag_outliers(deduped, cfg)
    filled = fill_short_gaps(flagged, cfg)
    prices = filled.select(
        "commodity",
        "variety",
        "grade",
        "market_id",
        "date",
        "min_price",
        "max_price",
        "modal_price",
        "arrivals_tonnes",
        "imputed",
        "outlier",
        "outlier_z",
        "price_order_violation",
        "conflict",
        pl.col("n_raw_rows").cast(pl.Int64),
        "source",
        "retrieved_at",
    ).sort(KEY)
    markets = (
        ok.sort("date")
        .group_by("market_id")
        .agg(
            pl.col("state").last(),
            pl.col("district").last(),
            pl.col("market").last().alias("name"),
            pl.col("market").unique().sort().alias("names_seen"),
            pl.col("commodity").unique().sort().alias("commodities"),
            pl.col("date").min().alias("first_date"),
            pl.col("date").max().alias("last_date"),
        )
        .sort("market_id")
    )
    return CleanResult(prices, quarantine, markets)
