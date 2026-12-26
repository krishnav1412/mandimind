from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import polars as pl

from mandimind.ingest.prices.selection import (
    SelectionConfig,
    select_mandis,
    series_coverage,
    write_selection,
)

START = date(2016, 1, 1)
END = date(2018, 12, 31)


def cfg(**over: object) -> SelectionConfig:
    base: dict[str, object] = {
        "version": 1,
        "window_start": START,
        "min_weekly_coverage": 0.6,
        "max_start_delay_days": 365,
        "max_staleness_days": 60,
        "target_markets": 4,
        "min_markets_per_commodity": 1,
        "max_markets_per_state": 2,
    }
    return SelectionConfig(**{**base, **over})  # type: ignore[arg-type]


def synthetic_prices(spec: dict[tuple[str, str], tuple[int, date, date]]) -> pl.DataFrame:
    """(market_id, commodity) -> (report every N days, first, last)."""
    rows = []
    for (mid, com), (every, first, last) in spec.items():
        d = first
        while d <= last:
            rows.append(
                {
                    "market_id": mid,
                    "commodity": com,
                    "date": d,
                    "imputed": False,
                    "arrivals_tonnes": None,
                }
            )
            d += timedelta(days=every)
    return pl.DataFrame(
        rows,
        schema={
            "market_id": pl.String,
            "commodity": pl.String,
            "date": pl.Date,
            "imputed": pl.Boolean,
            "arrivals_tonnes": pl.Float64,
        },
    )


def synthetic_markets(ids: list[str]) -> pl.DataFrame:
    return pl.DataFrame(
        {
            "market_id": ids,
            "state": [i.split(".")[0] for i in ids],
            "district": [i.split(".")[1] for i in ids],
            "name": [i.split(".")[2] for i in ids],
        }
    )


def test_eligibility_rules() -> None:
    prices = synthetic_prices(
        {
            ("mp.a.daily", "chana"): (1, START, END),  # eligible
            ("mp.a.sparse", "chana"): (14, START, END),  # ~50% of weeks: too sparse
            ("mp.a.late", "chana"): (1, date(2018, 1, 1), END),  # starts 2 years late
            ("mp.a.dead", "chana"): (1, START, date(2017, 6, 30)),  # stopped reporting
            ("mp.a.end", "masur"): (1, START, END),  # defines the data's last date
        }
    )
    cov = series_coverage(
        prices,
        synthetic_markets(
            sorted({"mp.a.daily", "mp.a.sparse", "mp.a.late", "mp.a.dead", "mp.a.end"})
        ),
        cfg(),
    )
    eligible = dict(
        cov.filter(pl.col("commodity") == "chana").select("market_id", "eligible").iter_rows()
    )
    assert eligible == {
        "mp.a.daily": True,
        "mp.a.sparse": False,
        "mp.a.late": False,
        "mp.a.dead": False,
    }


def test_every_pulse_gets_its_minimum_and_states_are_capped() -> None:
    spec = {(f"mp.d.m{i}", "chana"): (1, START, END) for i in range(5)}
    spec[("rj.d.peas1", "dry_peas")] = (2, START, END)  # the only dry-peas market, lower coverage
    prices = synthetic_prices(spec)
    markets = synthetic_markets(sorted({k[0] for k in spec}))
    sel = select_mandis(series_coverage(prices, markets, cfg()), ["chana", "dry_peas"], cfg())
    assert "rj.d.peas1" in sel.markets  # scarce pulse is served first
    assert sum(m.startswith("mp.") for m in sel.markets) == 2  # state cap
    assert sel.volume_available is False


def test_multi_pulse_markets_rank_higher_and_result_is_deterministic() -> None:
    spec = {
        ("mp.a.multi", "chana"): (1, START, END),
        ("mp.a.multi", "masur"): (1, START, END),
        ("rj.b.single", "chana"): (1, START, END),
        ("up.c.single", "chana"): (1, START, END),
    }
    prices = synthetic_prices(spec)
    markets = synthetic_markets(sorted({k[0] for k in spec}))
    c = cfg(target_markets=2, min_markets_per_commodity=0)
    first = select_mandis(series_coverage(prices, markets, c), ["chana", "masur"], c)
    again = select_mandis(series_coverage(prices, markets, c), ["chana", "masur"], c)
    assert first.markets[0] == "mp.a.multi"
    assert first.markets == again.markets == ["mp.a.multi", "rj.b.single"]


def test_written_config_lists_forecast_series_and_report(tmp_path: Path) -> None:
    spec = {("mp.a.x", "chana"): (1, START, END), ("mp.a.x", "masur"): (30, START, END)}
    prices = synthetic_prices(spec)
    markets = synthetic_markets(["mp.a.x"])
    c = cfg()
    sel = select_mandis(series_coverage(prices, markets, c), ["chana", "masur"], c)
    write_selection(
        sel,
        markets,
        c,
        out_json=tmp_path / "m.json",
        out_report=tmp_path / "r.md",
        prices_sha256="ab" * 32,
    )
    doc = json.loads((tmp_path / "m.json").read_text())
    assert doc["forecast_series"] == [
        {"market_id": "mp.a.x", "commodity": "chana"}
    ]  # masur too sparse
    assert doc["window"] == ["2016-01-01", "2018-12-31"]
    assert "not used" in (tmp_path / "r.md").read_text()
    assert datetime.fromisoformat(doc["generated_at"]).tzinfo == UTC


def test_a_pulse_with_no_eligible_series_is_reported_not_hidden(tmp_path: Path) -> None:
    # tur stopped early (as when data.gov.in returned empty months), so no tur series is eligible.
    spec = {
        ("mp.a.x", "chana"): (1, START, END),
        ("mp.a.x", "tur"): (1, START, END - timedelta(days=300)),
    }
    prices = synthetic_prices(spec)
    markets = synthetic_markets(["mp.a.x"])
    c = cfg()
    sel = select_mandis(series_coverage(prices, markets, c), ["chana", "tur"], c)
    write_selection(
        sel,
        markets,
        c,
        out_json=tmp_path / "m.json",
        out_report=tmp_path / "r.md",
        prices_sha256="ab" * 32,
    )
    report = (tmp_path / "r.md").read_text()
    assert "| tur | 0 | 0 |" in report
    assert "## Warnings" in report
    assert "**tur**: 0 series selected" in report
    assert json.loads((tmp_path / "m.json").read_text())["commodities"] == ["chana", "tur"]
