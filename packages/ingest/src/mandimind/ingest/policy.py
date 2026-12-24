"""Raw policy and news documents: DGFT listings and PDFs, GDELT article metadata, manual drops.

Nothing here interprets a document; Milestone 4's agent extracts events from what is stored.
``documents`` is the index: one row per stored document with URL, title, publication date,
retrieval time and the sha256 of the raw bytes.
"""

from __future__ import annotations

import asyncio
import html
import json
import re
import tomllib
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import polars as pl

from mandimind.common.logging import get_logger
from mandimind.ingest.catalog import fold
from mandimind.ingest.http import FetchError, PoliteClient
from mandimind.ingest.raw import Provenance, RawStore, sha256_bytes

log = get_logger(__name__)

DGFT = "dgft"
DGFT_LISTING = "https://www.dgft.gov.in/CP/"
DGFT_LICENSE = "Government of India public notification (Government Open Data License - India)"
GDELT = "gdelt"
GDELT_API = "https://api.gdeltproject.org/api/v2/doc/doc"
GDELT_HOST = "api.gdeltproject.org"
GDELT_LICENSE = "GDELT: unlimited, unrestricted use with citation"
MANUAL = "policy_manual"
MANUAL_INBOX = Path("policy") / "manual"
THROTTLED = "Please limit requests"


@dataclass(frozen=True, slots=True)
class PolicyConfig:
    dgft_pages: list[str]
    dgft_keywords: list[str]
    gdelt_start: date
    gdelt_query: str
    gdelt_max_records: int
    gdelt_max_consecutive_failures: int
    manual_suffixes: list[str]

    @classmethod
    def load(cls, config_dir: Path) -> PolicyConfig:
        with (config_dir / "policy_sources.toml").open("rb") as fh:
            c = tomllib.load(fh)
        return cls(
            dgft_pages=c["dgft"]["pages"],
            dgft_keywords=c["dgft"]["keywords"],
            gdelt_start=c["gdelt"]["start"],
            gdelt_query=c["gdelt"]["query"],
            gdelt_max_records=int(c["gdelt"]["max_records"]),
            gdelt_max_consecutive_failures=int(c["gdelt"]["max_consecutive_failures"]),
            manual_suffixes=c["manual"]["suffixes"],
        )


def matched_keywords(text: str, keywords: list[str]) -> list[str]:
    t = fold(text)
    return [k for k in keywords if re.search(rf"\b{re.escape(fold(k))}\b", t)]


# ------------------------------------------------------------------------------- DGFT

_ROW = re.compile(r"<tr[^>]*>(.*?)</tr>", re.S)
_CELL = re.compile(r"<t[dh][^>]*>(.*?)</t[dh]>", re.S)
_HREF = re.compile(r'href="([^"]+\.pdf)"', re.I)
_TAG = re.compile(r"<[^>]+>")


def parse_dgft_listing(page_html: str) -> list[dict[str, Any]]:
    """Rows of a DGFT listing table: number, description, date (dd/mm/yyyy), pdf url."""
    out = []
    for row in _ROW.findall(page_html):
        cells = [" ".join(html.unescape(_TAG.sub(" ", c)).split()) for c in _CELL.findall(row)]
        pdfs = _HREF.findall(row)
        if len(cells) < 5 or not pdfs:
            continue
        try:
            published = datetime.strptime(cells[4], "%d/%m/%Y").replace(tzinfo=UTC).date()
        except ValueError:
            continue
        out.append(
            {
                "number": cells[1],
                "description": cells[3],
                "published_at": published,
                "url": html.unescape(pdfs[0]),
            }
        )
    return out


async def fetch_dgft(
    client: PoliteClient, store: RawStore, cfg: PolicyConfig
) -> tuple[int, list[str]]:
    """Store each listing page, then any matching PDF not stored yet. Returns (new PDFs, failures)."""
    known = {p.url for p in store.records(DGFT)}
    new, failed = 0, []
    for page in cfg.dgft_pages:
        try:
            resp = await client.get(DGFT_LISTING, params={"opt": page})
        except FetchError as exc:
            failed.append(f"dgft {page}: {exc}")
            continue
        today = datetime.now(UTC).date().isoformat()
        store.put(
            DGFT,
            f"listing/{page}/{today}",
            resp.content,
            url=f"{DGFT_LISTING}?opt={page}",
            license=DGFT_LICENSE,
            suffix=".html",
            compress=True,
        )
        for row in parse_dgft_listing(resp.text):
            hits = matched_keywords(row["description"], cfg.dgft_keywords)
            if not hits or row["url"] in known:
                continue
            try:
                pdf = await client.get(row["url"])
            except FetchError as exc:
                failed.append(f"dgft {row['number']}: {exc}")
                continue
            store.put(
                DGFT,
                f"{page}/{re.sub(r'[^A-Za-z0-9-]+', '_', row['number'])}",
                pdf.content,
                url=row["url"],
                license=DGFT_LICENSE,
                suffix=".pdf",
                params={
                    "title": row["description"],
                    "number": row["number"],
                    "published_at": row["published_at"].isoformat(),
                    "kind": page,
                    "keywords": hits,
                },
            )
            known.add(row["url"])
            new += 1
    return new, failed


# ------------------------------------------------------------------------------- GDELT


def _months(start: date, end: date) -> Iterator[tuple[date, date]]:
    d = date(start.year, start.month, 1)
    while d <= end:
        nxt = date(d.year + (d.month == 12), d.month % 12 + 1, 1)
        yield d, min(nxt - timedelta(days=1), end)
        d = nxt


async def fetch_gdelt(
    client: PoliteClient,
    store: RawStore,
    cfg: PolicyConfig,
    *,
    today: date,
    start: date | None = None,
    throttle_wait_s: float = 60.0,
) -> tuple[int, list[str]]:
    """One query per month; past months are fetched once, the current month every run.

    GDELT throttles by address. A refusal that survives the client's own retries means it wants us
    to go away for a while, so after ``cfg.gdelt_max_consecutive_failures`` refused months in a row
    the run stops and reports how many months are left. Nothing is lost: the next run resumes.
    """
    fetched, failed = 0, []
    todo = [
        (lo, hi)
        for lo, hi in _months(start or cfg.gdelt_start, today)
        if not (hi < today - timedelta(days=7) and store.latest(GDELT, f"doc/{lo:%Y-%m}"))
    ]
    streak = 0
    for i, (lo, hi) in enumerate(todo):
        if streak >= cfg.gdelt_max_consecutive_failures:
            left = len(todo) - i
            failed.append(
                f"gdelt stopped after {streak} refused months in a row; "
                f"{left} months left for the next run (from {lo:%Y-%m})"
            )
            log.warning("gdelt.stopped", refused_in_a_row=streak, months_left=left)
            break
        key = f"doc/{lo:%Y-%m}"
        params = {
            "query": cfg.gdelt_query,
            "mode": "artlist",
            "format": "json",
            "maxrecords": str(cfg.gdelt_max_records),
            "sort": "datedesc",
            "startdatetime": f"{lo:%Y%m%d}000000",
            "enddatetime": f"{hi:%Y%m%d}235959",
        }
        try:
            resp = await client.get(GDELT_API, params=params)
            if resp.text.lstrip().startswith(THROTTLED):
                await asyncio.sleep(
                    throttle_wait_s
                )  # GDELT asks for space; give it, then once more
                resp = await client.get(GDELT_API, params=params)
            if not resp.text.lstrip().startswith("{"):
                raise FetchError(f"GDELT refused: {resp.text[:80]}")
        except FetchError as exc:
            streak += 1
            failed.append(f"gdelt {lo:%Y-%m}: {exc}")
            log.warning("gdelt.failed", month=f"{lo:%Y-%m}", error=str(exc))
            continue
        streak = 0
        store.put(
            GDELT,
            key,
            resp.content,
            url=GDELT_API,
            license=GDELT_LICENSE,
            suffix=".json",
            compress=True,
            params=params,
        )
        fetched += 1
    return fetched, failed


# ------------------------------------------------------------------------------- manual


def register_manual(store: RawStore, raw_root: Path, cfg: PolicyConfig) -> list[Provenance]:
    inbox = raw_root / MANUAL_INBOX
    if not inbox.exists():
        return []
    known = {p.sha256 for p in store.records(MANUAL)}
    added = []
    for path in sorted(inbox.iterdir()):
        if path.suffix.lower() not in cfg.manual_suffixes:
            continue
        payload = path.read_bytes()
        if sha256_bytes(payload) in known:
            continue
        side = path.with_name(path.name + ".source.json")
        meta: dict[str, Any] = json.loads(side.read_text("utf-8")) if side.exists() else {}
        added.append(
            store.put(
                MANUAL,
                f"manual/{path.stem}",
                payload,
                url=str(meta.get("url") or f"manual:{path.name}"),
                license=str(meta.get("license") or "unspecified (manual download)"),
                suffix=path.suffix.lower(),
                params={
                    "title": meta.get("title"),
                    "published_at": meta.get("published_at"),
                    "publisher": meta.get("publisher"),
                    "kind": "manual",
                },
                note="dropped by hand",
            )
        )
    return added


# ------------------------------------------------------------------------------- index

DOC_COLUMNS: dict[str, pl.DataType] = {
    "doc_id": pl.String(),
    "source": pl.String(),
    "kind": pl.String(),
    "url": pl.String(),
    "title": pl.String(),
    "published_at": pl.Date(),
    "domain": pl.String(),
    "language": pl.String(),
    "raw_path": pl.String(),
    "raw_sha256": pl.String(),
    "retrieved_at": pl.Datetime("us", "UTC"),
}


def _date(text: str | None) -> date | None:
    if not text:
        return None
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None


def build_documents(store: RawStore) -> pl.DataFrame:
    rows: list[dict[str, Any]] = []
    for p in store.latest_by_key(DGFT).values():
        if p.key.startswith("listing/"):
            continue
        rows.append(
            {
                "doc_id": p.sha256[:16],
                "source": "dgft",
                "kind": p.params.get("kind"),
                "url": p.url,
                "title": p.params.get("title"),
                "published_at": _date(p.params.get("published_at")),
                "domain": "dgft.gov.in",
                "language": "English",
                "raw_path": p.path,
                "raw_sha256": p.sha256,
                "retrieved_at": p.retrieved_at,
            }
        )
    for p in store.latest_by_key(MANUAL).values():
        rows.append(
            {
                "doc_id": p.sha256[:16],
                "source": "manual",
                "kind": p.params.get("publisher") or "manual",
                "url": p.url,
                "title": p.params.get("title"),
                "published_at": _date(p.params.get("published_at")),
                "domain": None,
                "language": None,
                "raw_path": p.path,
                "raw_sha256": p.sha256,
                "retrieved_at": p.retrieved_at,
            }
        )
    for p in store.latest_by_key(GDELT, "doc/").values():
        for a in json.loads(store.read(p) or b"{}").get("articles", []):
            seen = a.get("seendate", "")
            rows.append(
                {
                    "doc_id": sha256_bytes(a["url"].encode())[:16],
                    "source": "gdelt",
                    "kind": "news",
                    "url": a["url"],
                    "title": " ".join(str(a.get("title", "")).split()),
                    "published_at": datetime.strptime(seen[:8], "%Y%m%d").replace(tzinfo=UTC).date()
                    if len(seen) >= 8
                    else None,
                    "domain": a.get("domain"),
                    "language": a.get("language"),
                    "raw_path": p.path,
                    "raw_sha256": p.sha256,
                    "retrieved_at": p.retrieved_at,
                }
            )
    if not rows:
        return pl.DataFrame(schema=DOC_COLUMNS)
    return (
        pl.DataFrame(rows, schema=DOC_COLUMNS)
        .unique("doc_id", keep="first")
        .sort("published_at", "doc_id", nulls_last=True)
    )
