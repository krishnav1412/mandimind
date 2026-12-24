"""Daily weather per district from the Open-Meteo historical archive (ERA5 reanalysis).

Open-Meteo is free for non-commercial use under CC BY 4.0, with fair-use limits of 10,000 calls per
day, 5,000 per hour and 600 per minute. A long request counts as several calls:
``max(1, variables / 10) * max(1, days / 14)`` (open-meteo.com/en/pricing). One location-year of
four variables therefore costs about 26 calls. ``Budget`` keeps a ledger so a run stops before the
daily limit and the next run carries on; recent years are fetched first.

ERA5 reaches the archive about five days after the fact, so a day's weather is ``available_on``
date + ``AVAILABLE_LAG_DAYS`` for leakage-safe joins.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import polars as pl

from mandimind.common.logging import get_logger
from mandimind.ingest.http import FetchError, PoliteClient
from mandimind.ingest.raw import RawStore

log = get_logger(__name__)

SOURCE = "openmeteo"
API = "https://archive-api.open-meteo.com/v1/archive"
HOST = "archive-api.open-meteo.com"
LICENSE = (
    "CC BY 4.0 (Open-Meteo); ERA5 contains modified Copernicus Climate Change Service information"
)
MODEL = "era5"
VARIABLES = (
    "precipitation_sum",
    "temperature_2m_max",
    "temperature_2m_min",
    "soil_moisture_0_to_7cm_mean",
)
AVAILABLE_LAG_DAYS = 6


def call_weight(n_days: int, n_vars: int = len(VARIABLES)) -> float:
    return max(1.0, n_vars / 10) * max(1.0, n_days / 14)


@dataclass
class Budget:
    """Weighted Open-Meteo calls used today, persisted next to the raw files."""

    path: Path
    daily_limit: float

    def _load(self, today: date) -> float:
        if not self.path.exists():
            return 0.0
        doc: dict[str, Any] = json.loads(self.path.read_text("utf-8"))
        return float(doc["used"]) if doc.get("date") == today.isoformat() else 0.0

    def remaining(self, today: date) -> float:
        return self.daily_limit - self._load(today)

    def spend(self, today: date, weight: float) -> None:
        used = self._load(today) + weight
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            json.dumps({"date": today.isoformat(), "used": round(used, 2)}), encoding="utf-8"
        )


def year_key(location_id: str, year: int) -> str:
    return f"daily/{location_id}/{year}"


@dataclass(frozen=True, slots=True)
class WeatherSummary:
    fetched: int
    skipped_cached: int
    deferred_budget: int
    failed: tuple[str, ...]


async def fetch_locations(
    client: PoliteClient,
    store: RawStore,
    locations: pl.DataFrame,
    *,
    start_year: int,
    today: date,
    budget: Budget,
) -> WeatherSummary:
    """``locations`` has location_id, lat, lon. Fetches one request per location-year."""
    last_complete = today - timedelta(days=AVAILABLE_LAG_DAYS)
    fetched = skipped = deferred = 0
    failed: list[str] = []
    for year in range(last_complete.year, start_year - 1, -1):  # recent years first
        lo = date(year, 1, 1)
        hi = min(date(year, 12, 31), last_complete)
        final = hi == date(year, 12, 31) and hi + timedelta(days=30) < today
        weight = call_weight((hi - lo).days + 1)
        for loc in locations.iter_rows(named=True):
            key = year_key(loc["location_id"], year)
            cached = store.latest(SOURCE, key)
            if cached is not None and (final or cached.params.get("end_date") == hi.isoformat()):
                skipped += 1
                continue
            if budget.remaining(today) < weight:
                deferred += 1
                continue
            params = {
                "latitude": f"{loc['lat']:.4f}",
                "longitude": f"{loc['lon']:.4f}",
                "start_date": lo.isoformat(),
                "end_date": hi.isoformat(),
                "daily": ",".join(VARIABLES),
                "models": MODEL,
                "timezone": "Asia/Kolkata",
            }
            try:
                resp = await client.get(API, params=params)
                body = resp.json()
                if "daily" not in body:
                    raise FetchError(f"no daily block: {str(body)[:200]}")
            except (FetchError, ValueError) as exc:
                failed.append(f"{loc['location_id']}/{year}: {exc}")
                log.error("weather.failed", location=loc["location_id"], year=year, error=str(exc))
                continue
            finally:
                budget.spend(today, weight)
            store.put(
                SOURCE,
                key,
                resp.content,
                url=API,
                license=LICENSE,
                suffix=".json",
                compress=True,
                params=params,
            )
            fetched += 1
    if deferred:
        log.warning(
            "weather.budget_exhausted", deferred=deferred, note="run again tomorrow to continue"
        )
    return WeatherSummary(fetched, skipped, deferred, tuple(failed))


WEATHER_COLUMNS: dict[str, pl.DataType] = {
    "location_id": pl.String(),
    "date": pl.Date(),
    "available_on": pl.Date(),
    "precip_mm": pl.Float64(),
    "tmax_c": pl.Float64(),
    "tmin_c": pl.Float64(),
    "soil_moisture_m3m3": pl.Float64(),
    "source": pl.String(),
    "retrieved_at": pl.Datetime("us", "UTC"),
}


def parse_year(body: bytes, *, location_id: str, retrieved_at: datetime) -> pl.DataFrame:
    daily = json.loads(body)["daily"]
    days = [date.fromisoformat(t) for t in daily["time"]]

    def vals(name: str) -> list[float | None]:
        return [
            None if v is None or (isinstance(v, float) and math.isnan(v)) else float(v)
            for v in daily[name]
        ]

    return pl.DataFrame(
        {
            "location_id": [location_id] * len(days),
            "date": days,
            "available_on": [d + timedelta(days=AVAILABLE_LAG_DAYS) for d in days],
            "precip_mm": vals("precipitation_sum"),
            "tmax_c": vals("temperature_2m_max"),
            "tmin_c": vals("temperature_2m_min"),
            "soil_moisture_m3m3": vals("soil_moisture_0_to_7cm_mean"),
            "source": [f"open-meteo:{MODEL}"] * len(days),
            "retrieved_at": [retrieved_at] * len(days),
        },
        schema=WEATHER_COLUMNS,
    )


def load_cached(store: RawStore) -> pl.DataFrame:
    frames = [
        parse_year(store.read(p), location_id=p.key.split("/")[1], retrieved_at=p.retrieved_at)
        for p in store.latest_by_key(SOURCE, "daily/").values()
    ]
    if not frames:
        return pl.DataFrame(schema=WEATHER_COLUMNS)
    return (
        pl.concat(frames).unique(["location_id", "date"], keep="last").sort("location_id", "date")
    )


def today_utc() -> date:
    return datetime.now(UTC).date()
