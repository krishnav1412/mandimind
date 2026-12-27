from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import polars as pl
import pytest

from mandimind.features.ndvi import load_windows, ndvi_anomalies, season_progress, season_year

CONFIG = Path(__file__).resolve().parents[3] / "config"


def synthetic_ndvi(
    years: range, value: float = 0.5, override: dict[tuple[int, int], float] | None = None
) -> pl.DataFrame:
    override = override or {}
    rows = []
    for y in years:
        for m in range(1, 13):
            for part, day in ((1, 1), (2, 11), (3, 21)):
                start = date(y, m, day)
                rows.append(
                    {
                        "district_id": "synthetic_d",
                        "product": "modis",
                        "dekad_start": start,
                        "dekad_index": (m - 1) * 3 + part,
                        "available_on": start + timedelta(days=22),
                        "ndvi_mean": override.get((y, (m - 1) * 3 + part), value),
                        "retrieved_at": datetime(2026, 1, 1, tzinfo=UTC),
                    }
                )
    return pl.DataFrame(rows)


def test_anomaly_uses_only_earlier_years() -> None:
    df = ndvi_anomalies(synthetic_ndvi(range(2001, 2008), override={(2006, 20): 0.8}), min_years=3)

    def get(y: int, i: int) -> dict[str, object]:
        return df.filter((pl.col("dekad_start").dt.year() == y) & (pl.col("dekad_index") == i)).row(
            0, named=True
        )

    assert get(2003, 20)["ndvi_anom"] is None  # only 2 earlier years
    assert get(2006, 20)["ndvi_anom"] == pytest.approx(0.3)
    # 2007's normal includes 2006's high value; 2005's normal does not see it.
    assert get(2007, 20)["ndvi_normal"] == pytest.approx((0.5 * 5 + 0.8) / 6)
    assert get(2005, 20)["ndvi_normal"] == pytest.approx(0.5)


def test_season_year_across_new_year() -> None:
    assert season_year(date(2024, 1, 15), (10, 1)) == 2023
    assert season_year(date(2024, 11, 1), (10, 1)) == 2024


def test_season_progress_flags_a_weak_season() -> None:
    weak = {(2006, i): 0.25 for i in range(28, 37)}  # Oct-Dec 2006 at half the usual NDVI
    df = synthetic_ndvi(range(2001, 2008), override=weak)
    seasons = pl.DataFrame(
        {"commodity": ["chana"], "district_id": ["synthetic_d"], "dominant_season": ["Rabi"]}
    )
    out = season_progress(df, seasons, load_windows(CONFIG), min_years=3)
    s2006 = out.filter(pl.col("season_year") == 2006).sort("dekad_start")
    assert s2006["season_progress"][8] == pytest.approx(0.5)  # nine dekads in, half the normal
    s2005 = out.filter(pl.col("season_year") == 2005)
    assert s2005["season_progress"].drop_nulls().to_list() == pytest.approx(
        [1.0] * s2005["season_progress"].drop_nulls().len()
    )
    assert set(out["season"].to_list()) == {"Rabi"}
    # Rabi window runs Oct 1 - Apr 15: 28.5 dekads at most, never in summer.
    assert out.filter(pl.col("dekad_start").dt.month().is_between(5, 9)).height == 0
