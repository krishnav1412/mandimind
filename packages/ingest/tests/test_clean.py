from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import polars as pl
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from mandimind.ingest.catalog import Catalog
from mandimind.ingest.prices.clean import (
    Aliases,
    CleaningConfig,
    clean_prices,
    deduplicate,
    fill_short_gaps,
    flag_outliers,
    market_core,
    market_id,
    normalise,
)
from mandimind.ingest.prices.datagovin import RAW_PRICE_COLUMNS

CONFIG = Path(__file__).resolve().parents[3] / "config"
T0 = datetime(2026, 12, 24, tzinfo=UTC)
NO_ALIASES = Aliases({}, {})


def cfg(**over: Any) -> CleaningConfig:
    base = CleaningConfig.load(CONFIG)
    return CleaningConfig(**{**{f: getattr(base, f) for f in base.__slots__}, **over})


def synthetic_raw(rows: list[dict[str, Any]]) -> pl.DataFrame:
    defaults: dict[str, Any] = {
        "source": "data.gov.in",
        "commodity_code": 63,
        "commodity_name": "Lentil (Masur)(Whole)",
        "state": "Madhya Pradesh",
        "district": "Vidisha",
        "market": "Sironj",
        "variety": "Masur Dal",
        "grade": "FAQ",
        "date": date(2024, 1, 1),
        "min_price": 5000.0,
        "max_price": 6000.0,
        "modal_price": 5500.0,
        "arrivals_tonnes": None,
        "retrieved_at": T0,
        "raw_sha256": "synthetic",
    }
    return pl.DataFrame([{**defaults, **r} for r in rows], schema=RAW_PRICE_COLUMNS)


# ---------------------------------------------------------------- market identity


@pytest.mark.parametrize(
    ("a", "b"),
    [
        ("Sironj", "Sironj APMC"),
        ("APMC Gondiya ", "Gondiya"),
        ("JASDAN APMC", "Jasdan"),
        ("Washim(Ansing) ", "Washim (Ansing)"),
        ("Shevgaon(Bodhegaon)", "shevgaon (bodhegaon)"),
    ],
)
def test_renamed_markets_share_an_id(a: str, b: str) -> None:
    assert market_core(a) == market_core(b)
    assert market_id("Madhya Pradesh", "Vidisha", a, NO_ALIASES) == market_id(
        "Madhya Pradesh", "Vidisha", b, NO_ALIASES
    )


def test_same_name_in_different_states_stays_distinct() -> None:
    assert market_id("Bihar", "Aurangabad", "Aurangabad", NO_ALIASES) != market_id(
        "Maharashtra", "Aurangabad", "Aurangabad", NO_ALIASES
    )


def test_reviewed_alias_merges_a_district_rename() -> None:
    aliases = Aliases({("uttar pradesh", "allahabad"): "Prayagraj"}, {})
    assert market_id("Uttar Pradesh", "Allahabad", "Ajuha", aliases) == market_id(
        "Uttar Pradesh", "Prayagraj", "Ajuha APMC", aliases
    )


def test_market_id_is_a_stable_slug() -> None:
    assert market_id("Madhya Pradesh", "Vidisha", "Sironj APMC", NO_ALIASES) == (
        "madhya-pradesh.vidisha.sironj"
    )


# ---------------------------------------------------------------- normalise


def test_unusable_rows_are_quarantined_with_a_reason() -> None:
    raw = synthetic_raw(
        [
            {},
            {"commodity_code": 999},
            {"modal_price": 0.0},
            {"date": date(2027, 1, 1)},
            {"market": "  "},
        ]
    )
    ok, quarantine = normalise(raw, Catalog.load(CONFIG), NO_ALIASES)
    assert ok.height == 1
    assert sorted(quarantine["reason"].to_list()) == [
        "date_after_retrieval",
        "no_market",
        "no_modal_price",
        "unknown_commodity",
    ]


def test_zero_min_max_become_missing_not_zero() -> None:
    ok, _ = normalise(
        synthetic_raw([{"min_price": 0.0, "max_price": 0.0}]), Catalog.load(CONFIG), NO_ALIASES
    )
    assert ok["min_price"].to_list() == [None]
    assert ok["max_price"].to_list() == [None]
    assert ok["modal_price"].to_list() == [5500.0]


# ---------------------------------------------------------------- dedup


def test_duplicates_collapse_and_disagreements_are_flagged() -> None:
    later = T0 + timedelta(days=1)
    raw = synthetic_raw(
        [
            {},
            {},  # exact duplicate
            {"date": date(2024, 1, 2)},
            {"date": date(2024, 1, 2), "modal_price": 5600.0, "retrieved_at": later},
            {"date": date(2024, 1, 3), "source": "agmarknet-manual", "arrivals_tonnes": 12.5},
            {"date": date(2024, 1, 3)},
        ]
    )
    ok, _ = normalise(raw, Catalog.load(CONFIG), NO_ALIASES)
    out = deduplicate(ok).sort("date")
    assert out.height == 3
    assert out["conflict"].to_list() == [False, True, False]
    assert out["modal_price"].to_list() == [5500.0, 5600.0, 5500.0]  # newest retrieval wins
    assert out["arrivals_tonnes"].to_list() == [None, None, 12.5]
    assert out["source"].to_list()[2] == "agmarknet-manual+data.gov.in"


# ---------------------------------------------------------------- outliers


def _series(prices: list[float]) -> pl.DataFrame:
    rows = [
        {"date": date(2024, 1, 1) + timedelta(days=i), "modal_price": p}
        for i, p in enumerate(prices)
    ]
    ok, _ = normalise(synthetic_raw(rows), Catalog.load(CONFIG), NO_ALIASES)
    return deduplicate(ok)


def test_spike_is_flagged_and_normal_noise_is_not() -> None:
    prices = [5500.0 + (i % 5) * 20 for i in range(40)]
    prices[30] = 55000.0  # a typo'd extra zero
    out = flag_outliers(_series(prices), cfg()).sort("date")
    flags = out["outlier"].to_list()
    assert flags[30] is True
    assert sum(flags) == 1


def test_first_observations_are_not_scored() -> None:
    out = flag_outliers(_series([5500.0] * 5 + [9000.0]), cfg(min_obs=10)).sort("date")
    assert out["outlier"].to_list() == [False] * 6
    assert out["outlier_z"].null_count() == 6


@settings(max_examples=40, deadline=None)
@given(
    prices=st.lists(st.floats(1000, 20000), min_size=15, max_size=40),
    future=st.floats(1000, 1_000_000),
)
def test_outlier_score_never_sees_the_future(prices: list[float], future: float) -> None:
    """Changing a later price must not change any earlier day's z-score (no leakage)."""
    base = flag_outliers(_series([*prices, 5000.0]), cfg()).sort("date")
    changed = flag_outliers(_series([*prices, future]), cfg()).sort("date")
    n = len(prices)
    assert base["outlier_z"][:n].to_list() == changed["outlier_z"][:n].to_list()


def test_price_order_violation_is_flagged() -> None:
    out = flag_outliers(
        _series([5500.0]).with_columns(
            pl.lit(6000.0).alias("max_price"), pl.lit(5900.0).alias("min_price")
        ),
        cfg(),
    )
    assert out["price_order_violation"].to_list() == [True]


# ---------------------------------------------------------------- gap fill


def _two_series_market(chana_days: list[int], masur_days: list[int]) -> pl.DataFrame:
    rows = [
        {
            "commodity_code": 6,
            "date": date(2024, 1, 1) + timedelta(days=d),
            "modal_price": 6000.0 + 10 * d,
        }
        for d in chana_days
    ] + [
        {
            "commodity_code": 63,
            "date": date(2024, 1, 1) + timedelta(days=d),
            "modal_price": 5000.0 + 10 * d,
        }
        for d in masur_days
    ]
    ok, _ = normalise(synthetic_raw(rows), Catalog.load(CONFIG), NO_ALIASES)
    return flag_outliers(deduplicate(ok), cfg())


def test_short_gap_is_interpolated_on_market_trading_days() -> None:
    # The market traded chana every day 0..6; masur is missing on days 2-3.
    df = _two_series_market(list(range(7)), [0, 1, 4, 5, 6])
    out = fill_short_gaps(df, cfg(max_gap_trading_days=3))
    masur = out.filter(pl.col("commodity") == "masur").sort("date")
    assert masur.height == 7
    filled = masur.filter(pl.col("imputed"))
    assert filled["date"].to_list() == [date(2024, 1, 3), date(2024, 1, 4)]
    assert filled["modal_price"].to_list() == pytest.approx([5020.0, 5030.0])
    assert set(filled["source"].to_list()) == {"interpolated"}


def test_long_gap_and_market_holidays_are_not_filled() -> None:
    # Gap of 4 trading days (> 3) is left alone; days the market did not trade are never invented.
    df = _two_series_market([0, 1, 2, 3, 4, 5, 9], [0, 5, 9])
    out = fill_short_gaps(df, cfg(max_gap_trading_days=3))
    masur = out.filter(pl.col("commodity") == "masur")
    assert masur["imputed"].sum() == 0
    assert out.filter(pl.col("date") == date(2024, 1, 8)).height == 0


def test_clean_prices_end_to_end_shape() -> None:
    raw = synthetic_raw(
        [
            {
                "date": date(2024, 1, 1) + timedelta(days=i),
                "market": "Sironj" if i < 5 else "Sironj APMC",
            }
            for i in range(10)
        ]
    )
    res = clean_prices(raw, Catalog.load(CONFIG), NO_ALIASES, cfg())
    assert res.prices["market_id"].unique().to_list() == ["madhya-pradesh.vidisha.sironj"]
    assert res.markets.row(0, named=True)["names_seen"] == ["Sironj", "Sironj APMC"]
    assert res.markets.row(0, named=True)["name"] == "Sironj APMC"
    assert res.quarantine.height == 0
