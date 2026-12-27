"""District crop statistics (DES, via data.gov.in) and the growing districts of each pulse.

Resource ``35be999b-0208-4354-b557-f6ca9a5355de``: "District-wise, season-wise crop production
statistics from 1997" (Directorate of Economics and Statistics, Ministry of Agriculture),
Government Open Data License - India. Area in hectares, production in tonnes.

Growing districts are chosen from the most recent ``recent_years`` crop years in the table: rank
districts by mean sown area; take them in order until they cover ``area_share`` of the national
area for that pulse, at least ``min_districts`` and at most ``max_districts``. The dominant season
(by area) of each district is recorded for the NDVI season curve.
"""

from __future__ import annotations

import json
import tomllib
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import polars as pl

from mandimind.common.logging import get_logger
from mandimind.ingest.catalog import Catalog
from mandimind.ingest.http import FetchError, PoliteClient
from mandimind.ingest.raw import RawStore

log = get_logger(__name__)

SOURCE = "datagovin"
RESOURCE = "35be999b-0208-4354-b557-f6ca9a5355de"
API = f"https://api.data.gov.in/resource/{RESOURCE}"
LICENSE = "Government Open Data License - India"
PAGE = 1000


async def fetch_crop(
    client: PoliteClient, store: RawStore, *, api_key: str, crop: str, force: bool = False
) -> int:
    """All rows for one crop, paged by offset over a result sorted by (crop_year, state, district).

    This table is static (last updated 2021), so it is fetched once and cached. Returns row count.
    """
    key = f"cropstats/{crop.replace('/', '_')}"
    if not force and store.latest(SOURCE, f"{key}/_batch"):
        return -1
    pages: list[dict[str, Any]] = []
    offset, total = 0, None
    while total is None or offset < total:
        params = {
            "api-key": api_key,
            "format": "json",
            "limit": str(PAGE),
            "offset": str(offset),
            "filters[crop]": crop,
            "sort[crop_year]": "asc",
            "sort[state_name]": "asc",
            "sort[district_name]": "asc",
            "sort[season]": "asc",
        }
        resp = await client.get(API, params=params)
        doc = resp.json()
        if doc.get("status") not in (None, "ok") or "records" not in doc:
            raise FetchError(f"crop stats {crop}: {str(doc)[:200]}")
        total = int(doc.get("total", 0))
        public = {k: v for k, v in params.items() if k != "api-key"}
        prov = store.put(
            SOURCE,
            f"{key}/o{offset:06d}",
            resp.content,
            url=API,
            license=LICENSE,
            suffix=".json",
            compress=True,
            params=public,
        )
        pages.append({"offset": offset, "rows": len(doc["records"]), "path": prov.path})
        if not doc["records"]:
            break
        offset += len(doc["records"])
    rows = sum(p["rows"] for p in pages)
    if rows != total:
        raise FetchError(f"crop stats {crop}: got {rows} rows, API total {total}")
    store.put(
        SOURCE,
        f"{key}/_batch",
        json.dumps({"resource": RESOURCE, "crop": crop, "rows": rows, "pages": pages}).encode(),
        url=API,
        license=LICENSE,
        suffix=".json",
        note="batch index written by MandiMind",
    )
    return rows


def load_crop_stats(store: RawStore, catalog: Catalog) -> pl.DataFrame:
    by_crop = {c.crop_stats_name: c.slug for c in catalog.commodities}
    paths = {p.path: p for p in store.records(SOURCE)}
    rows: list[dict[str, Any]] = []
    for key, batch_prov in sorted(store.latest_by_key(SOURCE, "cropstats/").items()):
        if not key.endswith("/_batch"):
            continue
        batch = json.loads(store.read(batch_prov))
        for page in batch["pages"]:
            prov = paths[page["path"]]
            for r in json.loads(store.read(prov))["records"]:
                rows.append(
                    {
                        "commodity": by_crop.get(r["crop"]),
                        "crop": r["crop"],
                        "state": r["state_name"],
                        "district": r["district_name"],
                        "crop_year": int(r["crop_year"]),
                        "season": str(r["season"]).strip(),
                        "area_ha": float(r["area_"])
                        if r.get("area_") not in (None, "", "NA")
                        else None,
                        "production_t": float(r["production_"])
                        if r.get("production_") not in (None, "", "NA")
                        else None,
                        "retrieved_at": prov.retrieved_at,
                    }
                )
    schema: dict[str, pl.DataType] = {
        "commodity": pl.String(),
        "crop": pl.String(),
        "state": pl.String(),
        "district": pl.String(),
        "crop_year": pl.Int64(),
        "season": pl.String(),
        "area_ha": pl.Float64(),
        "production_t": pl.Float64(),
        "retrieved_at": pl.Datetime("us", "UTC"),
    }
    return pl.DataFrame(rows, schema=schema).filter(pl.col("commodity").is_not_null())


@dataclass(frozen=True, slots=True)
class GrowingConfig:
    recent_years: int
    area_share: float
    min_districts: int
    max_districts: int

    @classmethod
    def load(cls, config_dir: Path) -> GrowingConfig:
        with (config_dir / "seasons.toml").open("rb") as fh:
            c = tomllib.load(fh)["growing_districts"]
        return cls(**{f: c[f] for f in cls.__slots__})


def growing_districts(stats: pl.DataFrame, cfg: GrowingConfig) -> pl.DataFrame:
    """One row per (commodity, district) chosen, with area, share and dominant season."""
    out: list[pl.DataFrame] = []
    for (commodity,), g in stats.group_by("commodity", maintain_order=True):
        last = int(g["crop_year"].max())  # type: ignore[arg-type]
        recent = g.filter(pl.col("crop_year") > last - cfg.recent_years)
        n_years = recent["crop_year"].n_unique()
        by_season = recent.group_by("state", "district", "season").agg(pl.col("area_ha").sum())
        dominant = (
            by_season.sort("area_ha", descending=True)
            .group_by("state", "district", maintain_order=True)
            .agg(pl.col("season").first().alias("dominant_season"))
        )
        area = (
            recent.group_by("state", "district")
            .agg((pl.col("area_ha").sum() / n_years).alias("mean_area_ha"))
            .join(dominant, on=["state", "district"])
            .sort(["mean_area_ha", "state", "district"], descending=[True, False, False])
        )
        total = area["mean_area_ha"].sum()
        area = area.with_columns(
            (pl.col("mean_area_ha") / total).alias("area_share"),
            (pl.col("mean_area_ha").cum_sum() / total).alias("cum_share"),
            pl.int_range(1, pl.len() + 1).alias("rank"),
        )
        prev_cum = pl.col("cum_share") - pl.col("area_share")
        chosen = area.filter(
            (pl.col("rank") <= cfg.max_districts)
            & ((prev_cum < cfg.area_share) | (pl.col("rank") <= cfg.min_districts))
        )
        out.append(
            chosen.with_columns(
                pl.lit(commodity).alias("commodity"),
                pl.lit(f"{last - cfg.recent_years + 1}-{last}").alias("years"),
            )
        )
    if not out:
        return pl.DataFrame()
    return pl.concat(out).select(
        "commodity",
        "rank",
        "state",
        "district",
        "mean_area_ha",
        "area_share",
        "cum_share",
        "dominant_season",
        "years",
    )


def fetched_at() -> datetime:
    return datetime.now(UTC)
