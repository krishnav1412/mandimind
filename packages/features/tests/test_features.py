from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import polars as pl
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from polars.testing import assert_frame_equal

from mandimind.features.asof import LeakageError, asof_join, assert_no_future
from mandimind.features.weather import weather_features

T0 = datetime(2026, 1, 1, tzinfo=UTC)


def synthetic_weather(
    start: date, end: date, *, rain: float = 2.0, bump: dict[date, float] | None = None
) -> pl.DataFrame:
    days = [start + timedelta(days=i) for i in range((end - start).days + 1)]
    bump = bump or {}
    return pl.DataFrame(
        {
            "location_id": ["synthetic_loc"] * len(days),
            "date": days,
            "available_on": [d + timedelta(days=6) for d in days],
            "precip_mm": [rain + bump.get(d, 0.0) for d in days],
            "tmax_c": [30.0 + (d.timetuple().tm_yday % 10) for d in days],
            "tmin_c": [18.0] * len(days),
            "soil_moisture_m3m3": [0.25] * len(days),
            "source": ["synthetic"] * len(days),
            "retrieved_at": [T0] * len(days),
        }
    )


def test_anomaly_needs_min_prior_years_then_is_zero_for_a_constant_climate() -> None:
    out = weather_features(synthetic_weather(date(2001, 1, 1), date(2008, 12, 31)), min_years=5)
    early = out.filter(pl.col("date") < date(2006, 1, 1))
    late = out.filter(pl.col("date") >= date(2006, 2, 1))
    assert early["precip_mm_anom"].null_count() == early.height
    assert late["precip_mm_anom"].abs().max() == pytest.approx(0.0, abs=1e-9)


def test_wet_year_shows_positive_cumulative_anomaly() -> None:
    wet = {date(2007, 7, 1) + timedelta(days=i): 20.0 for i in range(30)}
    out = weather_features(
        synthetic_weather(date(2001, 6, 1), date(2008, 5, 31), bump=wet), min_years=5
    )
    row = out.filter(pl.col("date") == date(2007, 8, 15)).row(0, named=True)
    assert row["cum_rain_wy_anom_pct"] > 100  # 600 mm extra on a ~150 mm normal
    june1 = out.filter(pl.col("date") == date(2007, 6, 1)).row(0, named=True)
    assert june1["cum_rain_wy_mm"] == pytest.approx(2.0)  # water year restarts on 1 June


@settings(max_examples=25, deadline=None)
@given(
    cutoff_offset=st.integers(400, 2500),
    shift=st.floats(-50, 50).filter(lambda x: abs(x) > 1),
)
def test_weather_features_never_see_the_future(cutoff_offset: int, shift: float) -> None:
    start, end = date(2001, 1, 1), date(2008, 12, 31)
    cutoff = start + timedelta(days=cutoff_offset)
    future = {
        start + timedelta(days=i): shift for i in range(cutoff_offset + 1, (end - start).days + 1)
    }
    base = weather_features(synthetic_weather(start, end), min_years=3)
    changed = weather_features(synthetic_weather(start, end, bump=future), min_years=3)
    cols = ["precip_mm_anom", "cum_rain_wy_mm", "cum_rain_wy_normal_mm", "cum_rain_wy_anom_pct"]
    a = base.filter(pl.col("date") <= cutoff).select(cols)
    b = changed.filter(pl.col("date") <= cutoff).select(cols)
    # Same values up to float rounding (rolling sums add and subtract); no leak of the shift.
    assert_frame_equal(a, b, abs_tol=1e-6, rel_tol=1e-9)


# ---------------------------------------------------------------- as-of join


def test_asof_join_uses_latest_available_value_only() -> None:
    prices = pl.DataFrame(
        {
            "market": ["m", "m", "m"],
            "date": [date(2024, 1, 5), date(2024, 1, 10), date(2024, 1, 20)],
        }
    )
    feats = pl.DataFrame(
        {
            "market": ["m", "m", "m"],
            "obs_date": [date(2024, 1, 1), date(2024, 1, 5), date(2024, 1, 12)],
            "available_on": [date(2024, 1, 7), date(2024, 1, 11), date(2024, 1, 18)],
            "ndvi": [0.1, 0.2, 0.3],
        }
    )
    out = asof_join(prices, feats, by_left=["market"], by_right=["market"])
    assert out["ndvi"].to_list() == [None, 0.1, 0.3]
    assert_no_future(out)


def test_assert_no_future_catches_a_naive_join() -> None:
    prices = pl.DataFrame({"date": [date(2024, 1, 5)]})
    feats = pl.DataFrame(
        {"date": [date(2024, 1, 5)], "available_on": [date(2024, 1, 11)], "x": [1.0]}
    )
    naive = prices.join(feats, on="date").rename({"available_on": "available_on_feat"})
    with pytest.raises(LeakageError):
        assert_no_future(naive)


@settings(max_examples=50, deadline=None)
@given(
    obs=st.lists(st.tuples(st.integers(0, 300), st.integers(0, 30)), min_size=1, max_size=40),
    queries=st.lists(st.integers(0, 340), min_size=1, max_size=40),
)
def test_asof_join_property(obs: list[tuple[int, int]], queries: list[int]) -> None:
    """For any data: the joined value is the newest one already available, never a later one."""
    base = date(2020, 1, 1)
    feats = pl.DataFrame(
        {
            "available_on": [base + timedelta(days=d + lag) for d, lag in obs],
            "v": [float(i) for i in range(len(obs))],
        }
    ).unique("available_on", keep="last")
    left = pl.DataFrame({"date": [base + timedelta(days=q) for q in queries]})
    out = asof_join(left, feats)
    assert_no_future(out)
    for row in out.iter_rows(named=True):
        visible = feats.filter(pl.col("available_on") <= row["date"])
        if visible.is_empty():
            assert row["v"] is None
        else:
            assert row["available_on_feat"] == visible["available_on"].max()
