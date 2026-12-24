"""NDVI anomaly and season-progress features, using earlier years only.

- ``ndvi_anom``: dekad NDVI minus the mean of the same dekad in *earlier* years (per district and
  product), needing ``min_years`` of them. Products are never mixed: Sentinel-2 and MODIS differ in
  resolution and calibration, so each is compared with its own history.
- ``season_progress``: cumulative NDVI since the start of the district's dominant season window,
  divided by the earlier-years mean of the same cumulative sum at the same dekad of the season.
  1.0 = a normal season so far; 0.8 = 20 % less green biomass than usual by this point.
"""

from __future__ import annotations

import tomllib
from datetime import date
from pathlib import Path

import polars as pl

from mandimind.features.weather import prior_years_mean


def load_windows(config_dir: Path) -> dict[str, tuple[tuple[int, int], tuple[int, int]]]:
    with (config_dir / "seasons.toml").open("rb") as fh:
        raw = tomllib.load(fh)["windows"]
    out: dict[str, tuple[tuple[int, int], tuple[int, int]]] = {}
    for name, w in raw.items():
        sm, sd = (int(x) for x in w["start"].split("-"))
        em, ed = (int(x) for x in w["end"].split("-"))
        out[name] = ((sm, sd), (em, ed))
    return out


def ndvi_anomalies(ndvi: pl.DataFrame, *, min_years: int = 3) -> pl.DataFrame:
    df = ndvi.with_columns(pl.col("dekad_start").dt.year().alias("year"))
    return df.with_columns(
        prior_years_mean(
            "ndvi_mean", ["district_id", "product", "dekad_index"], "year", min_years
        ).alias("ndvi_normal")
    ).with_columns((pl.col("ndvi_mean") - pl.col("ndvi_normal")).alias("ndvi_anom"))


def season_year(d: date, start: tuple[int, int]) -> int:
    """Year in which the season containing ``d`` started."""
    return d.year if (d.month, d.day) >= start else d.year - 1


def _in_window(d: date, start: tuple[int, int], end: tuple[int, int]) -> bool:
    md = (d.month, d.day)
    if start <= end:
        return start <= md <= end
    return md >= start or md <= end  # window crosses the new year


def season_progress(
    ndvi: pl.DataFrame,
    seasons: pl.DataFrame,
    windows: dict[str, tuple[tuple[int, int], tuple[int, int]]],
    *,
    min_years: int = 3,
) -> pl.DataFrame:
    """``seasons`` has commodity, district_id, dominant_season. One output row per commodity,
    district, product and dekad inside the season window."""
    rows = []
    for s in seasons.iter_rows(named=True):
        win = windows.get(s["dominant_season"])
        if win is None:
            continue
        start, end = win
        sub = ndvi.filter(pl.col("district_id") == s["district_id"])
        for r in sub.iter_rows(named=True):
            if r["ndvi_mean"] is None or not _in_window(r["dekad_start"], start, end):
                continue
            rows.append(
                {
                    **r,
                    "commodity": s["commodity"],
                    "season": s["dominant_season"],
                    "season_year": season_year(r["dekad_start"], start),
                }
            )
    if not rows:
        return pl.DataFrame(
            schema={
                "commodity": pl.String,
                "district_id": pl.String,
                "product": pl.String,
                "season": pl.String,
                "season_year": pl.Int64,
                "dekad_start": pl.Date,
                "available_on": pl.Date,
                "season_dekad": pl.Int64,
                "cum_ndvi": pl.Float64,
                "cum_ndvi_normal": pl.Float64,
                "season_progress": pl.Float64,
            }
        )
    df = pl.DataFrame(rows)
    grp = ["commodity", "district_id", "product", "season_year"]
    df = df.sort([*grp, "dekad_start"]).with_columns(
        pl.int_range(1, pl.len() + 1).over(grp).cast(pl.Int64).alias("season_dekad"),
        pl.col("ndvi_mean").cum_sum().over(grp).alias("cum_ndvi"),
    )
    df = df.with_columns(
        prior_years_mean(
            "cum_ndvi",
            ["commodity", "district_id", "product", "season_dekad"],
            "season_year",
            min_years,
        ).alias("cum_ndvi_normal")
    ).with_columns((pl.col("cum_ndvi") / pl.col("cum_ndvi_normal")).alias("season_progress"))
    return df.select(
        "commodity",
        "district_id",
        "product",
        "season",
        "season_year",
        "dekad_start",
        "available_on",
        "season_dekad",
        "cum_ndvi",
        "cum_ndvi_normal",
        "season_progress",
    )
