"""District boundaries (geoBoundaries gbOpen, India) and name matching.

- ADM2 districts: Open Data Commons ODbL 1.0 (source: Pathways Data / lgdirectory.gov.in).
- ADM1 states: CC BY 2.5 India. Used only to give each district its state (ADM2 has no parent
  name), by locating the district's representative point inside a state polygon.

Price and crop-statistics tables name districts as text. ``match_districts`` maps (state, district)
text to a geoBoundaries ``district_id`` by folded exact match plus the reviewed
``config/geo_aliases.toml``. Anything unmatched is returned with close suggestions for a human to
review; suggestions are never applied automatically.
"""

from __future__ import annotations

import difflib
import json
import math
import tomllib
from pathlib import Path
from typing import Any

import polars as pl
from shapely.geometry import shape
from shapely.geometry.base import BaseGeometry
from shapely.strtree import STRtree

from mandimind.ingest.catalog import fold
from mandimind.ingest.http import PoliteClient
from mandimind.ingest.raw import Provenance, RawStore

SOURCE = "geoboundaries"
META_URL = "https://www.geoboundaries.org/api/current/gbOpen/IND/{level}/"
LEVELS = ("ADM1", "ADM2")


async def fetch_boundaries(client: PoliteClient, store: RawStore) -> dict[str, Provenance]:
    """Download the simplified ADM1 and ADM2 GeoJSON for India (once; cached)."""
    out: dict[str, Provenance] = {}
    for level in LEVELS:
        cached = store.latest(SOURCE, f"IND/{level}/geojson")
        if cached is not None:
            out[level] = cached
            continue
        meta_url = META_URL.format(level=level)
        meta_resp = await client.get(meta_url)
        meta: dict[str, Any] = meta_resp.json()
        store.put(
            SOURCE,
            f"IND/{level}/meta",
            meta_resp.content,
            url=meta_url,
            license=meta["boundaryLicense"],
            suffix=".json",
        )
        url = meta["simplifiedGeometryGeoJSON"]
        geo = await client.get(url)
        out[level] = store.put(
            SOURCE,
            f"IND/{level}/geojson",
            geo.content,
            url=url,
            license=meta["boundaryLicense"],
            suffix=".geojson",
            compress=True,
            params={
                "boundaryID": meta.get("boundaryID", ""),
                "buildDate": meta.get("buildDate", ""),
            },
        )
    return out


def _area_km2(geom: BaseGeometry, lat: float) -> float:
    """Planar area in degrees scaled at the district's latitude; adequate for ranking districts."""
    return float(geom.area * 111.32 * 111.32 * math.cos(math.radians(lat)))


def build_districts(
    adm1: dict[str, Any], adm2: dict[str, Any], *, adm2_prov: Provenance
) -> pl.DataFrame:
    states = [(f["properties"]["shapeName"], shape(f["geometry"])) for f in adm1["features"]]
    tree = STRtree([g for _, g in states])
    rows: list[dict[str, Any]] = []
    for f in adm2["features"]:
        geom = shape(f["geometry"])
        pt = geom.representative_point()
        hits = [i for i in tree.query(pt) if states[int(i)][1].contains(pt)]
        state = states[int(hits[0])][0] if hits else None
        rows.append(
            {
                "district_id": f["properties"]["shapeID"],
                "district": f["properties"]["shapeName"],
                "state": state,
                "lat": round(pt.y, 5),
                "lon": round(pt.x, 5),
                "area_km2": round(_area_km2(geom, pt.y), 1),
                "geometry_wkt": geom.wkt,
                "source_url": adm2_prov.url,
                "source_sha256": adm2_prov.sha256,
                "license": adm2_prov.license,
            }
        )
    return pl.DataFrame(rows).sort("district_id")


def load_districts(store: RawStore) -> pl.DataFrame | None:
    p1 = store.latest(SOURCE, "IND/ADM1/geojson")
    p2 = store.latest(SOURCE, "IND/ADM2/geojson")
    if p1 is None or p2 is None:
        return None
    return build_districts(json.loads(store.read(p1)), json.loads(store.read(p2)), adm2_prov=p2)


# ------------------------------------------------------------------------------- matching


def _load_aliases(config_dir: Path) -> tuple[dict[str, str], dict[tuple[str, str], str]]:
    path = config_dir / "geo_aliases.toml"
    if not path.exists():
        return {}, {}
    with path.open("rb") as fh:
        raw = tomllib.load(fh)
    states = {fold(a["from"]): a["to"] for a in raw.get("state", [])}
    districts = {(fold(a["state"]), fold(a["from"])): a["to"] for a in raw.get("district", [])}
    return states, districts


def _key(text: str) -> str:
    t = fold(text)
    for suffix in (" district", " dist."):
        t = t.removesuffix(suffix)
    return t.replace("&", "and").replace("-", " ").replace(".", "")


def match_districts(names: pl.DataFrame, districts: pl.DataFrame, config_dir: Path) -> pl.DataFrame:
    """``names`` has columns state, district. Returns them with district_id (or null) and, for
    unmatched rows, up to three suggestions."""
    state_alias, district_alias = _load_aliases(config_dir)
    index: dict[tuple[str, str], str] = {}
    by_state: dict[str, list[str]] = {}
    for r in districts.iter_rows(named=True):
        if r["state"] is None:
            continue
        k = (_key(r["state"]), _key(r["district"]))
        index[k] = r["district_id"]
        by_state.setdefault(k[0], []).append(r["district"])
    out: list[dict[str, Any]] = []
    for r in (
        names.select("state", "district").unique().sort("state", "district").iter_rows(named=True)
    ):
        st = state_alias.get(fold(r["state"]), r["state"])
        dn = district_alias.get((fold(st), fold(r["district"])), r["district"])
        did = index.get((_key(st), _key(dn)))
        suggestions: list[str] = []
        if did is None:
            suggestions = difflib.get_close_matches(dn, by_state.get(_key(st), []), n=3, cutoff=0.6)
        out.append(
            {
                "state": r["state"],
                "district": r["district"],
                "district_id": did,
                "suggestions": suggestions,
            }
        )
    return pl.DataFrame(
        out,
        schema={
            "state": pl.String,
            "district": pl.String,
            "district_id": pl.String,
            "suggestions": pl.List(pl.String),
        },
    )
