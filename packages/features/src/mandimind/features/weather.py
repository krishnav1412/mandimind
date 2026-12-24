"""Weather anomalies that never use the future.

Climatology for year Y at a location is the mean over *earlier* years only (Y-1, Y-2, ...) of the
15-day centred running mean for that calendar day, and needs at least ``min_years`` of them. So the
anomaly reported for 3 July 2015 is measured against 2001-2014, never against 2016+.

Cumulative rainfall runs over the water year starting 1 June, the onset month of the IMD
south-west monsoon season (June-September), which waters the kharif crop and recharges soil for rabi.
"""

from __future__ import annotations

import polars as pl

SMOOTH_DAYS = 15
WATER_YEAR_START_MONTH = 6

DAILY_VARS = ("precip_mm", "tmax_c", "tmin_c", "soil_moisture_m3m3")


def _doy() -> pl.Expr:
    """Calendar day 1..365; 29 February shares 28 February's climatology."""
    d = pl.col("date")
    is_leap_after_feb = d.dt.is_leap_year() & (d.dt.month() > 2)
    doy = d.dt.ordinal_day() - is_leap_after_feb.cast(pl.Int32)
    return pl.when((d.dt.month() == 2) & (d.dt.day() == 29)).then(59).otherwise(doy).alias("doy")


def _water_year() -> pl.Expr:
    d = pl.col("date")
    return (d.dt.year() - (d.dt.month() < WATER_YEAR_START_MONTH).cast(pl.Int32)).alias(
        "water_year"
    )


def prior_years_mean(value: str, group: list[str], year: str, min_years: int) -> pl.Expr:
    """Mean of ``value`` over strictly earlier ``year`` values within ``group``."""
    v = pl.col(value).fill_null(0)
    prev_sum = v.cum_sum().over(group, order_by=year) - v
    prev_n = (
        pl.col(value).is_not_null().cum_sum().over(group, order_by=year)
        - pl.col(value).is_not_null()
    )
    return pl.when(prev_n >= min_years).then(prev_sum / prev_n).otherwise(None)


def weather_features(weather: pl.DataFrame, *, min_years: int = 5) -> pl.DataFrame:
    df = weather.sort("location_id", "date").with_columns(
        _doy(), pl.col("date").dt.year().alias("year"), _water_year()
    )
    smoothed = df.with_columns(
        [
            pl.col(v)
            .rolling_mean(SMOOTH_DAYS, center=True, min_samples=SMOOTH_DAYS // 2)
            .over("location_id")
            .alias(f"{v}_s")
            for v in DAILY_VARS
        ]
    )
    # One row per (location, calendar day, year) before accumulating over years, so 29 February
    # never counts 28 February of the same year as a "prior year".
    per_year = smoothed.group_by("location_id", "doy", "year").agg(
        [pl.col(f"{v}_s").mean() for v in DAILY_VARS]
    )
    clim_table = per_year.with_columns(
        [
            prior_years_mean(f"{v}_s", ["location_id", "doy"], "year", min_years).alias(f"{v}_clim")
            for v in DAILY_VARS
        ]
    ).select("location_id", "doy", "year", *[f"{v}_clim" for v in DAILY_VARS])
    clim = smoothed.join(clim_table, on=["location_id", "doy", "year"], how="left").sort(
        "location_id", "date"
    )
    out = clim.with_columns(
        [(pl.col(v) - pl.col(f"{v}_clim")).alias(f"{v}_anom") for v in DAILY_VARS]
    )

    # Cumulative water-year rainfall and its normal at the same day of the water year.
    out = out.with_columns(
        pl.col("precip_mm")
        .fill_null(0)
        .cum_sum()
        .over(["location_id", "water_year"], order_by="date")
        .alias("cum_rain_wy_mm"),
        pl.int_range(pl.len()).over(["location_id", "water_year"], order_by="date").alias("wy_day"),
    )
    out = out.with_columns(
        prior_years_mean(
            "cum_rain_wy_mm", ["location_id", "wy_day"], "water_year", min_years
        ).alias("cum_rain_wy_normal_mm")
    ).with_columns(
        pl.when(pl.col("cum_rain_wy_normal_mm") > 0)
        .then((pl.col("cum_rain_wy_mm") / pl.col("cum_rain_wy_normal_mm") - 1) * 100)
        .otherwise(None)
        .alias("cum_rain_wy_anom_pct")
    )
    keep = [
        "location_id",
        "date",
        "available_on",
        *DAILY_VARS,
        *[f"{v}_anom" for v in DAILY_VARS],
        "cum_rain_wy_mm",
        "cum_rain_wy_normal_mm",
        "cum_rain_wy_anom_pct",
        "source",
        "retrieved_at",
    ]
    return out.select(keep)
