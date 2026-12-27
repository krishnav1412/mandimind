"""District NDVI over cropland, per dekad, from Google Earth Engine.

Products (both reduced over ESA WorldCover v200 cropland, class 40, inside each district):

- ``s2``: Sentinel-2 SR Harmonized (``COPERNICUS/S2_SR_HARMONIZED``), cloud-masked with Cloud
  Score+ (``GOOGLE/CLOUD_SCORE_PLUS/V1/S2_HARMONIZED``, ``cs_cdf >= 0.6``), NDVI = (B8-B4)/(B8+B4),
  median of clear observations in the dekad. From 2017.
- ``modis``: MOD13Q1 v6.1 16-day 250 m NDVI (``MODIS/061/MOD13Q1``, scale 1e-4, SummaryQA <= 1),
  from 2001, for the long baseline. A composite is assigned to the dekad holding its period end.

A dekad is days 1-10, 11-20 and 21-end of a month (36 per year). ``available_on`` = period end +
processing lag (``LAG_DAYS``), set conservatively, so joins never use an image before it existed.

Earth Engine needs a registered Cloud project (``MM_EE_PROJECT``) and ``earthengine authenticate``.
Without them ``fetch_year`` raises ``EarthEngineUnavailableError`` and the pipeline carries on.
"""

from __future__ import annotations

import hashlib
import json
from calendar import monthrange
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, date, timedelta
from typing import Any, Literal

import polars as pl

from mandimind.common.logging import get_logger
from mandimind.ingest.raw import Provenance, RawStore

log = get_logger(__name__)

SOURCE = "earthengine"
LICENSE = (
    "Sentinel-2: Copernicus open licence; MODIS MOD13Q1: NASA LP DAAC, no restrictions; "
    "ESA WorldCover: CC BY 4.0"
)
Product = Literal["s2", "modis"]
PRODUCTS: tuple[Product, ...] = ("s2", "modis")
FIRST_YEAR: dict[Product, int] = {"s2": 2017, "modis": 2001}
#: Days from the end of an observation period to when the product is reliably in Earth Engine.
LAG_DAYS: dict[Product, int] = {"s2": 5, "modis": 12}
REDUCE_SCALE_M: dict[Product, int] = {"s2": 100, "modis": 250}
CS_PLUS_THRESHOLD = 0.6
# Districts per interactive Earth Engine request. A year of 10 m Sentinel-2 medians is heavy, so it
# goes one district at a time; MODIS at 250 m is light. Results are merged into one raw file a year.
BATCH_DISTRICTS: dict[Product, int] = {"s2": 1, "modis": 20}
CROPLAND_CLASS = 40


class EarthEngineUnavailableError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True, order=True)
class Dekad:
    year: int
    month: int
    part: int  # 1, 2, 3

    @classmethod
    def of(cls, d: date) -> Dekad:
        return cls(d.year, d.month, 1 if d.day <= 10 else 2 if d.day <= 20 else 3)

    @property
    def start(self) -> date:
        return date(self.year, self.month, 1 + 10 * (self.part - 1))

    @property
    def end(self) -> date:
        if self.part < 3:
            return date(self.year, self.month, 10 * self.part)
        return date(self.year, self.month, monthrange(self.year, self.month)[1])

    @property
    def index(self) -> int:
        """1..36 within the year."""
        return (self.month - 1) * 3 + self.part

    def available_on(self, product: Product) -> date:
        return self.end + timedelta(days=LAG_DAYS[product])


def dekads(year: int) -> Iterator[Dekad]:
    for m in range(1, 13):
        for p in (1, 2, 3):
            yield Dekad(year, m, p)


def districts_hash(geojson: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(geojson, sort_keys=True).encode()).hexdigest()[:12]


def year_key(product: Product, year: int, dhash: str) -> str:
    return f"ndvi/{product}/{year}/{dhash}"


# ------------------------------------------------------------------------------- Earth Engine


def initialise(project: str | None) -> Any:
    if not project:
        raise EarthEngineUnavailableError("MM_EE_PROJECT is not set")
    try:
        import ee  # optional dependency: `uv sync --all-extras`
    except ImportError as exc:
        raise EarthEngineUnavailableError(
            "earthengine-api is not installed (uv sync --all-extras)"
        ) from exc
    try:
        ee.Initialize(project=project)
    except Exception as exc:  # ee raises plain Exception subclasses for auth problems
        raise EarthEngineUnavailableError(f"Earth Engine init failed: {exc}") from exc
    return ee


def _dekad_images(ee: Any, product: Product, year: int, region: Any) -> Any:
    """ImageCollection with one NDVI image per dekad that has data, tagged with dekad props.

    ``region`` limits the source scenes to the districts being computed; without it Earth Engine
    would composite every scene on the planet for the year.
    """
    crop = ee.Image("ESA/WorldCover/v200/2021").select("Map").eq(CROPLAND_CLASS)
    if product == "s2":
        s2 = ee.ImageCollection("COPERNICUS/S2_SR_HARMONIZED")
        cs = ee.ImageCollection("GOOGLE/CLOUD_SCORE_PLUS/V1/S2_HARMONIZED")
        linked = (
            s2.filterBounds(region)
            .filterDate(f"{year}-01-01", f"{year + 1}-01-01")
            .linkCollection(cs, ["cs_cdf"])
        )

        def ndvi(img: Any) -> Any:
            clear = img.select("cs_cdf").gte(CS_PLUS_THRESHOLD)
            # Band maths returns a new image without properties; keep the acquisition time, or the
            # per-dekad date filter below finds nothing.
            return (
                img.normalizedDifference(["B8", "B4"])
                .rename("ndvi")
                .toFloat()
                .updateMask(clear)
                .copyProperties(img, ["system:time_start"])
            )

        coll = linked.map(ndvi)
    else:
        # Composites are assigned to a dekad by when they END, so one that starts in late December
        # of the previous year can belong to this January.
        modis = (
            ee.ImageCollection("MODIS/061/MOD13Q1")
            .filterBounds(region)
            .filterDate(f"{year - 1}-12-15", f"{year + 1}-01-01")
        )

        def ndvi(img: Any) -> Any:
            good = img.select("SummaryQA").lte(1)
            end = ee.Date(img.get("system:time_start")).advance(15, "day")
            return (
                img.select("NDVI")
                .multiply(0.0001)
                .rename("ndvi")
                .toFloat()
                .updateMask(good)
                .set("period_end", end.millis())
            )

        coll = modis.map(ndvi)

    # A fully masked one-band image: merged into every dekad so a dekad with no acquisitions still
    # yields a one-band image (all masked, so it reduces to no value) instead of a zero-band image,
    # which Earth Engine refuses to mask. Such dekads are dropped below by n_images == 0.
    blank = ee.ImageCollection([ee.Image.constant(0).toFloat().rename("ndvi").updateMask(0)])
    images = []
    for dk in dekads(year):
        lo, hi = dk.start.isoformat(), (dk.end + timedelta(days=1)).isoformat()
        if product == "s2":
            sub = coll.filterDate(lo, hi)
        else:
            sub = coll.filter(
                ee.Filter.rangeContains(
                    "period_end", ee.Date(lo).millis(), ee.Date(hi).millis().subtract(1)
                )
            )
        img = (
            sub.merge(blank)
            .median()
            .updateMask(crop)
            .set(
                {
                    "dekad_start": dk.start.isoformat(),
                    "dekad_end": dk.end.isoformat(),
                    "n_images": sub.size(),
                }
            )
        )
        images.append(img)
    return ee.ImageCollection(images).filter(ee.Filter.gt("n_images", 0))


def _reduce(ee: Any, images: Any, districts_fc: Any, product: Product) -> Any:
    reducer = ee.Reducer.mean().combine(ee.Reducer.count(), sharedInputs=True)

    def per_image(img: Any) -> Any:
        stats = img.select("ndvi").reduceRegions(
            collection=districts_fc, reducer=reducer, scale=REDUCE_SCALE_M[product], tileScale=4
        )
        return stats.map(
            lambda f: ee.Feature(
                None,
                {
                    "district_id": f.get("district_id"),
                    "dekad_start": img.get("dekad_start"),
                    "dekad_end": img.get("dekad_end"),
                    "n_images": img.get("n_images"),
                    "ndvi_mean": f.get("mean"),
                    "pixel_count": f.get("count"),
                },
            )
        )

    return images.map(per_image).flatten()


def fetch_year(
    store: RawStore,
    *,
    project: str | None,
    product: Product,
    year: int,
    districts_geojson: dict[str, Any],
) -> Provenance:
    """Compute one product-year for all districts and store Earth Engine's answers as raw JSON.

    Districts go to Earth Engine in batches of ``BATCH_DISTRICTS[product]`` so each request stays
    within the interactive memory and time limits; the answers are merged into one payload.
    """
    ee = initialise(project)
    feats = districts_geojson["features"]
    size = BATCH_DISTRICTS[product]
    merged: list[Any] = []
    for i in range(0, len(feats), size):
        fc = ee.FeatureCollection({"type": "FeatureCollection", "features": feats[i : i + size]})
        result = _reduce(ee, _dekad_images(ee, product, year, fc.geometry()), fc, product).getInfo()
        merged.extend(result.get("features", []))
        log.info("ndvi.batch", product=product, year=year, districts=f"{i + 1}-{i + size}")
    payload = json.dumps({"type": "FeatureCollection", "features": merged}, sort_keys=True).encode()
    return store.put(
        SOURCE,
        year_key(product, year, districts_hash(districts_geojson)),
        payload,
        url=f"earthengine://{product}/{year}",
        license=LICENSE,
        suffix=".json",
        compress=True,
        params={"product": product, "year": year, "project": project, "cs_plus": CS_PLUS_THRESHOLD},
        note="Earth Engine reduceRegions result (computed server-side; see mandimind.ingest.ndvi)",
    )


# ------------------------------------------------------------------------------- parsing

NDVI_COLUMNS: dict[str, pl.DataType] = {
    "district_id": pl.String(),
    "product": pl.String(),
    "dekad_start": pl.Date(),
    "dekad_end": pl.Date(),
    "dekad_index": pl.Int64(),
    "available_on": pl.Date(),
    "ndvi_mean": pl.Float64(),
    "pixel_count": pl.Float64(),
    "n_images": pl.Int64(),
    "retrieved_at": pl.Datetime("us", "UTC"),
}


def parse_year(body: bytes, *, product: Product, prov: Provenance) -> pl.DataFrame:
    """Rows for every dekad that had ended before the result was computed.

    The current year is computed while it is still running, so its last dekads would average only
    the images seen so far. Those rows are dropped rather than stored under the full dekad's name;
    the year is recomputed on later runs until it is final, and the dekad appears then.
    """
    feats = json.loads(body).get("features", [])
    computed_on = prov.retrieved_at.astimezone(UTC).date()
    rows = []
    for f in feats:
        p = f["properties"]
        start = date.fromisoformat(p["dekad_start"])
        if date.fromisoformat(p["dekad_end"]) >= computed_on:
            continue
        dk = Dekad.of(start)
        rows.append(
            {
                "district_id": p["district_id"],
                "product": product,
                "dekad_start": start,
                "dekad_end": date.fromisoformat(p["dekad_end"]),
                "dekad_index": dk.index,
                "available_on": dk.available_on(product),
                "ndvi_mean": p.get("ndvi_mean"),
                "pixel_count": p.get("pixel_count"),
                "n_images": p.get("n_images"),
                "retrieved_at": prov.retrieved_at,
            }
        )
    return pl.DataFrame(rows, schema=NDVI_COLUMNS)


def load_cached(store: RawStore) -> pl.DataFrame:
    frames = []
    for key, prov in store.latest_by_key(SOURCE, "ndvi/").items():
        product: Product = "s2" if key.split("/")[1] == "s2" else "modis"
        frames.append(parse_year(store.read(prov), product=product, prov=prov))
    if not frames:
        return pl.DataFrame(schema=NDVI_COLUMNS)
    # If the district set changed, the newest computation of each dekad wins.
    return (
        pl.concat(frames)
        .sort("retrieved_at")
        .unique(["district_id", "product", "dekad_start"], keep="last")
        .sort("district_id", "product", "dekad_start")
    )
