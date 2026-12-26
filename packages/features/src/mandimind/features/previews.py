"""Small SVG maps of district NDVI anomaly for the web app (one per pulse, latest dekad).

Colours are not chosen here: each district path gets a class ``ndvi-bin-<n>`` (n = -2..2, or
``ndvi-bin-none``) that the web app styles with its design tokens, so both themes and the
colour-blind-safe palette apply. Each path carries its value, dekad, availability date and source
as ``data-*`` attributes and a ``<title>`` so the map is readable without colour.
"""

from __future__ import annotations

import html
from datetime import date
from pathlib import Path

import polars as pl
from shapely import wkt
from shapely.geometry import MultiPolygon, Polygon
from shapely.geometry.base import BaseGeometry

#: Bin edges in NDVI units (anomaly vs earlier years). Symmetric; 0.05 NDVI is a visible change.
BINS = (-0.10, -0.03, 0.03, 0.10)


def ndvi_bin(anom: float | None) -> str:
    if anom is None:
        return "none"
    for i, edge in enumerate(BINS):
        if anom < edge:
            return str(i - 2)
    return "2"


def _path(geom: BaseGeometry, x0: float, y1: float, k: float) -> str:
    polys = (
        geom.geoms
        if isinstance(geom, MultiPolygon)
        else [geom]
        if isinstance(geom, Polygon)
        else []
    )
    parts = []
    for p in polys:
        for ring in [p.exterior, *p.interiors]:
            pts = " ".join(f"{(x - x0) * k:.1f},{(y1 - y) * k:.1f}" for x, y in ring.coords)
            parts.append(f"M{pts}Z")
    return "".join(parts)


def render_svg(commodity_label: str, rows: pl.DataFrame, *, width: int = 480) -> str:
    """``rows``: district, state, geometry_wkt, ndvi_anom, dekad_start, available_on, product."""
    geoms = [wkt.loads(g) for g in rows["geometry_wkt"]]
    minx = min(g.bounds[0] for g in geoms)
    miny = min(g.bounds[1] for g in geoms)
    maxx = max(g.bounds[2] for g in geoms)
    maxy = max(g.bounds[3] for g in geoms)
    k = width / max(maxx - minx, 1e-9)
    height = round((maxy - miny) * k)
    dekad: date = rows["dekad_start"].max()  # type: ignore[assignment]
    title = (
        f"{commodity_label}: NDVI anomaly in growing districts, dekad starting {dekad.isoformat()}"
    )
    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" role="img" aria-labelledby="t">',
        f'<title id="t">{html.escape(title)}</title>',
    ]
    for g, r in zip(geoms, rows.iter_rows(named=True), strict=True):
        val = r["ndvi_anom"]
        label = f"{r['district']}, {r['state']}: " + (
            f"{val:+.3f} NDVI vs earlier years" if val is not None else "no clear observation"
        )
        out.append(
            f'<path class="ndvi-bin-{ndvi_bin(val)}" d="{_path(g, minx, maxy, k)}" '
            f'data-district="{html.escape(r["district"])}" data-value="{"" if val is None else f"{val:.4f}"}" '
            f'data-dekad="{r["dekad_start"].isoformat()}" data-available-on="{r["available_on"].isoformat()}" '
            f'data-source="earthengine:{r["product"]}"><title>{html.escape(label)}</title></path>'
        )
    out.append("</svg>")
    return "\n".join(out) + "\n"


def write_previews(
    ndvi: pl.DataFrame,
    growing: pl.DataFrame,
    districts: pl.DataFrame,
    labels: dict[str, str],
    out_dir: Path,
) -> list[Path]:
    """Latest dekad with data per pulse; Sentinel-2 when present, else MODIS."""
    if ndvi.is_empty() or growing.is_empty():
        return []
    out_dir.mkdir(parents=True, exist_ok=True)
    written = []
    geo = districts.select("district_id", "district", "state", "geometry_wkt")
    for commodity in sorted(growing["commodity"].unique().to_list()):
        ids = growing.filter(
            (pl.col("commodity") == commodity) & pl.col("district_id").is_not_null()
        )["district_id"].to_list()
        sub = ndvi.filter(pl.col("district_id").is_in(ids))
        if sub.is_empty():
            continue
        product = "s2" if sub.filter(pl.col("product") == "s2").height else "modis"
        sub = sub.filter(pl.col("product") == product)
        latest = sub["dekad_start"].max()
        rows = (
            geo.filter(pl.col("district_id").is_in(ids))
            .join(
                sub.filter(pl.col("dekad_start") == latest).select(
                    "district_id", "ndvi_anom", "dekad_start", "available_on", "product"
                ),
                on="district_id",
                how="left",
            )
            .with_columns(
                pl.col("dekad_start").fill_null(latest),
                pl.col("product").fill_null(product),
                pl.col("available_on").fill_null(pl.col("available_on").max()),
            )
        )
        path = out_dir / f"ndvi_anomaly_{commodity}.svg"
        path.write_text(
            render_svg(labels.get(commodity, commodity), rows), encoding="utf-8", newline="\n"
        )
        written.append(path)
    return written
