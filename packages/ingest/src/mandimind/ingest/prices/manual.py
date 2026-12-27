"""Files exported by hand from Agmarknet or the CEDA Agmarknet portal.

These are the only arrivals source: the data.gov.in price API has no quantities, and Agmarknet's
own site has no documented public API (ADR 0011). Drop CSV or XLSX files into
``data/raw/agmarknet/manual/``. Optionally put a sidecar ``<file>.source.json`` next to each one::

    {"url": "https://agmarknet.gov.in/...", "license": "...", "downloaded_on": "2026-12-20",
     "defaults": {"state": "Madhya Pradesh", "commodity": "Lentil (Masur)(Whole)"}}

``defaults`` fills columns the export leaves out (Agmarknet market-wise exports have no state).
``register_drops`` copies each new file into the raw store with provenance; ``load_cached`` parses
every registered file into the common raw-price shape.
"""

from __future__ import annotations

import io
import json
import re
import tomllib
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import polars as pl

from mandimind.ingest.catalog import Catalog, UnknownCommodityError, fold
from mandimind.ingest.prices.datagovin import RAW_PRICE_COLUMNS, empty_raw_prices
from mandimind.ingest.raw import Provenance, RawStore, sha256_bytes

SOURCE = "agmarknet_manual"
INBOX = Path("agmarknet") / "manual"
SUFFIXES = (".csv", ".xlsx")

#: Unit found in a header -> factor to Rs/quintal (prices) or tonnes (arrivals).
UNITS: dict[str, tuple[str, float]] = {
    "rs./quintal": ("price", 1.0),
    "rs/quintal": ("price", 1.0),
    "rs./qtl": ("price", 1.0),
    "rs./kg": ("price", 100.0),
    "rs/kg": ("price", 100.0),
    "tonnes": ("qty", 1.0),
    "tonne": ("qty", 1.0),
    "metric tonnes": ("qty", 1.0),
    "quintal": ("qty", 0.1),
    "quintals": ("qty", 0.1),
}
_UNIT = re.compile(r"\(([^)]*)\)\s*$")
DATE_FORMATS = ("%d %b %Y", "%d-%b-%Y", "%d/%m/%Y", "%d-%m-%Y", "%Y-%m-%d")


class ManualFileError(ValueError):
    pass


def register_drops(store: RawStore, raw_root: Path) -> list[Provenance]:
    """Copy new files from the inbox into the raw store. Already-registered files are skipped."""
    inbox = raw_root / INBOX
    if not inbox.exists():
        return []
    known = {p.sha256 for p in store.records(SOURCE)}
    added: list[Provenance] = []
    for path in sorted(inbox.iterdir()):
        if path.suffix.lower() not in SUFFIXES:
            continue
        payload = path.read_bytes()
        if sha256_bytes(payload) in known:
            continue
        sidecar = path.with_name(path.name + ".source.json")
        meta: dict[str, Any] = json.loads(sidecar.read_text("utf-8")) if sidecar.exists() else {}
        added.append(
            store.put(
                SOURCE,
                f"manual/{path.stem}",
                payload,
                url=str(meta.get("url") or f"manual:{path.name}"),
                license=str(meta.get("license") or "unspecified (manual export; see note)"),
                suffix=path.suffix.lower(),
                params={"file": path.name, "defaults": meta.get("defaults", {})},
                note=f"dropped by hand; downloaded_on={meta.get('downloaded_on', 'unknown')}",
            )
        )
    return added


def _load_headers(config_dir: Path) -> tuple[dict[str, str], set[str], list[str]]:
    with (config_dir / "manual_headers.toml").open("rb") as fh:
        cfg = tomllib.load(fh)
    alias = {fold(a): field for field, names in cfg["fields"].items() for a in names}
    return alias, {fold(i) for i in cfg["ignored"]["headers"]}, list(cfg["required"]["fields"])


def _split_header(header: str) -> tuple[str, str | None]:
    m = _UNIT.search(header)
    if not m:
        return fold(header), None
    return fold(header[: m.start()]), fold(m.group(1))


def _parse_date(text: str) -> date | None:
    text = text.strip()
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).replace(tzinfo=UTC).date()
        except ValueError:
            continue
    return None


def _read_table(payload: bytes, suffix: str) -> pl.DataFrame:
    if suffix == ".csv":
        return pl.read_csv(io.BytesIO(payload), infer_schema=False, encoding="utf8-lossy")
    return pl.read_excel(io.BytesIO(payload), infer_schema_length=0)


def parse_file(
    payload: bytes, prov: Provenance, *, catalog: Catalog, config_dir: Path
) -> pl.DataFrame:
    alias, ignored, required = _load_headers(config_dir)
    table = _read_table(payload, Path(prov.path).suffix.lower())
    columns: dict[str, tuple[str, float]] = {}
    unknown: list[str] = []
    for header in table.columns:
        name, unit = _split_header(header)
        if name in ignored:
            continue
        field = alias.get(name)
        if field is None:
            unknown.append(header)
            continue
        factor = 1.0
        if field in {"min_price", "max_price", "modal_price", "arrivals"}:
            if unit is None:
                raise ManualFileError(f"{prov.params.get('file')}: header {header!r} has no unit")
            kind, factor = UNITS.get(unit, ("", 0.0))
            expected = "qty" if field == "arrivals" else "price"
            if kind != expected:
                raise ManualFileError(f"{prov.params.get('file')}: unknown unit in {header!r}")
        columns[field] = (header, factor)
    if unknown:
        raise ManualFileError(
            f"{prov.params.get('file')}: unrecognised headers {unknown}; add them to "
            "config/manual_headers.toml"
        )
    defaults: dict[str, str] = dict(prov.params.get("defaults") or {})
    missing = [f for f in required if f not in columns and f not in defaults]
    if missing:
        raise ManualFileError(f"{prov.params.get('file')}: missing required columns {missing}")

    def col(field: str) -> pl.Expr:
        if field in columns:
            return pl.col(columns[field][0]).cast(pl.String).str.strip_chars()
        return pl.lit(defaults.get(field), dtype=pl.String)

    def num(field: str) -> pl.Expr:
        if field not in columns:
            return pl.lit(None, dtype=pl.Float64)
        header, factor = columns[field]
        cleaned = pl.col(header).cast(pl.String).str.replace_all(",", "").str.strip_chars()
        return cleaned.cast(pl.Float64, strict=False) * factor

    names = table.select(col("commodity").alias("c")).to_series().unique().drop_nulls()
    try:
        codes = {n: catalog.by_slug(catalog.slug_for_name(n)).agmarknet_code for n in names}
    except UnknownCommodityError as exc:
        raise ManualFileError(f"{prov.params.get('file')}: unknown commodity {exc}") from None

    out = table.select(
        pl.lit("agmarknet-manual").alias("source"),
        col("commodity")
        .replace_strict(codes, return_dtype=pl.Int64, default=None)
        .alias("commodity_code"),
        col("commodity").alias("commodity_name"),
        col("state").alias("state"),
        col("district").alias("district"),
        col("market").alias("market"),
        col("variety").alias("variety"),
        col("grade").alias("grade"),
        col("date").map_elements(_parse_date, return_dtype=pl.Date).alias("date"),
        num("min_price").alias("min_price"),
        num("max_price").alias("max_price"),
        num("modal_price").alias("modal_price"),
        num("arrivals").alias("arrivals_tonnes"),
        pl.lit(prov.retrieved_at, dtype=pl.Datetime("us", "UTC")).alias("retrieved_at"),
        pl.lit(prov.sha256).alias("raw_sha256"),
    )
    bad_dates = out.filter(pl.col("date").is_null()).height
    if bad_dates:
        raise ManualFileError(f"{prov.params.get('file')}: {bad_dates} rows have unreadable dates")
    return out.cast(RAW_PRICE_COLUMNS)  # type: ignore[arg-type]


def load_cached(store: RawStore, *, catalog: Catalog, config_dir: Path) -> pl.DataFrame:
    frames = [
        parse_file(store.read(p), p, catalog=catalog, config_dir=config_dir)
        for p in store.latest_by_key(SOURCE, "manual/").values()
    ]
    return pl.concat(frames, how="vertical") if frames else empty_raw_prices()
