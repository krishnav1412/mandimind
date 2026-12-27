"""Choose the forecast mandis from data coverage, as code, with a written justification.

Coverage of a market-pulse series = share of ISO weeks in the window with at least one real
(not imputed) price. Weeks rather than days, because markets keep different trading calendars.

Trading volume would be the natural second criterion, but the automatic price source has no
arrival quantities. Arrivals enter the score only for series where manual Agmarknet/CEDA files
supply them for most observed days; otherwise the report says volume was unavailable.

Greedy selection, deterministic (ties broken by market_id):
1. Pulses with the fewest eligible markets first: add their best-covered markets until each pulse
   has ``min_markets_per_commodity`` (or all it has).
2. Fill to ``target_markets`` by score = sum of eligible weekly coverage across pulses
   (+ arrivals share when known), so markets trading several pulses rank higher.
3. Never exceed ``max_markets_per_state``.
"""

from __future__ import annotations

import json
import tomllib
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import polars as pl


@dataclass(frozen=True, slots=True)
class SelectionConfig:
    version: int
    window_start: date
    min_weekly_coverage: float
    max_start_delay_days: int
    max_staleness_days: int
    target_markets: int
    min_markets_per_commodity: int
    max_markets_per_state: int

    @classmethod
    def load(cls, config_dir: Path) -> SelectionConfig:
        with (config_dir / "selection.toml").open("rb") as fh:
            c = tomllib.load(fh)
        return cls(**{f: c[f] for f in cls.__slots__})


def series_coverage(
    prices: pl.DataFrame, markets: pl.DataFrame, cfg: SelectionConfig
) -> pl.DataFrame:
    """One row per (market_id, commodity) with coverage statistics over the window."""
    real = prices.filter(~pl.col("imputed") & (pl.col("date") >= cfg.window_start))
    if real.is_empty():
        return pl.DataFrame(
            schema={
                "market_id": pl.String,
                "commodity": pl.String,
                "weeks_observed": pl.UInt32,
                "weekly_coverage": pl.Float64,
                "first_date": pl.Date,
                "last_date": pl.Date,
                "days_observed": pl.UInt32,
                "arrivals_share": pl.Float64,
                "arrivals_tonnes": pl.Float64,
                "eligible": pl.Boolean,
                "state": pl.String,
            }
        )
    end: date = real["date"].max()  # type: ignore[assignment]
    n_weeks = ((end - cfg.window_start).days // 7) + 1
    days = real.group_by("market_id", "commodity", "date").agg(
        pl.when(pl.col("arrivals_tonnes").is_not_null().any())
        .then(pl.col("arrivals_tonnes").sum())
        .alias("arrivals")
    )
    cov = (
        days.with_columns(((pl.col("date") - cfg.window_start).dt.total_days() // 7).alias("week"))
        .group_by("market_id", "commodity")
        .agg(
            pl.col("week").n_unique().alias("weeks_observed"),
            pl.col("date").min().alias("first_date"),
            pl.col("date").max().alias("last_date"),
            pl.len().alias("days_observed"),
            pl.col("arrivals").is_not_null().mean().alias("arrivals_share"),
            pl.col("arrivals").sum().alias("arrivals_tonnes"),
        )
        .with_columns((pl.col("weeks_observed") / n_weeks).alias("weekly_coverage"))
    )
    eligible = (
        (pl.col("weekly_coverage") >= cfg.min_weekly_coverage)
        & (pl.col("first_date") <= cfg.window_start + timedelta(days=cfg.max_start_delay_days))
        & (pl.col("last_date") >= end - timedelta(days=cfg.max_staleness_days))
    )
    return (
        cov.with_columns(eligible.alias("eligible"))
        .join(markets.select("market_id", "state"), on="market_id", how="left")
        .sort("market_id", "commodity")
    )


@dataclass(frozen=True, slots=True)
class Selection:
    markets: list[str]
    reasons: dict[str, str]
    coverage: pl.DataFrame
    volume_available: bool
    commodities: tuple[str, ...] = ()


def select_mandis(
    coverage: pl.DataFrame, commodities: list[str], cfg: SelectionConfig
) -> Selection:
    ok = coverage.filter(pl.col("eligible"))
    # Arrivals count toward the score only where they are actually known for most days.
    volume_known = ok.filter(pl.col("arrivals_share") >= 0.8)
    volume_available = not volume_known.is_empty()
    vol_share: dict[tuple[str, str], float] = {}
    if volume_available:
        totals = volume_known.group_by("commodity").agg(pl.col("arrivals_tonnes").sum().alias("t"))
        shares = volume_known.join(totals, on="commodity").with_columns(
            (pl.col("arrivals_tonnes") / pl.col("t")).alias("s")
        )
        vol_share = {(r["market_id"], r["commodity"]): r["s"] for r in shares.iter_rows(named=True)}

    state_of = dict(ok.select("market_id", "state").unique().iter_rows())
    score: dict[str, float] = {}
    for r in ok.iter_rows(named=True):
        key = (r["market_id"], r["commodity"])
        score[r["market_id"]] = (
            score.get(r["market_id"], 0.0) + r["weekly_coverage"] + vol_share.get(key, 0.0)
        )

    eligible_pairs = set(ok.select("market_id", "commodity").iter_rows())
    chosen: list[str] = []
    reasons: dict[str, str] = {}
    per_state: dict[str, int] = {}

    def add(mid: str, why: str) -> bool:
        st = state_of.get(mid) or "?"
        if mid in chosen or per_state.get(st, 0) >= cfg.max_markets_per_state:
            return False
        if len(chosen) >= cfg.target_markets:
            return False
        chosen.append(mid)
        per_state[st] = per_state.get(st, 0) + 1
        reasons[mid] = why
        return True

    by_scarcity = sorted(commodities, key=lambda c: (ok.filter(pl.col("commodity") == c).height, c))
    for c in by_scarcity:
        cands = ok.filter(pl.col("commodity") == c).sort(
            ["weekly_coverage", "market_id"], descending=[True, False]
        )
        have = sum(1 for m in chosen if (m, c) in eligible_pairs)
        for r in cands.iter_rows(named=True):
            if have >= cfg.min_markets_per_commodity:
                break
            if r["market_id"] in chosen or add(
                r["market_id"], f"needed for {c} (weekly coverage {r['weekly_coverage']:.0%})"
            ):
                have += 1
    for mid in sorted(score, key=lambda m: (-score[m], m)):
        add(mid, f"high combined coverage across pulses (score {score[mid]:.2f})")
    return Selection(chosen, reasons, coverage, volume_available, tuple(commodities))


def write_selection(
    sel: Selection,
    markets: pl.DataFrame,
    cfg: SelectionConfig,
    *,
    out_json: Path,
    out_report: Path,
    prices_sha256: str,
) -> None:
    info = {r["market_id"]: r for r in markets.iter_rows(named=True)}
    cov = sel.coverage
    entries: list[dict[str, Any]] = []
    for mid in sel.markets:
        m = info[mid]
        pulses = [
            {
                "commodity": r["commodity"],
                "weekly_coverage": round(r["weekly_coverage"], 4),
                "first_date": r["first_date"].isoformat(),
                "last_date": r["last_date"].isoformat(),
                "eligible": r["eligible"],
            }
            for r in cov.filter(pl.col("market_id") == mid).iter_rows(named=True)
        ]
        entries.append(
            {
                "market_id": mid,
                "name": m["name"],
                "state": m["state"],
                "district": m["district"],
                "reason": sel.reasons[mid],
                "pulses": pulses,
            }
        )
    end = cov["last_date"].max() if not cov.is_empty() else None
    doc = {
        "selection_version": cfg.version,
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "window": [
            cfg.window_start.isoformat(),
            end.isoformat() if isinstance(end, date) else None,
        ],
        "prices_daily_sha256": prices_sha256,
        "volume_available": sel.volume_available,
        "commodities": list(sel.commodities),
        "params": {
            f: (
                getattr(cfg, f).isoformat()
                if isinstance(getattr(cfg, f), date)
                else getattr(cfg, f)
            )
            for f in cfg.__slots__
        },
        "markets": entries,
        "forecast_series": [
            {"market_id": e["market_id"], "commodity": p["commodity"]}
            for e in entries
            for p in e["pulses"]
            if p["eligible"]
        ],
    }
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(
        json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n"
    )
    out_report.parent.mkdir(parents=True, exist_ok=True)
    out_report.write_text(render_report(doc, cov), encoding="utf-8", newline="\n")


def render_report(doc: dict[str, Any], cov: pl.DataFrame) -> str:
    p = doc["params"]
    lines = [
        "# Mandi selection",
        "",
        "Generated by `make select-mandis` from `data/processed/prices_daily.parquet`",
        f"(sha256 `{doc['prices_daily_sha256'][:16]}…`) on {doc['generated_at']}. Do not edit by hand.",
        "",
        "## Rule",
        "",
        f"A market-pulse series is eligible when, over {doc['window'][0]} to {doc['window'][1]}, it has a real",
        f"price in at least {p['min_weekly_coverage']:.0%} of ISO weeks, started within {p['max_start_delay_days']} days",
        f"of the window start, and reported within the last {p['max_staleness_days']} days. Each pulse first gets up",
        f"to {p['min_markets_per_commodity']} of its best-covered markets; the rest of the {p['target_markets']} places go",
        "to markets with the highest combined coverage, at most",
        f"{p['max_markets_per_state']} per state. Parameters: `config/selection.toml` (version {doc['selection_version']}).",
        "",
        "Trading volume: "
        + (
            "arrival quantities from manual Agmarknet/CEDA files were used where known."
            if doc["volume_available"]
            else "**not used**: no source with arrival quantities covers these series yet "
            "(data.gov.in has prices only), so selection is by coverage alone."
        ),
        "",
        "## Selected markets",
        "",
        "| # | Market | District, State | Eligible pulses (weekly coverage) | Why |",
        "|---|---|---|---|---|",
    ]
    for i, e in enumerate(doc["markets"], 1):
        pulses = (
            ", ".join(
                f"{q['commodity']} {q['weekly_coverage']:.0%}" for q in e["pulses"] if q["eligible"]
            )
            or "none"
        )
        lines.append(
            f"| {i} | {e['name']} | {e['district']}, {e['state']} | {pulses} | {e['reason']} |"
        )
    lines += ["", "## Forecast series per pulse", ""]
    by_c: dict[str, int] = {}
    for s in doc["forecast_series"]:
        by_c[s["commodity"]] = by_c.get(s["commodity"], 0) + 1
    eligible_total = (
        cov.filter(pl.col("eligible")).group_by("commodity").len() if not cov.is_empty() else None
    )
    totals = dict(eligible_total.iter_rows()) if eligible_total is not None else {}
    all_pulses: list[str] = sorted({*doc.get("commodities", []), *by_c, *totals})
    last = (
        dict(cov.group_by("commodity").agg(pl.col("last_date").max()).iter_rows())
        if not cov.is_empty()
        else {}
    )
    lines += ["| Pulse | Series selected | Eligible series in all markets |", "|---|---|---|"]
    for c in all_pulses:
        lines.append(f"| {c} | {by_c.get(c, 0)} | {totals.get(c, 0)} |")
    # A pulse that falls short must be impossible to miss, never a silently absent row.
    short = [c for c in all_pulses if by_c.get(c, 0) < p["min_markets_per_commodity"]]
    if short:
        lines += ["", "## Warnings", ""]
        for c in short:
            seen = last.get(c)
            lines.append(
                f"- **{c}**: {by_c.get(c, 0)} series selected, below the minimum of "
                f"{p['min_markets_per_commodity']}. Latest {c} price in the data: "
                f"{seen.isoformat() if isinstance(seen, date) else 'none'}. Check the raw "
                "cache and the source before accepting this selection."
            )
    lines.append("")
    return "\n".join(lines)
