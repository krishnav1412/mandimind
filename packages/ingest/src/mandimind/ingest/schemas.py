"""Pandera contracts for every lake table (ADR 0008). A build step fails if its output violates one."""

from __future__ import annotations

import datetime as dt
from typing import Annotated

import pandera.polars as pa
import polars as pl

COMMODITIES = ["masur", "tur", "chana", "moong", "urad", "dry_peas"]
#: Timezone-aware UTC timestamps only; a naive timestamp fails validation.
UtcTimestamp = Annotated[pl.Datetime, "us", "UTC"]


class PricesDaily(pa.DataFrameModel):
    """``data/processed/prices_daily.parquet``: one row per commodity, market, variety, grade, day.

    Prices are Rs/quintal, arrivals tonnes. ``source`` names where the row came from
    (``data.gov.in``, ``agmarknet-manual``, both joined by ``+``, or ``interpolated``).
    """

    commodity: str = pa.Field(isin=COMMODITIES)
    variety: str
    grade: str
    market_id: str = pa.Field(str_matches=r"^[a-z0-9-]+\.[a-z0-9-]*\.[a-z0-9-]+$")
    date: dt.date = pa.Field(ge=dt.date(2000, 1, 1))
    min_price: float = pa.Field(gt=0, nullable=True)
    max_price: float = pa.Field(gt=0, nullable=True)
    modal_price: float = pa.Field(gt=0)
    arrivals_tonnes: float = pa.Field(ge=0, nullable=True)
    imputed: bool
    outlier: bool
    outlier_z: float = pa.Field(nullable=True)
    price_order_violation: bool
    conflict: bool
    n_raw_rows: int = pa.Field(ge=0)
    source: str = pa.Field(str_length={"min_value": 1})
    retrieved_at: UtcTimestamp

    class Config:
        strict = True
        unique = ["commodity", "market_id", "variety", "grade", "date"]  # noqa: RUF012

    @pa.dataframe_check
    @classmethod
    def imputed_rows_are_labelled(cls, data: pa.PolarsData) -> pl.LazyFrame:
        return data.lazyframe.select(
            (pl.col("imputed") == (pl.col("source") == "interpolated")).alias("ok")
        )


class Markets(pa.DataFrameModel):
    market_id: str = pa.Field(unique=True)
    state: str
    district: str
    name: str
    first_date: dt.date
    last_date: dt.date

    class Config:
        strict = False  # also carries list columns (names_seen, commodities)


class Districts(pa.DataFrameModel):
    """``districts.parquet``: geoBoundaries ADM2 with state, representative point and area."""

    district_id: str = pa.Field(unique=True)
    district: str
    state: str = pa.Field(nullable=True)
    lat: float = pa.Field(ge=5, le=38)
    lon: float = pa.Field(ge=67, le=98)
    area_km2: float = pa.Field(gt=0)
    geometry_wkt: str
    source_url: str
    source_sha256: str
    license: str


class WeatherDaily(pa.DataFrameModel):
    """``weather_daily.parquet``: Open-Meteo ERA5 per district with leakage-safe anomalies."""

    location_id: str
    date: dt.date
    available_on: dt.date
    precip_mm: float = pa.Field(ge=0, nullable=True)
    tmax_c: float = pa.Field(ge=-30, le=55, nullable=True)
    tmin_c: float = pa.Field(ge=-40, le=45, nullable=True)
    soil_moisture_m3m3: float = pa.Field(ge=0, le=1, nullable=True)
    precip_mm_anom: float = pa.Field(nullable=True)
    tmax_c_anom: float = pa.Field(nullable=True)
    tmin_c_anom: float = pa.Field(nullable=True)
    soil_moisture_m3m3_anom: float = pa.Field(nullable=True)
    cum_rain_wy_mm: float = pa.Field(ge=0)
    cum_rain_wy_normal_mm: float = pa.Field(nullable=True)
    cum_rain_wy_anom_pct: float = pa.Field(nullable=True)
    source: str
    retrieved_at: UtcTimestamp

    class Config:
        strict = True
        unique = ["location_id", "date"]  # noqa: RUF012

    @pa.dataframe_check
    @classmethod
    def available_after_observation(cls, data: pa.PolarsData) -> pl.LazyFrame:
        return data.lazyframe.select((pl.col("available_on") > pl.col("date")).alias("ok"))


class NdviDekad(pa.DataFrameModel):
    """``ndvi_dekad.parquet``: cropland NDVI per district, product and dekad."""

    district_id: str
    product: str = pa.Field(isin=["s2", "modis"])
    dekad_start: dt.date
    dekad_end: dt.date
    dekad_index: int = pa.Field(ge=1, le=36)
    available_on: dt.date
    ndvi_mean: float = pa.Field(ge=-1, le=1, nullable=True)
    ndvi_normal: float = pa.Field(nullable=True)
    ndvi_anom: float = pa.Field(nullable=True)
    pixel_count: float = pa.Field(ge=0, nullable=True)
    n_images: int = pa.Field(ge=0, nullable=True)
    retrieved_at: UtcTimestamp

    class Config:
        strict = False
        unique = ["district_id", "product", "dekad_start"]  # noqa: RUF012

    @pa.dataframe_check
    @classmethod
    def available_after_period(cls, data: pa.PolarsData) -> pl.LazyFrame:
        return data.lazyframe.select((pl.col("available_on") > pl.col("dekad_end")).alias("ok"))


class PolicyDocuments(pa.DataFrameModel):
    """``policy_documents.parquet``: index of stored raw policy/news documents."""

    doc_id: str = pa.Field(unique=True)
    source: str = pa.Field(isin=["dgft", "gdelt", "manual"])
    kind: str = pa.Field(nullable=True)
    url: str
    title: str = pa.Field(nullable=True)
    published_at: dt.date = pa.Field(nullable=True)
    domain: str = pa.Field(nullable=True)
    language: str = pa.Field(nullable=True)
    raw_path: str
    raw_sha256: str = pa.Field(str_length={"min_value": 64, "max_value": 64})
    retrieved_at: UtcTimestamp

    class Config:
        strict = True


class GrowingDistricts(pa.DataFrameModel):
    commodity: str = pa.Field(isin=COMMODITIES)
    rank: int = pa.Field(ge=1)
    state: str
    district: str
    district_id: str = pa.Field(nullable=True)
    mean_area_ha: float = pa.Field(ge=0)
    area_share: float = pa.Field(ge=0, le=1)
    dominant_season: str
    years: str

    class Config:
        strict = False
