"""Exercise bulk selection, native jobs and inclusive dates without external providers."""

import asyncio
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from backend.app.api.observatory import get_observatory_store
from backend.app.dependencies.config import settings
from backend.app.main import app
from backend.app.services.observatory_bridge import observatory_bridge
from backend.core.earthengine.service import ee_service
from backend.core.jobs.engine import job_engine
from fastapi.testclient import TestClient

from geoharvest_ai.ops import DataSourceCreate, ObservatoryStore

URL = "/api/v1/observatory/downloads"


def test_batch_native_jobs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    store = ObservatoryStore(tmp_path / "ops.db")
    monkeypatch.setitem(app.dependency_overrides, get_observatory_store, lambda: store)
    monkeypatch.setattr(settings, "downloads_dir", tmp_path / "downloads")
    monkeypatch.setenv("GEOHARVEST_AI_FEED_DIR", str(tmp_path))
    enqueued: list[str] = []
    monkeypatch.setattr(job_engine, "enqueue_observatory_sync", enqueued.append)
    client = TestClient(app)
    for sid in ("snow", "rain"):
        store.create_source(
            DataSourceCreate(
                source_id=sid,
                name=sid,
                asset_id=sid,
                provider="custom",
                variables=["snow_cover_pct"],
                spatial_resolution="elevation_band",
                temporal_cadence="monthly",
                archive_start_date=date(2010, 1, 1),
                extra_params={"monthly_feed": True},
            )
        )
        (tmp_path / f"{sid}.csv").write_text(
            "time,value\n2023-12-01,0\n2024-01-01,1\n2024-02-01,2\n2024-03-01,3\n"
        )
    payload = dict(
        source_ids=["snow", "rain", "snow", "unknown", "cds_era5_land_monthly", "postponed_chirps"],
        date_start="2024-01-01",
        date_end="2024-02-01",
        aoi_id="default_ladakh",
    )
    for changes in ({"source_ids": []}, {"date_start": "2025-01-01"}, {"date_end": "bad"}):
        assert client.post(URL, json=payload | changes).status_code == 422
    assert not enqueued
    result = client.post(URL, json=payload)
    assert result.status_code == 200, result.text
    batch = result.json()
    assert set(batch["errors"]) == {"unknown", "cds_era5_land_monthly", "postponed_chirps"}
    assert [q["source_id"] for q in batch["queued"]] == ["snow", "rain"]
    assert [q["job_id"] for q in batch["queued"]] == enqueued
    for job in batch["queued"]:
        for key in ("date_start", "date_end", "aoi_id"):
            assert job[key] == payload[key]
        asyncio.run(observatory_bridge.run_download_job(job["job_id"], lambda _: None))
        output = Path(job["destination"])
        assert output.read_text().splitlines() == ["time,value", "2024-01-01,1", "2024-02-01,2"]
        assert len((tmp_path / (job["source_id"] + ".csv")).read_text().splitlines()) == 5
    outside = client.post(
        URL,
        json=payload | dict(source_ids=["rain"], date_start="2005-01-01", date_end="2006-01-01"),
    )
    assert "rain" in outside.json()["errors"] and len(enqueued) == 2


def test_earth_engine_includes_last_day(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    async def export(**kwargs: Any) -> dict[str, Any]:
        assert kwargs["date_start"] == "2024-02-29"
        assert kwargs["date_end"] == "2024-03-01"
        assert kwargs["allow_simulation"] is False
        output = tmp_path / "image.tif"
        output.write_bytes(b"fixture")
        return {"local_filepath": str(output)}

    monkeypatch.setattr(ee_service, "export_dataset", export)
    data = dict(
        provider="google_earth_engine",
        asset_id="test",
        date_start="2024-02-29",
        date_end="2024-02-29",
    )
    result = asyncio.run(observatory_bridge.execute_provider_download(data, tmp_path / "image.tif"))
    assert result["bytes_written"] == 7
