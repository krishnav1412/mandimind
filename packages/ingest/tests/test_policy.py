from __future__ import annotations

import json
from dataclasses import replace
from datetime import date
from pathlib import Path

import httpx

from mandimind.ingest import policy
from mandimind.ingest.http import HostPolicy, PoliteClient
from mandimind.ingest.raw import RawStore

CONFIG = Path(__file__).resolve().parents[3] / "config"
FAST = HostPolicy(min_interval_s=0.0, respect_robots=False)

SYNTHETIC_LISTING = """
<table><tr><th>Sl.No.</th><th>Number</th><th>Year</th><th>Description</th><th>Date</th><th>CRT DT</th><th>Attachment</th></tr>
<tr><td>1</td><td>54/2026-27</td><td>2026</td><td>Amendment in import policy of Yellow Peas (0713 10 10)</td><td>12/12/2026</td><td>x</td>
<td><a href="https://content.example/n54.pdf">Download</a></td></tr>
<tr><td>2</td><td>53/2026-27</td><td>2026</td><td>Import policy for raw sugar &amp; molasses</td><td>30/11/2026</td><td>x</td>
<td><a href="https://content.example/n53.pdf">Download</a></td></tr>
<tr><td>3</td><td>52/2026-27</td><td>2026</td><td>Free import of Tur and Urad extended</td><td>not a date</td><td>x</td>
<td><a href="https://content.example/n52.pdf">Download</a></td></tr>
</table>
"""


def test_parse_dgft_listing_and_keywords() -> None:
    rows = policy.parse_dgft_listing(SYNTHETIC_LISTING)
    assert [r["number"] for r in rows] == ["54/2026-27", "53/2026-27"]  # bad date row skipped
    assert rows[0]["published_at"] == date(2026, 12, 12)
    cfg = policy.PolicyConfig.load(CONFIG)
    assert set(policy.matched_keywords(rows[0]["description"], cfg.dgft_keywords)) == {
        "peas",
        "yellow peas",
        "0713",
    }
    assert policy.matched_keywords(rows[1]["description"], cfg.dgft_keywords) == []
    # Word boundaries: no false hit on "turmeric" or "programme".
    assert policy.matched_keywords("Turmeric export programme", cfg.dgft_keywords) == []


async def test_dgft_downloads_only_matching_pdfs_once(tmp_path: Path) -> None:
    fetched: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        fetched.append(str(request.url))
        if request.url.path.endswith(".pdf"):
            return httpx.Response(200, content=b"%PDF-1.7 synthetic")
        return httpx.Response(200, text=SYNTHETIC_LISTING)

    store = RawStore(tmp_path)
    cfg = replace(policy.PolicyConfig.load(CONFIG), dgft_pages=["notification"])
    async with PoliteClient("t", default_policy=FAST, transport=httpx.MockTransport(handler)) as c:
        assert await policy.fetch_dgft(c, store, cfg) == (1, [])
        assert await policy.fetch_dgft(c, store, cfg) == (0, [])
    assert sum(u.endswith("n54.pdf") for u in fetched) == 1
    assert not any(u.endswith("n53.pdf") for u in fetched)
    docs = policy.build_documents(store)
    row = docs.row(0, named=True)
    assert (row["source"], row["kind"], row["published_at"]) == (
        "dgft",
        "notification",
        date(2026, 12, 12),
    )


async def test_gdelt_throttle_message_is_a_failure_not_data(tmp_path: Path) -> None:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(200, text="Please limit requests to one every 5 seconds")
        body = {
            "articles": [
                {
                    "url": "https://news.example/a",
                    "title": "  Govt extends  free import of tur ",
                    "seendate": "20240115T061500Z",
                    "domain": "news.example",
                    "language": "English",
                }
            ]
        }
        return httpx.Response(200, json=body)

    store = RawStore(tmp_path)
    cfg = policy.PolicyConfig.load(CONFIG)
    async with PoliteClient("t", default_policy=FAST, transport=httpx.MockTransport(handler)) as c:
        fetched, failed = await policy.fetch_gdelt(
            c, store, cfg, today=date(2024, 2, 20), start=date(2024, 1, 1), throttle_wait_s=0
        )
    assert (fetched, len(failed)) == (2, 0)  # throttled once, retried after the pause
    docs = policy.build_documents(store)
    assert docs["title"].to_list() == ["Govt extends free import of tur"]
    assert docs["published_at"].to_list() == [date(2024, 1, 15)]


async def test_gdelt_stops_after_refusals_in_a_row_and_resumes(tmp_path: Path) -> None:
    calls: list[str] = []
    refusing = {"on": True}

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.params["startdatetime"][:6])
        if refusing["on"]:
            return httpx.Response(429, text="Too Many Requests")
        return httpx.Response(200, json={"articles": []})

    store = RawStore(tmp_path)
    cfg = policy.PolicyConfig.load(CONFIG)
    assert cfg.gdelt_max_consecutive_failures == 2
    async with PoliteClient(
        "t", default_policy=FAST, max_retries=0, transport=httpx.MockTransport(handler)
    ) as c:
        fetched, failed = await policy.fetch_gdelt(
            c, store, cfg, today=date(2024, 6, 20), start=date(2024, 1, 1), throttle_wait_s=0
        )
        # Two refused months, then it stops instead of trying the other four.
        assert fetched == 0
        assert calls == ["202401", "202402"]
        assert "4 months left" in failed[-1]
        assert "from 2024-03" in failed[-1]

        refusing["on"] = False
        calls.clear()
        fetched, failed = await policy.fetch_gdelt(
            c, store, cfg, today=date(2024, 6, 20), start=date(2024, 1, 1), throttle_wait_s=0
        )
    assert (fetched, failed) == (6, [])
    assert calls[0] == "202401"  # resumed from the first month never stored


def test_manual_policy_drop_with_sidecar(tmp_path: Path) -> None:
    inbox = tmp_path / "policy" / "manual"
    inbox.mkdir(parents=True)
    (inbox / "synthetic_stock_limit.pdf").write_bytes(b"%PDF synthetic")
    (inbox / "synthetic_stock_limit.pdf.source.json").write_text(
        json.dumps(
            {
                "url": "https://consumeraffairs.example/order.pdf",
                "title": "Stock limits on tur and urad",
                "published_at": "2024-06-21",
                "publisher": "DoCA",
            }
        )
    )
    (inbox / "notes.docx").write_bytes(b"ignored")
    store = RawStore(tmp_path)
    added = policy.register_manual(store, tmp_path, policy.PolicyConfig.load(CONFIG))
    assert len(added) == 1
    docs = policy.build_documents(store)
    assert docs.row(0, named=True)["kind"] == "DoCA"
    assert docs.row(0, named=True)["published_at"] == date(2024, 6, 21)
