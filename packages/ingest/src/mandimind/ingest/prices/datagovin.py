"""Daily mandi prices from data.gov.in (Agmarknet, variety-wise), by commodity code.

Resource ``35985678-0d79-46b4-9ed6-6f13308a1d24`` ("Variety-wise Daily Market Prices Data of
Commodity", Directorate of Marketing and Inspection), published under the Government Open Data
License - India. It has prices but no arrival quantities.

Paging: offset paging over a result sorted only by date is not stable (ties), so instead each month
is split into date windows small enough to come back in one page. A window whose row count differs
from the API's ``total`` fails loudly. Every response is stored byte-for-byte in the raw store; a
small batch record lists the responses that make up one month.
"""

from __future__ import annotations

import asyncio
import json
from calendar import monthrange
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any

import polars as pl

from mandimind.common.logging import get_logger
from mandimind.ingest.http import FetchError, PoliteClient
from mandimind.ingest.raw import Provenance, RawStore

log = get_logger(__name__)

SOURCE = "datagovin"
RESOURCE = "35985678-0d79-46b4-9ed6-6f13308a1d24"
API = f"https://api.data.gov.in/resource/{RESOURCE}"
LICENSE = "Government Open Data License - India"
HOST = "api.data.gov.in"


@dataclass(frozen=True, slots=True)
class Month:
    year: int
    month: int

    @property
    def first(self) -> date:
        return date(self.year, self.month, 1)

    @property
    def last(self) -> date:
        return date(self.year, self.month, monthrange(self.year, self.month)[1])

    def __str__(self) -> str:
        return f"{self.year:04d}-{self.month:02d}"


def months(start: date, end: date) -> Iterator[Month]:
    y, m = start.year, start.month
    while (y, m) <= (end.year, end.month):
        yield Month(y, m)
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)


def is_final(month: Month, today: date, revision_days: int) -> bool:
    """A month is final once providers have had ``revision_days`` to revise it."""
    return month.last + timedelta(days=revision_days) < today


def month_key(code: int, month: Month) -> str:
    return f"prices/{code}/{month}"


def _params(api_key: str, code: int, lo: date, hi: date, limit: int) -> dict[str, str]:
    return {
        "api-key": api_key,
        "format": "json",
        "limit": str(limit),
        "offset": "0",
        "filters[Commodity_Code]": str(code),
        "range[Arrival_Date][gte]": lo.isoformat(),
        "range[Arrival_Date][lte]": hi.isoformat(),
    }


def _public(params: dict[str, str]) -> dict[str, str]:
    """Request parameters safe to write into provenance (never the API key)."""
    return {k: v for k, v in params.items() if k != "api-key"}


def _decode(body: bytes) -> dict[str, Any]:
    try:
        doc = json.loads(body)
    except json.JSONDecodeError as exc:
        raise FetchError(f"data.gov.in returned non-JSON: {body[:120]!r}") from exc
    if not isinstance(doc, dict) or doc.get("status") not in (None, "ok"):
        raise FetchError(f"data.gov.in error: {str(doc)[:200]}")
    if "records" not in doc:
        raise FetchError(f"data.gov.in response has no records: {str(doc)[:200]}")
    return doc


async def fetch_month(
    client: PoliteClient,
    store: RawStore,
    *,
    api_key: str,
    code: int,
    month: Month,
    page_size: int = 1000,
    empty_recheck_s: float = 30.0,
) -> Provenance:
    """Fetch one commodity-month and store it. Returns the batch record.

    data.gov.in sometimes answers a degraded request with ``status: ok`` and zero rows (seen for
    tur, Feb-Dec 2026, during a burst of timeouts and HTTP 500s). These six pulses trade every
    week, so an empty window is asked again once after ``empty_recheck_s`` before it is believed.
    """
    pages: list[dict[str, Any]] = []
    windows: list[tuple[date, date]] = [(month.first, month.last)]
    while windows:
        lo, hi = windows.pop(0)
        params = _params(api_key, code, lo, hi, page_size)
        resp = await client.get(API, params=params)
        doc = _decode(resp.content)
        if int(doc.get("total", 0)) == 0:
            log.warning("datagovin.empty_window", code=code, lo=str(lo), hi=str(hi))
            await asyncio.sleep(empty_recheck_s)
            resp = await client.get(API, params=params)
            doc = _decode(resp.content)
        total = int(doc.get("total", 0))
        got = len(doc["records"])
        if total > got:
            if lo == hi:
                raise FetchError(
                    f"code {code} on {lo}: {total} rows exceed one page of {page_size}; "
                    "raise page_size"
                )
            mid = lo + (hi - lo) // 2
            windows[:0] = [(lo, mid), (mid + timedelta(days=1), hi)]
            continue
        if total != got:
            raise FetchError(f"code {code} {lo}..{hi}: total={total} but got {got} rows")
        prov = store.put(
            SOURCE,
            f"{month_key(code, month)}/{lo:%d}-{hi:%d}",
            resp.content,
            url=API,
            license=LICENSE,
            suffix=".json",
            compress=True,
            params=_public(params),
        )
        pages.append(
            {
                "window": [lo.isoformat(), hi.isoformat()],
                "rows": got,
                "sha256": prov.sha256,
                "path": prov.path,
            }
        )
    batch = {
        "resource": RESOURCE,
        "commodity_code": code,
        "month": str(month),
        "rows": sum(p["rows"] for p in pages),
        "pages": pages,
    }
    return store.put(
        SOURCE,
        f"{month_key(code, month)}/_batch",
        json.dumps(batch, sort_keys=True).encode(),
        url=API,
        license=LICENSE,
        suffix=".json",
        params={"filters[Commodity_Code]": str(code), "month": str(month)},
        note="batch index written by MandiMind: the pages above make up this month",
    )


def _cached_rows(store: RawStore, batch_key: str) -> int:
    """Rows in the newest cached batch for ``batch_key``; 0 when absent."""
    prov = store.latest(SOURCE, batch_key)
    if prov is None:
        return 0
    return int(json.loads(store.read(prov)).get("rows", 0))


@dataclass(frozen=True, slots=True)
class FetchSummary:
    fetched: int
    skipped_cached: int
    failed: tuple[str, ...]


async def fetch_range(
    client: PoliteClient,
    store: RawStore,
    *,
    api_key: str,
    codes: list[int],
    start: date,
    end: date,
    today: date,
    revision_days: int = 45,
    force: bool = False,
    empty_recheck_s: float = 30.0,
) -> FetchSummary:
    """Fetch every commodity-month in range. Final months already cached are skipped,
    except months cached with zero rows: those are asked again on every run.

    A failure is logged and recorded; it never stops the other months (BUILD_PROMPT §0.8).
    """
    fetched, skipped, failed = 0, 0, []
    for code in codes:
        for month in months(start, end):
            batch_key = f"{month_key(code, month)}/_batch"
            if (
                not force
                and is_final(month, today, revision_days)
                and _cached_rows(store, batch_key) > 0
            ):
                skipped += 1
                continue
            try:
                prov = await fetch_month(
                    client,
                    store,
                    api_key=api_key,
                    code=code,
                    month=month,
                    empty_recheck_s=empty_recheck_s,
                )
            except FetchError as exc:
                log.error("datagovin.month_failed", code=code, month=str(month), error=str(exc))
                failed.append(f"{code}/{month}: {exc}")
                continue
            fetched += 1
            log.info("datagovin.month", code=code, month=str(month), sha256=prov.sha256[:12])
    return FetchSummary(fetched, skipped, tuple(failed))


# ---------------------------------------------------------------------------------- parsing

RAW_PRICE_COLUMNS: dict[str, pl.DataType] = {
    "source": pl.String(),
    "commodity_code": pl.Int64(),
    "commodity_name": pl.String(),
    "state": pl.String(),
    "district": pl.String(),
    "market": pl.String(),
    "variety": pl.String(),
    "grade": pl.String(),
    "date": pl.Date(),
    "min_price": pl.Float64(),
    "max_price": pl.Float64(),
    "modal_price": pl.Float64(),
    "arrivals_tonnes": pl.Float64(),
    "retrieved_at": pl.Datetime("us", "UTC"),
    "raw_sha256": pl.String(),
}


def empty_raw_prices() -> pl.DataFrame:
    return pl.DataFrame(schema=RAW_PRICE_COLUMNS)


def _price(value: object) -> float | None:
    if value is None or value == "" or value == "NR":
        return None
    try:
        return float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None


def parse_page(body: bytes, *, retrieved_at: datetime, sha256: str) -> pl.DataFrame:
    """One stored response -> rows in the common raw-price shape (no cleaning yet)."""
    records = _decode(body)["records"]
    if not records:
        return empty_raw_prices()
    rows = [
        {
            "source": "data.gov.in",
            "commodity_code": int(r["Commodity_Code"]),
            "commodity_name": r.get("Commodity"),
            "state": r.get("State"),
            "district": r.get("District"),
            "market": r.get("Market"),
            "variety": r.get("Variety"),
            "grade": r.get("Grade"),
            "date": datetime.strptime(r["Arrival_Date"], "%d/%m/%Y").replace(tzinfo=UTC).date(),
            "min_price": _price(r.get("Min_Price")),
            "max_price": _price(r.get("Max_Price")),
            "modal_price": _price(r.get("Modal_Price")),
            "arrivals_tonnes": None,
            "retrieved_at": retrieved_at,
            "raw_sha256": sha256,
        }
        for r in records
    ]
    return pl.DataFrame(rows, schema=RAW_PRICE_COLUMNS)


def load_cached(store: RawStore) -> pl.DataFrame:
    """Parse the newest stored batch of every commodity-month into one frame."""
    frames: list[pl.DataFrame] = []
    page_index = {p.path: p for p in store.records(SOURCE)}
    for key, batch_prov in sorted(store.latest_by_key(SOURCE, "prices/").items()):
        if not key.endswith("/_batch"):
            continue
        batch = json.loads(store.read(batch_prov))
        for page in batch["pages"]:
            prov = page_index.get(page["path"])
            if prov is None:
                msg = f"{key}: page {page['path']} is listed but has no provenance record"
                raise FileNotFoundError(msg)
            frames.append(
                parse_page(store.read(prov), retrieved_at=prov.retrieved_at, sha256=prov.sha256)
            )
    return pl.concat(frames, how="vertical") if frames else empty_raw_prices()
