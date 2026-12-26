from __future__ import annotations

import json
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest

from mandimind.ingest.catalog import Catalog
from mandimind.ingest.http import FetchError, HostPolicy, PoliteClient, RobotsDisallowedError
from mandimind.ingest.prices import datagovin, manual
from mandimind.ingest.raw import RawStore

CONFIG = Path(__file__).resolve().parents[3] / "config"
FAST = HostPolicy(min_interval_s=0.0, respect_robots=False)


def synthetic_record(day: date, market: str = "Sironj APMC") -> dict[str, Any]:
    return {
        "Arrival_Date": day.strftime("%d/%m/%Y"),
        "Commodity": "Lentil(Masur)(Whole)",
        "Commodity_Code": "63",
        "District": "Vidisha",
        "Grade": "FAQ",
        "Market": market,
        "Max_Price": "6000",
        "Min_Price": "0",
        "Modal_Price": 5715,
        "State": "Madhya Pradesh",
        "Variety": "Masur Dal",
    }


def synthetic_api(
    per_day: int, page_limit: int
) -> tuple[httpx.MockTransport, list[dict[str, str]]]:
    """A fake data.gov.in: ``per_day`` rows every day; honours range filters and ``limit``."""
    calls: list[dict[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        q = dict(request.url.params)
        calls.append(q)
        lo = date.fromisoformat(q["range[Arrival_Date][gte]"])
        hi = date.fromisoformat(q["range[Arrival_Date][lte]"])
        days = [date.fromordinal(o) for o in range(lo.toordinal(), hi.toordinal() + 1)]
        rows = [synthetic_record(d, f"M{i}") for d in days for i in range(per_day)]
        limit = min(int(q["limit"]), page_limit)
        body = {
            "status": "ok",
            "total": len(rows),
            "count": min(limit, len(rows)),
            "records": rows[:limit],
        }
        return httpx.Response(200, json=body)

    return httpx.MockTransport(handler), calls


async def test_month_is_split_until_every_window_fits_one_page(tmp_path: Path) -> None:
    transport, calls = synthetic_api(per_day=3, page_limit=1000)
    store = RawStore(tmp_path)
    async with PoliteClient("t", default_policy=FAST, transport=transport) as client:
        batch = await datagovin.fetch_month(
            client,
            store,
            api_key="secret-key",
            code=63,
            month=datagovin.Month(2024, 1),
            page_size=20,
        )
    doc = json.loads(store.read(batch))
    assert doc["rows"] == 31 * 3
    assert all(p["rows"] <= 20 for p in doc["pages"])
    frame = datagovin.load_cached(store)
    assert frame.height == 93
    assert frame["date"].n_unique() == 31
    assert frame["min_price"].to_list()[0] == 0.0  # parsed as-is; cleaning nulls it later
    # The API key never reaches the manifest.
    manifest = (tmp_path / "datagovin" / "_manifest.jsonl").read_text()
    assert "secret-key" not in manifest
    assert all(c["api-key"] == "secret-key" for c in calls)


async def test_short_page_is_an_error_not_silent_truncation(tmp_path: Path) -> None:
    transport, _ = synthetic_api(per_day=50, page_limit=10)  # server caps pages below what we asked
    async with PoliteClient("t", default_policy=FAST, transport=transport) as client:
        with pytest.raises(FetchError):
            await datagovin.fetch_month(
                client,
                RawStore(tmp_path),
                api_key="k",
                code=63,
                month=datagovin.Month(2024, 2),
                page_size=100,
            )


async def test_fetch_range_skips_cached_final_months_and_survives_failures(tmp_path: Path) -> None:
    transport, calls = synthetic_api(per_day=1, page_limit=1000)
    store = RawStore(tmp_path)
    async with PoliteClient("t", default_policy=FAST, transport=transport) as client:
        first = await datagovin.fetch_range(
            client,
            store,
            api_key="k",
            codes=[63],
            start=date(2024, 1, 1),
            end=date(2024, 3, 31),
            today=date(2026, 1, 1),
        )
        n_calls = len(calls)
        second = await datagovin.fetch_range(
            client,
            store,
            api_key="k",
            codes=[63],
            start=date(2024, 1, 1),
            end=date(2024, 3, 31),
            today=date(2026, 1, 1),
        )
    assert (first.fetched, first.skipped_cached) == (3, 0)
    assert (second.fetched, second.skipped_cached) == (0, 3)
    assert len(calls) == n_calls

    def broken(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"status": "error", "message": "Invalid key"})

    async with PoliteClient(
        "t", default_policy=FAST, transport=httpx.MockTransport(broken)
    ) as client:
        summary = await datagovin.fetch_range(
            client,
            RawStore(tmp_path / "b"),
            api_key="k",
            codes=[63, 49],
            start=date(2024, 1, 1),
            end=date(2024, 1, 31),
            today=date(2026, 1, 1),
        )
    assert summary.fetched == 0
    assert len(summary.failed) == 2  # both commodities tried; neither blocked the other


async def test_a_silently_empty_answer_is_rechecked_and_never_cached(tmp_path: Path) -> None:
    """data.gov.in once answered status ok with zero rows for tur, Feb-Dec 2026, while degraded."""
    transport, calls = synthetic_api(per_day=1, page_limit=1000)
    outage = {"left": 0}

    def flaky(request: httpx.Request) -> httpx.Response:
        if outage["left"] > 0:
            outage["left"] -= 1
            calls.append(dict(request.url.params))
            return httpx.Response(200, json={"status": "ok", "total": 0, "count": 0, "records": []})
        return transport.handle_request(request)

    store = RawStore(tmp_path)
    args: dict[str, Any] = {
        "api_key": "k",
        "codes": [49],
        "start": date(2024, 1, 1),
        "end": date(2024, 1, 31),
        "today": date(2026, 1, 1),
        "empty_recheck_s": 0,
    }
    async with PoliteClient(
        "t", default_policy=FAST, transport=httpx.MockTransport(flaky)
    ) as client:
        # One empty answer: the recheck gets the real rows.
        outage["left"] = 1
        s1 = await datagovin.fetch_range(client, store, **args)
        assert (s1.fetched, len(calls)) == (1, 2)
        assert datagovin._cached_rows(store, "prices/49/2024-01/_batch") == 31

        # Empty twice in a row: stored as empty, but asked again on the next run, not skipped.
        store2 = RawStore(tmp_path / "b")
        outage["left"] = 2
        s2 = await datagovin.fetch_range(client, store2, **args)
        assert datagovin._cached_rows(store2, "prices/49/2024-01/_batch") == 0
        s3 = await datagovin.fetch_range(client, store2, **args)
    assert (s2.fetched, s3.fetched, s3.skipped_cached) == (1, 1, 0)
    assert datagovin._cached_rows(store2, "prices/49/2024-01/_batch") == 31


def test_recent_months_are_not_final() -> None:
    assert datagovin.is_final(datagovin.Month(2026, 10), date(2026, 12, 24), revision_days=45)
    assert not datagovin.is_final(datagovin.Month(2026, 11), date(2026, 12, 24), revision_days=45)


# ---------------------------------------------------------------- http client


async def test_robots_txt_is_honoured() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nDisallow: /private\n")
        return httpx.Response(200, text="ok")

    async with PoliteClient(
        "bot", default_policy=HostPolicy(0.0, True), transport=httpx.MockTransport(handler)
    ) as c:
        assert (await c.get("https://x.test/public")).text == "ok"
        with pytest.raises(RobotsDisallowedError):
            await c.get("https://x.test/private/doc.pdf")


async def test_unreachable_robots_means_do_not_fetch() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503) if request.url.path == "/robots.txt" else httpx.Response(200)

    async with PoliteClient(
        "bot", default_policy=HostPolicy(0.0, True), transport=httpx.MockTransport(handler)
    ) as c:
        with pytest.raises(RobotsDisallowedError):
            await c.get("https://x.test/page")


async def test_retries_then_succeeds_on_429() -> None:
    seen: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(1)
        return httpx.Response(429) if len(seen) < 3 else httpx.Response(200, text="ok")

    async with PoliteClient(
        "bot", default_policy=FAST, backoff_s=0.0, transport=httpx.MockTransport(handler)
    ) as c:
        assert (await c.get("https://x.test/a")).text == "ok"
    assert len(seen) == 3


# ---------------------------------------------------------------- manual drops


def _drop(tmp_path: Path, name: str, text: str, sidecar: dict[str, Any] | None = None) -> RawStore:
    inbox = tmp_path / "agmarknet" / "manual"
    inbox.mkdir(parents=True, exist_ok=True)
    (inbox / name).write_text(text, encoding="utf-8")
    if sidecar is not None:
        (inbox / f"{name}.source.json").write_text(json.dumps(sidecar), encoding="utf-8")
    store = RawStore(tmp_path)
    manual.register_drops(store, tmp_path)
    return store


def test_agmarknet_export_with_arrivals_and_units(tmp_path: Path) -> None:
    csv = (
        "Sl no.,District Name,Market Name,Commodity,Variety,Grade,Arrivals (Quintal),"
        "Min Price (Rs./Quintal),Max Price (Rs./Quintal),Modal Price (Rs./Kg),Price Date\n"
        '1,Vidisha,Sironj,Lentil (Masur)(Whole),Masur Dal,FAQ,"1,200",5000,6000,55.5,01 Jan 2024\n'
    )
    store = _drop(
        tmp_path,
        "synthetic_masur.csv",
        csv,
        {
            "url": "https://agmarknet.gov.in/x",
            "downloaded_on": "2026-12-20",
            "defaults": {"state": "Madhya Pradesh"},
        },
    )
    df = manual.load_cached(store, catalog=Catalog.load(CONFIG), config_dir=CONFIG)
    row = df.row(0, named=True)
    assert row["commodity_code"] == 63
    assert row["state"] == "Madhya Pradesh"
    assert row["arrivals_tonnes"] == pytest.approx(120.0)  # 1,200 quintal = 120 t
    assert row["modal_price"] == pytest.approx(5550.0)  # Rs/kg -> Rs/quintal
    assert row["date"] == date(2024, 1, 1)
    prov = next(store.records(manual.SOURCE))
    assert prov.url == "https://agmarknet.gov.in/x"


def test_registering_twice_does_not_duplicate(tmp_path: Path) -> None:
    store = _drop(
        tmp_path,
        "synthetic_a.csv",
        "Market,Modal Price (Rs./Quintal),Price Date,Commodity\nX,1,01 Jan 2024,Peas(Dry)\n",
    )
    assert manual.register_drops(store, tmp_path) == []


@pytest.mark.parametrize(
    ("header", "message"),
    [
        ("Market,Modal Price (Rs./Quintal),Price Date,Commodity,Mystery\n", "unrecognised headers"),
        ("Market,Modal Price,Price Date,Commodity\n", "has no unit"),
        ("Market,Modal Price (USD/lb),Price Date,Commodity\n", "unknown unit"),
        ("Market,Price Date,Commodity\n", "missing required"),
    ],
)
def test_bad_files_fail_loudly(tmp_path: Path, header: str, message: str) -> None:
    ncols = header.count(",") + 1
    store = _drop(tmp_path, "synthetic_bad.csv", header + ",".join(["x"] * ncols) + "\n")
    with pytest.raises(manual.ManualFileError, match=message):
        manual.load_cached(store, catalog=Catalog.load(CONFIG), config_dir=CONFIG)


def test_parse_page_reads_both_eras() -> None:
    body = json.dumps(
        {"status": "ok", "total": 1, "records": [synthetic_record(date(2026, 11, 2))]}
    ).encode()
    df = datagovin.parse_page(body, retrieved_at=datetime(2026, 12, 24, tzinfo=UTC), sha256="s")
    assert df["modal_price"].to_list() == [5715.0]
    assert df["date"].to_list() == [date(2026, 11, 2)]
