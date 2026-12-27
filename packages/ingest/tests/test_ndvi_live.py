"""Live Earth Engine test. Opt-in: set MM_TEST_EE=1 (and MM_EE_PROJECT, after `earthengine
authenticate`). Unit tests cannot catch mistakes in the server-side image graph: this one runs the
real graph for two small cropland boxes near Vidisha (Madhya Pradesh) for one year.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from mandimind.common.config import Settings
from mandimind.ingest import ndvi
from mandimind.ingest.raw import RawStore

pytestmark = pytest.mark.skipif(
    os.environ.get("MM_TEST_EE") != "1", reason="live Earth Engine test; set MM_TEST_EE=1"
)


def _box(lon: float, lat: float, d: float = 0.05) -> list[list[list[float]]]:
    return [[[lon, lat], [lon + d, lat], [lon + d, lat + d], [lon, lat + d], [lon, lat]]]


AREAS = {
    "type": "FeatureCollection",
    "features": [
        {
            "type": "Feature",
            "geometry": {"type": "Polygon", "coordinates": _box(77.70, 23.60)},
            "properties": {"district_id": "box-a"},
        },
        {
            "type": "Feature",
            "geometry": {"type": "Polygon", "coordinates": _box(77.85, 23.75)},
            "properties": {"district_id": "box-b"},
        },
    ],
}


@pytest.mark.parametrize("product", ndvi.PRODUCTS)
def test_a_real_year_comes_back_for_every_area(
    product: ndvi.Product, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = Settings().ee_project
    monkeypatch.setitem(ndvi.BATCH_DISTRICTS, product, 1)  # exercise the batch merge too
    store = RawStore(tmp_path)
    prov = ndvi.fetch_year(
        store, project=project, product=product, year=2024, districts_geojson=AREAS
    )
    df = ndvi.parse_year(store.read(prov), product=product, prov=prov)
    assert set(df["district_id"]) == {"box-a", "box-b"}
    per_area = df.group_by("district_id").len()["len"].to_list()
    # MODIS is a 16-day composite (~23 dekads have one); Sentinel-2 revisits every ~5 days.
    assert min(per_area) >= (20 if product == "modis" else 30)
    values = df["ndvi_mean"].drop_nulls()
    assert values.len() > 0
    assert values.min() >= -1.0  # type: ignore[operator]
    assert values.max() <= 1.0  # type: ignore[operator]
    # A cropped district has a seasonal cycle: the greenest dekad is well above the barest.
    assert values.max() - values.min() > 0.2  # type: ignore[operator]
