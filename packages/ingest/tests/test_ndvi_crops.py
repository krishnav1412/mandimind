from __future__ import annotations

import itertools
import json
from datetime import UTC, date, datetime
from pathlib import Path

import polars as pl
import pytest

from mandimind.ingest import ndvi
from mandimind.ingest.crops import GrowingConfig, growing_districts
from mandimind.ingest.raw import RawStore

CONFIG = Path(__file__).resolve().parents[3] / "config"


@pytest.mark.parametrize(
    ("d", "part", "start", "end", "index"),
    [
        (date(2024, 2, 5), 1, date(2024, 2, 1), date(2024, 2, 10), 4),
        (date(2024, 2, 20), 2, date(2024, 2, 11), date(2024, 2, 20), 5),
        (date(2024, 2, 29), 3, date(2024, 2, 21), date(2024, 2, 29), 6),  # leap February
        (date(2023, 12, 31), 3, date(2023, 12, 21), date(2023, 12, 31), 36),
    ],
)
def test_dekads(d: date, part: int, start: date, end: date, index: int) -> None:
    dk = ndvi.Dekad.of(d)
    assert (dk.part, dk.start, dk.end, dk.index) == (part, start, end, index)


def test_every_year_has_36_contiguous_dekads() -> None:
    ds = list(ndvi.dekads(2024))
    assert len(ds) == 36
    assert ds[0].start == date(2024, 1, 1)
    assert ds[-1].end == date(2024, 12, 31)
    assert all((b.start - a.end).days == 1 for a, b in itertools.pairwise(ds))


def test_available_on_adds_the_product_lag() -> None:
    dk = ndvi.Dekad(2024, 7, 1)
    assert dk.available_on("s2") == date(2024, 7, 15)
    assert dk.available_on("modis") == date(2024, 7, 22)


def test_earth_engine_is_optional() -> None:
    with pytest.raises(ndvi.EarthEngineUnavailableError, match="MM_EE_PROJECT"):
        ndvi.initialise(None)


def test_parse_cached_earth_engine_result(tmp_path: Path) -> None:
    synthetic_result = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "geometry": None,
                "properties": {
                    "district_id": "IND-ADM2-1",
                    "dekad_start": "2024-07-01",
                    "dekad_end": "2024-07-10",
                    "ndvi_mean": 0.41,
                    "pixel_count": 1200.0,
                    "n_images": 3,
                },
            },
            {
                "type": "Feature",
                "geometry": None,
                "properties": {
                    "district_id": "IND-ADM2-1",
                    "dekad_start": "2024-07-11",
                    "dekad_end": "2024-07-20",
                    "ndvi_mean": None,
                    "pixel_count": 0.0,
                    "n_images": 1,
                },
            },
        ],
    }
    store = RawStore(tmp_path)
    store.put(
        ndvi.SOURCE,
        ndvi.year_key("s2", 2024, "abc"),
        json.dumps(synthetic_result).encode(),
        url="earthengine://s2/2024",
        license="L",
        suffix=".json",
        compress=True,
        retrieved_at=datetime(2026, 1, 1, tzinfo=UTC),
    )
    df = ndvi.load_cached(store)
    assert df.height == 2
    assert df["available_on"].to_list() == [date(2024, 7, 15), date(2024, 7, 25)]
    assert df["dekad_index"].to_list() == [19, 20]
    assert df["ndvi_mean"].to_list() == [0.41, None]


def test_dekads_unfinished_when_computed_are_not_stored(tmp_path: Path) -> None:
    """A year computed on 27 Dec holds a 21-31 Dec dekad built from six days of images."""
    feats = [
        {
            "type": "Feature",
            "geometry": None,
            "properties": {
                "district_id": "IND-ADM2-1",
                "dekad_start": start,
                "dekad_end": end,
                "ndvi_mean": 0.3,
                "pixel_count": 10.0,
                "n_images": 1,
            },
        }
        for start, end in (("2026-12-11", "2026-12-20"), ("2026-12-21", "2026-12-31"))
    ]
    store = RawStore(tmp_path)
    store.put(
        ndvi.SOURCE,
        ndvi.year_key("s2", 2026, "abc"),
        json.dumps({"type": "FeatureCollection", "features": feats}).encode(),
        url="earthengine://s2/2026",
        license="L",
        suffix=".json",
        retrieved_at=datetime(2026, 12, 27, 11, 0, tzinfo=UTC),
    )
    assert ndvi.load_cached(store)["dekad_end"].to_list() == [date(2026, 12, 20)]


# ---------------------------------------------------------------- growing districts


def synthetic_crop_stats() -> pl.DataFrame:
    rows = []
    areas = {"A": 5000.0, "B": 3000.0, "C": 1000.0, "D": 600.0, "E": 400.0}
    for year in range(2008, 2015):
        for district, area in areas.items():
            rows.append(
                {
                    "commodity": "chana",
                    "state": "MP",
                    "district": district,
                    "crop_year": year,
                    "season": "Rabi",
                    "area_ha": area,
                }
            )
            rows.append(
                {
                    "commodity": "chana",
                    "state": "MP",
                    "district": district,
                    "crop_year": year,
                    "season": "Kharif",
                    "area_ha": area / 100,
                }
            )
    rows.append(
        {
            "commodity": "chana",
            "state": "MP",
            "district": "Z",
            "crop_year": 2005,
            "season": "Rabi",
            "area_ha": 99999.0,
        }
    )  # too old
    return pl.DataFrame(rows)


def test_growing_districts_cover_target_share_within_bounds() -> None:
    cfg = GrowingConfig(recent_years=5, area_share=0.5, min_districts=1, max_districts=8)
    out = growing_districts(synthetic_crop_stats(), cfg)
    assert out["district"].to_list() == ["A"]  # A alone is 50% of area
    assert out["dominant_season"].to_list() == ["Rabi"]
    assert out["years"].to_list() == ["2010-2014"]


def test_growing_districts_respect_min_and_max() -> None:
    stats = synthetic_crop_stats()
    out_min = growing_districts(stats, GrowingConfig(5, 0.5, 3, 8))
    assert out_min["district"].to_list() == ["A", "B", "C"]
    out_max = growing_districts(stats, GrowingConfig(5, 0.99, 1, 2))
    assert out_max["district"].to_list() == ["A", "B"]


def test_seasons_config_loads() -> None:
    cfg = GrowingConfig.load(CONFIG)
    assert cfg.min_districts <= cfg.max_districts
