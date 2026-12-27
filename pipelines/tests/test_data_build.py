from __future__ import annotations

import json
import shutil
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import polars as pl
import pytest
from pydantic import SecretStr

from mandimind.common.config import Settings
from mandimind.ingest import geo, ndvi, policy, weather
from mandimind.ingest.crops import SOURCE as CROPS_SOURCE
from mandimind.ingest.prices import datagovin
from mandimind.ingest.quality import QualityReport
from mandimind.ingest.raw import RawStore
from mandimind.pipelines import data

REPO_CONFIG = Path(__file__).resolve().parents[2] / "config"
T = datetime(2026, 12, 20, tzinfo=UTC)
TODAY = date(2026, 12, 24)


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    cfg = tmp_path / "config"
    shutil.copytree(REPO_CONFIG, cfg)
    (cfg / "mandis.json").unlink(missing_ok=True)
    return Settings(
        _env_file=None,
        data_dir=tmp_path / "data",
        config_dir=cfg,
        datagovin_api_key=SecretStr("synthetic"),
    )


def _square(x: float, y: float, s: float) -> dict[str, Any]:
    return {
        "type": "Polygon",
        "coordinates": [[[x, y], [x + s, y], [x + s, y + s], [x, y + s], [x, y]]],
    }


def seed_synthetic_lake(root: Path) -> None:
    store = RawStore(root / "raw")

    # Prices: Sironj (MP) masur + chana daily for 2024 in the old naming era, then 2026 in the new one.
    def page(rows: list[dict[str, Any]]) -> bytes:
        return json.dumps(
            {"status": "ok", "total": len(rows), "count": len(rows), "records": rows}
        ).encode()

    for code, name_old, name_new in (
        (63, "Lentil (Masur)(Whole)", "Lentil(Masur)(Whole)"),
        (6, "Bengal Gram(Gram)(Whole)", "Bengal Gram(Gram)(Whole)"),
    ):
        for month, market, cname in (
            (datagovin.Month(2024, 1), "Sironj", name_old),
            (datagovin.Month(2026, 11), "Sironj APMC", name_new),
        ):
            rows = []
            d = month.first
            while d <= month.last:
                if code != 63 or d.day not in (5, 6):  # masur misses 2 days the market traded chana
                    rows.append(
                        {
                            "Arrival_Date": d.strftime("%d/%m/%Y"),
                            "Commodity": cname,
                            "Commodity_Code": str(code),
                            "District": "Vidisha",
                            "Grade": "FAQ",
                            "Market": market,
                            "Min_Price": "5000",
                            "Max_Price": "6000",
                            "Modal_Price": str(5500 + d.day),
                            "State": "Madhya Pradesh",
                            "Variety": "Other",
                        }
                    )
                d += timedelta(days=1)
            rows.append({**rows[0], "Modal_Price": "0"})  # unusable row -> quarantine
            p = store.put(
                datagovin.SOURCE,
                f"{datagovin.month_key(code, month)}/01-31",
                page(rows),
                url=datagovin.API,
                license="L",
                suffix=".json",
                compress=True,
                retrieved_at=T,
            )
            batch = {
                "pages": [{"window": [], "rows": len(rows), "sha256": p.sha256, "path": p.path}],
                "rows": len(rows),
            }
            store.put(
                datagovin.SOURCE,
                f"{datagovin.month_key(code, month)}/_batch",
                json.dumps(batch).encode(),
                url=datagovin.API,
                license="L",
                suffix=".json",
                retrieved_at=T,
            )

    # Boundaries: one state, two districts.
    adm1 = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "properties": {"shapeName": "Madhya Pradesh"},
                "geometry": _square(76, 22, 4),
            }
        ],
    }
    adm2 = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "properties": {"shapeName": "Vidisha", "shapeID": "IND-ADM2-V"},
                "geometry": _square(77, 23, 1),
            },
            {
                "type": "Feature",
                "properties": {"shapeName": "Sagar", "shapeID": "IND-ADM2-S"},
                "geometry": _square(78, 23, 1),
            },
        ],
    }
    store.put(
        geo.SOURCE,
        "IND/ADM1/geojson",
        json.dumps(adm1).encode(),
        url="synthetic",
        license="CC BY 2.5 IN",
        suffix=".geojson",
        compress=True,
        retrieved_at=T,
    )
    store.put(
        geo.SOURCE,
        "IND/ADM2/geojson",
        json.dumps(adm2).encode(),
        url="synthetic",
        license="ODbL 1.0",
        suffix=".geojson",
        compress=True,
        retrieved_at=T,
    )

    # Crop statistics: masur grown in Vidisha and Sagar (DES spells names in capitals).
    recs = [
        {
            "state_name": "Madhya Pradesh",
            "district_name": d,
            "crop_year": y,
            "season": "Rabi     ",
            "crop": "Masoor",
            "area_": a,
            "production_": a,
        }
        for y in range(2010, 2015)
        for d, a in (("VIDISHA", 9000), ("SAGAR", 7000), ("UNKNOWNPUR", 10))
    ]
    p = store.put(
        CROPS_SOURCE,
        "cropstats/Masoor/o000000",
        page(recs),
        url="synthetic",
        license="L",
        suffix=".json",
        compress=True,
        retrieved_at=T,
    )
    store.put(
        CROPS_SOURCE,
        "cropstats/Masoor/_batch",
        json.dumps({"pages": [{"path": p.path, "rows": len(recs)}]}).encode(),
        url="synthetic",
        license="L",
        suffix=".json",
        retrieved_at=T,
    )

    # Weather: Vidisha 2019-2025, constant climate.
    for y in range(2019, 2026):
        days = [
            date(y, 1, 1) + timedelta(days=i)
            for i in range((date(y, 12, 31) - date(y, 1, 1)).days + 1)
        ]
        body = {
            "daily": {
                "time": [d.isoformat() for d in days],
                "precipitation_sum": [1.0] * len(days),
                "temperature_2m_max": [32.0] * len(days),
                "temperature_2m_min": [18.0] * len(days),
                "soil_moisture_0_to_7cm_mean": [0.2] * len(days),
            }
        }
        store.put(
            weather.SOURCE,
            weather.year_key("IND-ADM2-V", y),
            json.dumps(body).encode(),
            url=weather.API,
            license="L",
            suffix=".json",
            compress=True,
            retrieved_at=T,
        )

    # NDVI: MODIS for both districts 2020-2025.
    for y in range(2020, 2026):
        feats = [
            {
                "type": "Feature",
                "geometry": None,
                "properties": {
                    "district_id": did,
                    "dekad_start": dk.start.isoformat(),
                    "dekad_end": dk.end.isoformat(),
                    "ndvi_mean": 0.4 + (0.1 if (y == 2025 and did == "IND-ADM2-V") else 0.0),
                    "pixel_count": 100.0,
                    "n_images": 1,
                },
            }
            for did in ("IND-ADM2-V", "IND-ADM2-S")
            for dk in ndvi.dekads(y)
        ]
        store.put(
            ndvi.SOURCE,
            ndvi.year_key("modis", y, "synthetic"),
            json.dumps({"features": feats}).encode(),
            url="earthengine://modis",
            license="L",
            suffix=".json",
            compress=True,
            retrieved_at=T,
        )

    # News metadata.
    store.put(
        policy.GDELT,
        "doc/2026-11",
        json.dumps(
            {
                "articles": [
                    {
                        "url": "https://news.example/tur",
                        "title": "Stock limit on tur",
                        "seendate": "20261110T000000Z",
                        "domain": "news.example",
                        "language": "English",
                    }
                ]
            }
        ).encode(),
        url=policy.GDELT_API,
        license="L",
        suffix=".json",
        compress=True,
        retrieved_at=T,
    )


def test_build_from_cached_raw_produces_every_table(settings: Settings) -> None:
    seed_synthetic_lake(settings.data_dir)
    summary = data.build(settings, today=TODAY)
    lake = data.Lake(settings.data_dir)

    prices = pl.read_parquet(lake.out("prices_daily"))
    assert set(prices["commodity"].unique()) == {"masur", "chana"}
    assert prices["market_id"].unique().to_list() == [
        "madhya-pradesh.vidisha.sironj"
    ]  # both eras, one market
    filled = prices.filter(pl.col("imputed"))
    assert filled.height == 2 * 2  # masur on the 5th and 6th, in both months
    assert set(filled["commodity"]) == {"masur"}
    markets = pl.read_parquet(lake.out("markets"))
    assert markets["district_id"].to_list() == ["IND-ADM2-V"]

    growing = pl.read_parquet(lake.out("growing_districts"))
    assert growing["district_id"].to_list() == [
        "IND-ADM2-V",
        "IND-ADM2-S",
        None,
    ]  # min 3; last unmatched
    assert growing["dominant_season"].unique().to_list() == ["Rabi"]

    wx = pl.read_parquet(lake.out("weather_daily"))
    assert (wx["available_on"] > wx["date"]).all()
    nd = pl.read_parquet(lake.out("ndvi_dekad"))
    v2025 = nd.filter(
        (pl.col("district_id") == "IND-ADM2-V") & (pl.col("dekad_start").dt.year() == 2025)
    )
    assert v2025["ndvi_anom"].to_list() == pytest.approx([0.1] * 36)
    assert (lake.processed / "previews" / "ndvi_anomaly_masur.svg").exists()
    assert pl.read_parquet(lake.out("policy_documents")).height == 1
    assert summary.tables["prices_daily"] == prices.height

    report = QualityReport.model_validate_json(
        (lake.quality_dir / "quality_report.json").read_text()
    )
    assert report.prices.quarantined == {"no_modal_price": 4}
    assert {u.district for u in report.unmatched_districts} == {"UNKNOWNPUR"}
    src = {s.source: s for s in report.sources}
    assert src["data.gov.in"].last_date == date(2026, 11, 30)
    assert (src["data.gov.in"].status, src["data.gov.in"].days_since_last_date) == ("stale", 24)
    assert (
        src["earthengine"].status == "stale"
    )  # data present (no project needed to build), but old
    assert src["agmarknet-manual"].status == "empty"
    assert report.coverage.months[0] == "2024-01"


def test_selection_then_locations_include_mandi_and_growing_districts(settings: Settings) -> None:
    seed_synthetic_lake(settings.data_dir)
    data.build(settings, today=TODAY)
    assert not (settings.config_dir / "mandis.json").exists()  # build never selects on its own
    path = data.select_mandis(settings)
    doc = json.loads(path.read_text())
    assert doc["selection_version"] == 1
    # The synthetic market has a two-year hole, so no series is eligible: nothing to forecast yet.
    assert doc["forecast_series"] == []
    assert (settings.config_dir.parent / "docs" / "data" / "mandi-selection.md").exists()
    data.build(settings, today=TODAY)
    locs = pl.read_parquet(data.Lake(settings.data_dir).out("weather_locations"))
    assert set(locs["location_id"]) >= {"IND-ADM2-V", "IND-ADM2-S"}


def test_build_is_honest_on_an_empty_lake(tmp_path: Path) -> None:
    cfg = tmp_path / "config"
    shutil.copytree(REPO_CONFIG, cfg)
    s = Settings(_env_file=None, data_dir=tmp_path / "data", config_dir=cfg)
    data.build(s, today=TODAY)
    report = QualityReport.model_validate_json(
        (tmp_path / "data/processed/quality/quality_report.json").read_text()
    )
    status = {x.source: x.status for x in report.sources}
    assert status["data.gov.in"] == "not_configured"
    assert status["earthengine"] == "not_configured"
    assert report.prices.rows == 0
    assert report.coverage.markets == []
