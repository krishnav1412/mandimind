"""The data-quality report: coverage, missingness, outliers and freshness per source.

Written to ``data/processed/quality/quality_report.json`` by every build, for the web app's Data
Quality page. Every figure is computed from the lake tables in the same build; nothing is typed in.
The Pydantic model is the contract the API will serve (M6).
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal

import polars as pl
from pydantic import BaseModel, Field

SourceStatus = Literal["ok", "stale", "empty", "not_configured"]


class SourceFreshness(BaseModel):
    source: str
    description: str
    status: SourceStatus
    rows: int
    first_date: date | None
    last_date: date | None
    last_retrieved_at: datetime | None
    days_since_last_date: int | None
    note: str | None = None


class Missingness(BaseModel):
    table: str
    column: str
    rows: int
    missing: int
    share: float


class PriceQuality(BaseModel):
    rows: int
    markets: int
    series: int
    real_rows: int
    imputed_rows: int
    outlier_rows: int
    price_order_violations: int
    conflicting_keys: int
    rows_with_arrivals: int
    quarantined: dict[str, int]
    outliers_by_commodity: dict[str, int]


class CoverageMatrix(BaseModel):
    """Share of calendar days in each month with at least one real price, per selected market."""

    markets: list[str]
    market_labels: list[str]
    months: list[str]
    share: list[list[float]]


class UnmatchedName(BaseModel):
    table: str
    state: str
    district: str
    suggestions: list[str]


class QualityReport(BaseModel):
    generated_at: datetime
    cleaning_version: int
    as_of: date
    sources: list[SourceFreshness]
    prices: PriceQuality
    missingness: list[Missingness]
    coverage: CoverageMatrix
    unmatched_districts: list[UnmatchedName]
    fetch_failures: list[str] = Field(default_factory=list)


def freshness(
    source: str,
    description: str,
    df: pl.DataFrame | None,
    *,
    date_col: str,
    as_of: date,
    stale_after_days: int,
    note: str | None = None,
    configured: bool = True,
) -> SourceFreshness:
    if not configured:
        return SourceFreshness(
            source=source,
            description=description,
            status="not_configured",
            rows=0,
            first_date=None,
            last_date=None,
            last_retrieved_at=None,
            days_since_last_date=None,
            note=note,
        )
    if df is None or df.is_empty():
        return SourceFreshness(
            source=source,
            description=description,
            status="empty",
            rows=0,
            first_date=None,
            last_date=None,
            last_retrieved_at=None,
            days_since_last_date=None,
            note=note,
        )
    first: date = df[date_col].min()  # type: ignore[assignment]
    last: date = df[date_col].max()  # type: ignore[assignment]
    retrieved = df["retrieved_at"].max() if "retrieved_at" in df.columns else None
    age = (as_of - last).days
    return SourceFreshness(
        source=source,
        description=description,
        status="ok" if age <= stale_after_days else "stale",
        rows=df.height,
        first_date=first,
        last_date=last,
        last_retrieved_at=retrieved,  # type: ignore[arg-type]
        days_since_last_date=age,
        note=note,
    )


def missingness(table: str, df: pl.DataFrame, columns: list[str]) -> list[Missingness]:
    out = []
    for c in columns:
        if c not in df.columns:
            continue
        miss = df[c].null_count()
        out.append(
            Missingness(
                table=table,
                column=c,
                rows=df.height,
                missing=miss,
                share=round(miss / df.height, 4) if df.height else 0.0,
            )
        )
    return out


def price_quality(prices: pl.DataFrame, quarantine: pl.DataFrame) -> PriceQuality:
    real = prices.filter(~pl.col("imputed"))
    by_c = prices.filter(pl.col("outlier")).group_by("commodity").len().sort("commodity")
    q = quarantine.group_by("reason").len().sort("reason") if not quarantine.is_empty() else None
    return PriceQuality(
        rows=prices.height,
        markets=prices["market_id"].n_unique(),
        series=prices.select("commodity", "market_id", "variety", "grade").n_unique(),
        real_rows=real.height,
        imputed_rows=prices.height - real.height,
        outlier_rows=int(prices["outlier"].sum()),
        price_order_violations=int(prices["price_order_violation"].sum()),
        conflicting_keys=int(prices["conflict"].sum()),
        rows_with_arrivals=int(prices["arrivals_tonnes"].is_not_null().sum()),
        quarantined={r[0]: int(r[1]) for r in q.iter_rows()} if q is not None else {},
        outliers_by_commodity={r[0]: int(r[1]) for r in by_c.iter_rows()},
    )


def coverage_matrix(
    prices: pl.DataFrame, markets: pl.DataFrame, market_ids: list[str]
) -> CoverageMatrix:
    if prices.is_empty() or not market_ids:
        return CoverageMatrix(markets=[], market_labels=[], months=[], share=[])
    real = prices.filter(~pl.col("imputed") & pl.col("market_id").is_in(market_ids))
    if real.is_empty():
        return CoverageMatrix(
            markets=market_ids, market_labels=market_ids, months=[], share=[[] for _ in market_ids]
        )
    lo: date = real["date"].min()  # type: ignore[assignment]
    hi: date = real["date"].max()  # type: ignore[assignment]
    months = pl.date_range(
        date(lo.year, lo.month, 1), date(hi.year, hi.month, 1), "1mo", eager=True
    )
    days = (
        real.select("market_id", "date")
        .unique()
        .with_columns(pl.col("date").dt.truncate("1mo").alias("month"))
        .group_by("market_id", "month")
        .len()
    )
    grid = (
        pl.DataFrame({"market_id": market_ids})
        .join(pl.DataFrame({"month": months}), how="cross")
        .join(days, on=["market_id", "month"], how="left")
        .with_columns(
            (pl.col("len").fill_null(0) / pl.col("month").dt.month_end().dt.day())
            .round(3)
            .alias("share")
        )
    )
    labels = dict(markets.select("market_id", "name").iter_rows())
    return CoverageMatrix(
        markets=market_ids,
        market_labels=[str(labels.get(m, m)) for m in market_ids],
        months=[m.strftime("%Y-%m") for m in months],
        share=[
            grid.filter(pl.col("market_id") == m).sort("month")["share"].to_list()
            for m in market_ids
        ],
    )


def unmatched(table: str, matches: pl.DataFrame) -> list[UnmatchedName]:
    return [
        UnmatchedName(
            table=table,
            state=r["state"],
            district=r["district"],
            suggestions=r["suggestions"] or [],
        )
        for r in matches.filter(pl.col("district_id").is_null()).iter_rows(named=True)
    ]
