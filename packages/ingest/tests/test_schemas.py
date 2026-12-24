from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pandera.errors
import polars as pl
import pytest

from mandimind.ingest import schemas

T = datetime(2026, 1, 1, tzinfo=UTC)


def synthetic_price_row(**over: object) -> pl.DataFrame:
    row: dict[str, object] = {
        "commodity": "tur",
        "variety": "Other",
        "grade": "FAQ",
        "market_id": "maharashtra.latur.latur",
        "date": date(2024, 1, 1),
        "min_price": 6000.0,
        "max_price": 7000.0,
        "modal_price": 6500.0,
        "arrivals_tonnes": None,
        "imputed": False,
        "outlier": False,
        "outlier_z": None,
        "price_order_violation": False,
        "conflict": False,
        "n_raw_rows": 1,
        "source": "data.gov.in",
        "retrieved_at": T,
        **over,
    }
    return pl.DataFrame([row]).with_columns(
        pl.col("arrivals_tonnes").cast(pl.Float64),
        pl.col("outlier_z").cast(pl.Float64),
        pl.col("retrieved_at").cast(pl.Datetime("us", "UTC")),
    )


def test_valid_price_row_passes() -> None:
    schemas.PricesDaily.validate(synthetic_price_row())


@pytest.mark.parametrize(
    "over",
    [
        {"commodity": "rice"},
        {"modal_price": 0.0},
        {"market_id": "Not An Id"},
        {"imputed": True},  # imputed but source is not "interpolated"
        {"source": "interpolated"},  # interpolated but not flagged imputed
    ],
)
def test_bad_price_rows_fail(over: dict[str, object]) -> None:
    with pytest.raises(pandera.errors.SchemaError):
        schemas.PricesDaily.validate(synthetic_price_row(**over))


def test_naive_timestamps_are_rejected() -> None:
    df = synthetic_price_row().with_columns(pl.col("retrieved_at").dt.replace_time_zone(None))
    with pytest.raises(pandera.errors.SchemaError):
        schemas.PricesDaily.validate(df)


def test_duplicate_keys_are_rejected() -> None:
    with pytest.raises(pandera.errors.SchemaError):
        schemas.PricesDaily.validate(pl.concat([synthetic_price_row(), synthetic_price_row()]))


def test_weather_must_become_available_after_the_day_it_describes() -> None:
    d = date(2024, 7, 1)
    row = {
        "location_id": "IND-ADM2-1",
        "date": d,
        "available_on": d,  # same day: impossible for ERA5
        "precip_mm": 3.0,
        "tmax_c": 31.0,
        "tmin_c": 24.0,
        "soil_moisture_m3m3": 0.3,
        "precip_mm_anom": None,
        "tmax_c_anom": None,
        "tmin_c_anom": None,
        "soil_moisture_m3m3_anom": None,
        "cum_rain_wy_mm": 30.0,
        "cum_rain_wy_normal_mm": None,
        "cum_rain_wy_anom_pct": None,
        "source": "open-meteo:era5",
        "retrieved_at": T,
    }
    df = (
        pl.DataFrame([row])
        .with_columns(
            pl.col(c).cast(pl.Float64) for c in row if c.endswith(("_anom", "_normal_mm", "_pct"))
        )
        .with_columns(pl.col("retrieved_at").cast(pl.Datetime("us", "UTC")))
    )
    with pytest.raises(pandera.errors.SchemaError):
        schemas.WeatherDaily.validate(df)
    schemas.WeatherDaily.validate(df.with_columns(pl.col("available_on") + timedelta(days=6)))
