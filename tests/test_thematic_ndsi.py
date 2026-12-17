import io
import json
from pathlib import Path
import uuid
from zipfile import ZipFile

import geopandas as gpd
import numpy as np
from PIL import Image
import pytest
import rasterio
from rasterio.transform import from_bounds
from shapely.geometry import box

from backend.ai.models import ThematicMap
from backend.ai.services.map_intent import (
    catalog_reply,
    extract_prompt_date_range,
    requested_spectral_index,
    requests_intelligence_wms,
    requests_ndsi,
)
from backend.ai.services.project_context import build_project_context
from backend.app.dependencies.database import SessionLocal
from backend.app.models.models import Job, JobStatus, ProcessingTask
from backend.core.processing.workflows import jobs as workflow_jobs
from backend.core.processing.workflows import ndsi as spectral_wf


def test_map_intent_ndsi_and_catalog(tmp_path):
    assert requests_ndsi("create ndsi")
    assert requests_ndsi("can you calculate NDSI for Ladakh?")
    assert requests_ndsi("create snow cover map")
    assert not requests_ndsi("what is ndsi?")
    assert not requests_ndsi("write python code to calculate ndsi")

    downloads = tmp_path / "downloads"
    scene_dir = downloads / "Ladakh_Cryo_S2" / "sentinel-2-l2a" / "2026" / "11"
    scene_dir.mkdir(parents=True)
    (scene_dir / "S2A_sample.tif").write_bytes(b"0" * 4096)

    aoi_dir = tmp_path / "aois"
    aoi_dir.mkdir()
    with SessionLocal() as db:
        ctx = build_project_context(db, aoi_dir, downloads_dir=downloads)

    assert "1 file(s)" in ctx
    assert "Ladakh_Cryo_S2/sentinel-2-l2a" in ctx
    assert "S2A_sample.tif" in ctx
    assert str(tmp_path) not in ctx  # never expose absolute paths

    reply = catalog_reply("show me a data cataloge and details about downloaded data", ctx)
    assert reply is not None
    assert "Ladakh_Cryo_S2/sentinel-2-l2a" in reply
    assert "S2A_sample.tif" in reply


def test_shapefile_zip_upload_aoi(client, tmp_path):
    shp_dir = tmp_path / "shp"
    shp_dir.mkdir()
    gdf = gpd.GeoDataFrame({"name": ["Leh"]}, geometry=[box(77.4, 34.1, 77.6, 34.25)], crs="EPSG:4326")
    gdf.to_file(shp_dir / "leh_aoi.shp")

    buf = io.BytesIO()
    with ZipFile(buf, "w") as zf:
        for p in shp_dir.iterdir():
            zf.write(p, arcname=p.name)
    buf.seek(0)

    resp = client.post("/api/aoi/upload", files={"file": ("leh_aoi.zip", buf.getvalue(), "application/zip")})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["valid"] is True
    assert body["normalized_geometry"]["type"] in ("Polygon", "MultiPolygon")
    assert body["area_km2"] > 100


def test_chat_ndsi_creates_thematic_map_and_per_time_legends(client, tmp_path, monkeypatch):
    monkeypatch.setattr(workflow_jobs, "workflow_root", lambda: tmp_path)

    # 1. Ask GeoHarvest AI to create NDSI via SSE stream
    resp = client.post("/api/ai/chat/stream", json={"prompt": "create ndsi", "provider": "ollama"})
    assert resp.status_code == 200
    body = resp.text
    assert "event: done" in body
    done_payload = None
    for block in body.split("\n\n"):
        if "event: done" in block:
            for line in block.splitlines():
                if line.startswith("data:"):
                    done_payload = json.loads(line[5:].strip())
    assert done_payload and done_payload.get("map_id")
    map_id = done_payload["map_id"]
    conv_id = done_payload["conversation_id"]

    # Conversation detail preserves map_id on assistant message
    conv_resp = client.get(f"/api/ai/conversations/{conv_id}")
    assert conv_resp.status_code == 200
    msgs = conv_resp.json()["messages"]
    assert any(m.get("map_id") == map_id for m in msgs)

    # 2. Fetch edit & shared states in DRAFT mode (shareable at any point!)
    edit_res = client.get(f"/api/thematic-maps/edit/{map_id}")
    assert edit_res.status_code == 200
    state = edit_res.json()
    share_id = state["share_id"]
    assert state["status"] == "DRAFT"

    shared_res = client.get(f"/api/thematic-maps/shared/{share_id}")
    assert shared_res.status_code == 200
    assert shared_res.json()["status"] == "DRAFT"

    # 3. Set AOI and date range
    geom = {
        "type": "Polygon",
        "coordinates": [[[77.4, 34.1], [77.6, 34.1], [77.6, 34.25], [77.4, 34.25], [77.4, 34.1]]],
    }
    sel_res = client.put(
        f"/api/thematic-maps/edit/{map_id}/selection",
        json={"geometry": geom, "start_date": "2026-11-20", "end_date": "2026-12-05"},
    )
    assert sel_res.status_code == 200
    assert sel_res.json()["start_date"] == "2026-11-20"
    assert sel_res.json()["geometry"] is not None

    # 4. Seed two synthetic daily NDSI COGs (two acquisition dates) to test per-time legends, tile rendering & GeoTIFF export
    key = f"testndsi_{uuid.uuid4().hex[:8]}"
    out_dir = tmp_path / key
    out_dir.mkdir(parents=True)
    transform = from_bounds(77.4, 34.1, 77.6, 34.25, 32, 32)
    arr = np.linspace(-0.8, 0.9, 32 * 32, dtype=np.float32).reshape(32, 32)
    outputs = []
    for day in ("2026-11-26", "2026-12-01"):
        fname = f"ndsi_{day}.tif"
        with rasterio.open(
            out_dir / fname,
            "w",
            driver="GTiff",
            width=32,
            height=32,
            count=1,
            crs="EPSG:4326",
            transform=transform,
            dtype="float32",
            nodata=np.nan,
        ) as dst:
            dst.write(arr, 1)
        outputs.append(
            {
                "id": f"ndsi_{day}",
                "kind": "raster",
                "filename": fname,
                "date": day,
                "scenes": [f"S2A_{day}"],
                "bands": [{"index": 1, "name": "NDSI", "unit": "1", "date": day, "min": -0.8, "max": 0.9}],
            }
        )

    manifest = {
        "key": key,
        "grid": {"bounds": [77.4, 34.1, 77.6, 34.25], "resolution_m": 20.0},
        "outputs": outputs,
        "total_dates": 2,
        "processed_dates": 2,
    }
    with SessionLocal() as db:
        job = Job(id=f"raster_{key}", type=workflow_jobs.WORKFLOW_JOB, status=JobStatus.COMPLETED, progress=100.0)
        task = ProcessingTask(id=job.id, job=job, task_type="ndsi", parameters={}, checkpoint={"manifest": manifest}, status="completed")
        db.add(task)
        db.flush()
        tm = db.get(ThematicMap, map_id)
        tm.job_id = job.id
        db.commit()

    # 5. Edit legend for 2026-12-01 ONLY with custom 4-color ramp; 2026-11-26 keeps default!
    leg_res = client.put(
        f"/api/thematic-maps/edit/{map_id}/legend?day=2026-12-01",
        json={"title": "Dec Snow Cover", "low": -0.5, "high": 0.9, "colors": ["#112233", "#22aa88", "#ffcc00", "#ffffff"]},
    )
    assert leg_res.status_code == 200
    legends = leg_res.json()["legends"]
    assert legends["2026-12-01"]["title"] == "Dec Snow Cover"
    assert legends["2026-12-01"]["colors"] == ["#112233", "#22aa88", "#ffcc00", "#ffffff"]
    assert "2026-11-26" not in legends

    # Fetch tile for both dates (zoom 10 covering 77.5E, 34.175N -> x=732, y=408)
    t_nov = client.get(f"/api/thematic-maps/shared/{share_id}/tiles/2026-11-26/10/732/408.png")
    t_dec = client.get(f"/api/thematic-maps/shared/{share_id}/tiles/2026-12-01/10/732/408.png")
    assert t_nov.status_code == 200 and t_dec.status_code == 200
    assert t_nov.content != t_dec.content  # different per-date legends produce different rendered tiles!
    img_dec = Image.open(io.BytesIO(t_dec.content))
    assert img_dec.size == (256, 256)

    # Export GeoTIFF for 2026-12-01
    exp = client.get(f"/api/thematic-maps/shared/{share_id}/export/2026-12-01.tif")
    assert exp.status_code == 200
    assert "tiff" in exp.headers["content-type"]

    # Reset 2026-12-01 date legend back to default
    del_res = client.delete(f"/api/thematic-maps/edit/{map_id}/legend?day=2026-12-01")
    assert del_res.status_code == 200
    assert "2026-12-01" not in del_res.json()["legends"]


def test_multi_index_intent_and_prompt_date_extraction():
    assert requested_spectral_index("calculate NDVI vegetation map") == "ndvi"
    assert requested_spectral_index("generate NDWI surface water map") == "ndwi"
    assert requested_spectral_index("build burn severity map for Himachal") == "nbr"
    assert requested_spectral_index("create NDBI urban footprint map") == "ndbi"
    assert requested_spectral_index("compute canopy moisture index map") == "ndmi"
    assert requested_spectral_index("calculate EVI enhanced vegetation index") == "evi"
    assert requested_spectral_index("create ndsi") == "ndsi"

    # Explanations and code snippets must never trigger thematic map creation
    assert requested_spectral_index("what is ndvi?") is None
    assert requested_spectral_index("write python code to calculate ndwi") is None
    assert requested_spectral_index("how much snowfall will happen on 2026-12-15 in Ladakh?") is None
    assert requests_intelligence_wms("how much snowfall will happen on 2026-12-15 in Ladakh?")

    # Date extraction
    assert extract_prompt_date_range("calculate NDVI from 2026-06-01 to 2026-06-30") == ("2026-06-01", "2026-06-30")
    assert extract_prompt_date_range("create NDWI map for June 2026") == ("2026-06-01", "2026-06-30")
    assert extract_prompt_date_range("compute NBR for 2026-08") == ("2026-08-01", "2026-08-31")
    assert extract_prompt_date_range("create ndsi") == (None, None)


@pytest.mark.asyncio
async def test_discover_auto_budgets_over_256_scenes_across_modes(monkeypatch):
    """Selecting >256 scenes must auto-budget instead of crashing with the 256-scene error."""
    captured_payloads = []
    # Build 360 synthetic Sentinel-2 features: 45 distinct dates x 8 MGRS tiles each
    features = []
    from datetime import date, timedelta

    base_day = date(2026, 4, 1)
    for d_idx in range(45):
        day_str = (base_day + timedelta(days=d_idx)).isoformat()
        for t_idx in range(8):
            fid = f"S2A_T43S{chr(65 + t_idx)}T_{day_str.replace('-', '')}_0_L2A"
            asset_base = f"https://e84-earth-search-sentinel-data.s3.us-west-2.amazonaws.com/sentinel-s2-l2a-cogs/{fid}"
            assets = {
                band: {
                    "href": f"{asset_base}/{band}.tif",
                    "raster:bands": [{"nodata": 0, "scale": 0.0001, "offset": -0.1}],
                }
                for band in ("blue", "green", "red", "nir", "swir16", "swir22", "scl")
            }
            features.append(
                {
                    "id": fid,
                    "properties": {
                        "datetime": f"{day_str}T05:30:00Z",
                        "eo:cloud_cover": float((d_idx * 7 + t_idx * 9) % 75),
                        "grid:code": f"MGRS-43S{chr(65 + t_idx)}T",
                    },
                    "assets": assets,
                }
            )

    async def fake_search_pages(client, url, payload, headers):
        captured_payloads.append(payload)
        return features

    monkeypatch.setattr(spectral_wf, "search_pages", fake_search_pages)

    geom = {
        "type": "Polygon",
        "coordinates": [[[76.0, 33.0], [78.5, 33.0], [78.5, 35.0], [76.0, 35.0], [76.0, 33.0]]],
    }

    # Daily mode
    groups_daily, labels_daily, summary_daily = await spectral_wf.discover_scenes(
        {
            "geometry": geom,
            "start_date": "2026-04-01",
            "end_date": "2026-05-20",
            "index_type": "ndvi",
            "composite_mode": "daily",
            "max_cloud_cover": 75.0,
        }
    )
    assert captured_payloads[-1]["query"] == {"eo:cloud_cover": {"lte": 75.0}}
    assert 1 <= len(groups_daily) <= spectral_wf.MAX_RENDERED_DATES
    assert sum(len(v) for v in groups_daily.values()) <= spectral_wf.MAX_SCENES
    assert "Auto-selected" in summary_daily
    assert len(labels_daily) == len(groups_daily)

    # Monthly mode
    groups_monthly, labels_monthly, summary_monthly = await spectral_wf.discover_scenes(
        {
            "geometry": geom,
            "start_date": "2026-04-01",
            "end_date": "2026-05-20",
            "index_type": "ndwi",
            "composite_mode": "monthly",
            "max_cloud_cover": 80.0,
        }
    )
    assert set(groups_monthly.keys()) == {"2026-04-01", "2026-05-01"}
    assert labels_monthly["2026-04-01"] == "2026-04 (Monthly)"
    assert sum(len(v) for v in groups_monthly.values()) <= spectral_wf.MAX_SCENES
    assert "Auto-selected" in summary_monthly

    # Single clear-sky composite mode
    groups_comp, labels_comp, summary_comp = await spectral_wf.discover_scenes(
        {
            "geometry": geom,
            "start_date": "2026-04-01",
            "end_date": "2026-05-20",
            "index_type": "evi",
            "composite_mode": "composite",
            "max_cloud_cover": 80.0,
        }
    )
    assert list(groups_comp.keys()) == ["2026-05-20"]
    assert "(Composite)" in labels_comp["2026-05-20"]
    assert len(groups_comp["2026-05-20"]) <= spectral_wf.MAX_SCENES
    assert "composite" in summary_comp.lower()


def test_render_day_computes_all_spectral_indices_and_samples_points(tmp_path, monkeypatch):
    geom = {
        "type": "Polygon",
        "coordinates": [[[77.4, 34.1], [77.6, 34.1], [77.6, 34.25], [77.4, 34.25], [77.4, 34.1]]],
    }
    grid = {
        "width": 16,
        "height": 16,
        "crs": "EPSG:4326",
        "bounds": [77.4, 34.1, 77.6, 34.25],
        "resolution_m": 20.0,
        "transform": list(from_bounds(77.4, 34.1, 77.6, 34.25, 16, 16))[:6],
        "resampling": "nearest",
    }

    synthetic_bands = {
        "scl": np.full((16, 16), 4.0, dtype="float32"),  # clear vegetation
        "blue": np.full((16, 16), 0.05, dtype="float32"),
        "green": np.full((16, 16), 0.12, dtype="float32"),
        "red": np.full((16, 16), 0.08, dtype="float32"),
        "nir": np.full((16, 16), 0.52, dtype="float32"),
        "swir16": np.full((16, 16), 0.18, dtype="float32"),
        "swir22": np.full((16, 16), 0.10, dtype="float32"),
    }

    def fake_read_band(asset, _grid):
        return synthetic_bands[asset["band_name"]]

    monkeypatch.setattr(spectral_wf, "read_band", fake_read_band)
    scene = {
        "id": "S2A_SYNTH_20260615",
        "cloud": 5.0,
        "assets": {b: {"band_name": b} for b in synthetic_bands},
    }

    expected = {
        "ndvi": (0.52 - 0.08) / (0.52 + 0.08),
        "ndwi": (0.12 - 0.52) / (0.12 + 0.52),
        "nbr": (0.52 - 0.10) / (0.52 + 0.10),
        "ndbi": (0.18 - 0.52) / (0.18 + 0.52),
        "ndmi": (0.52 - 0.18) / (0.52 + 0.18),
        "evi": 2.5 * (0.52 - 0.08) / (0.52 + 6.0 * 0.08 - 7.5 * 0.05 + 1.0),
    }

    for idx_type, exp_val in expected.items():
        out = spectral_wf.render_day(tmp_path / idx_type, "2026-06-15", [scene], geom, grid, index_type=idx_type)
        assert out is not None
        assert out["index_type"] == idx_type
        assert out["bands"][0]["name"] == idx_type.upper()
        assert abs(out["bands"][0]["mean"] - exp_val) < 1e-4

        pt = spectral_wf.sample_point(tmp_path / idx_type / out["filename"], 77.5, 34.175, index_type=idx_type)
        assert pt["valid"] is True
        assert abs(pt["value"] - exp_val) < 1e-3
        assert pt["code"] == idx_type.upper()
        assert isinstance(pt["interpretation"], str) and len(pt["interpretation"]) > 0

        outside = spectral_wf.sample_point(tmp_path / idx_type / out["filename"], 70.0, 20.0, index_type=idx_type)
        assert outside["valid"] is False
        assert outside["value"] is None


def test_thematic_map_create_switch_index_chat_dates_and_point_endpoint(client, tmp_path, monkeypatch):
    monkeypatch.setattr(workflow_jobs, "workflow_root", lambda: tmp_path)

    # 1. Chat with NDVI + inline date range creates pre-filled NDVI thematic map
    resp = client.post(
        "/api/ai/chat/stream",
        json={"prompt": "Calculate NDVI vegetation map from 2026-06-01 to 2026-06-30", "provider": "ollama"},
    )
    assert resp.status_code == 200
    done_payload = None
    for block in resp.text.split("\n\n"):
        if "event: done" in block:
            for line in block.splitlines():
                if line.startswith("data:"):
                    done_payload = json.loads(line[5:].strip())
    assert done_payload and done_payload["map_id"]
    assert done_payload["map_index_type"] == "ndvi"

    edit_state = client.get(f"/api/thematic-maps/edit/{done_payload['map_id']}").json()
    assert edit_state["index_type"] == "ndvi"
    assert edit_state["index_spec"]["code"] == "NDVI"
    assert edit_state["start_date"] == "2026-06-01"
    assert edit_state["end_date"] == "2026-06-30"
    assert len(edit_state["available_indices"]) == 7

    # 2. Direct creation endpoint for ATLAS quick-launch toolbar
    created = client.post("/api/thematic-maps/create", json={"index_type": "ndvi", "composite_mode": "monthly", "max_cloud_cover": 40})
    assert created.status_code == 200
    created_data = created.json()
    quick_id = created_data["id"]
    quick_share = created_data["share_id"]
    assert created_data["index_type"] == "ndvi"
    assert created_data["composite_mode"] == "monthly"
    assert created_data["max_cloud_cover"] == 40.0

    # Switching index to NDWI automatically swaps default legend to NDWI color ramp
    geom = {
        "type": "Polygon",
        "coordinates": [[[77.4, 34.1], [77.6, 34.1], [77.6, 34.25], [77.4, 34.25], [77.4, 34.1]]],
    }
    switched = client.put(
        f"/api/thematic-maps/edit/{quick_id}/selection",
        json={
            "geometry": geom,
            "start_date": "2026-06-01",
            "end_date": "2026-06-30",
            "index_type": "ndwi",
            "composite_mode": "composite",
            "max_cloud_cover": 60,
        },
    )
    assert switched.status_code == 200
    sw = switched.json()
    assert sw["index_type"] == "ndwi"
    assert sw["composite_mode"] == "composite"
    assert sw["max_cloud_cover"] == 60.0
    assert "water" in sw["legends"]["default"]["title"].lower()

    # 3. Seed published NDWI raster and test interactive point inspection endpoint
    key = f"testndwi_{uuid.uuid4().hex[:8]}"
    out_dir = tmp_path / key
    out_dir.mkdir(parents=True)
    transform = from_bounds(77.4, 34.1, 77.6, 34.25, 16, 16)
    arr = np.full((16, 16), 0.45, dtype=np.float32)
    fname = "ndwi_2026-06-30.tif"
    with rasterio.open(
        out_dir / fname,
        "w",
        driver="GTiff",
        width=16,
        height=16,
        count=1,
        crs="EPSG:4326",
        transform=transform,
        dtype="float32",
        nodata=np.nan,
    ) as dst:
        dst.write(arr, 1)

    manifest = {
        "key": key,
        "index_type": "ndwi",
        "discovery_summary": "Auto-selected 12 clearest scenes into a single composite (cloud ≤ 60%).",
        "grid": {"bounds": [77.4, 34.1, 77.6, 34.25], "resolution_m": 20.0},
        "outputs": [
            {
                "id": "ndwi_2026-06-30",
                "kind": "raster",
                "index_type": "ndwi",
                "filename": fname,
                "date": "2026-06-30",
                "label": "2026-06-01 → 2026-06-30 (Composite)",
                "scenes": ["S2A_1"],
                "bands": [{"index": 1, "name": "NDWI", "unit": "1", "date": "2026-06-30", "min": 0.45, "max": 0.45, "mean": 0.45}],
            }
        ],
        "total_dates": 1,
        "processed_dates": 1,
    }
    with SessionLocal() as db:
        job = Job(id=f"raster_{key}", type=workflow_jobs.WORKFLOW_JOB, status=JobStatus.COMPLETED, progress=100.0)
        task = ProcessingTask(id=job.id, job=job, task_type="ndwi", parameters={}, checkpoint={"manifest": manifest}, status="completed")
        db.add(task)
        db.flush()
        tm = db.get(ThematicMap, quick_id)
        tm.job_id = job.id
        db.commit()

    pt_res = client.get(
        f"/api/thematic-maps/shared/{quick_share}/point",
        params={"day": "2026-06-30", "lon": 77.5, "lat": 34.175},
    )
    assert pt_res.status_code == 200
    pt_data = pt_res.json()
    assert pt_data["valid"] is True
    assert pt_data["code"] == "NDWI"
    assert abs(pt_data["value"] - 0.45) < 1e-3
    assert "Water" in pt_data["interpretation"]

    # Export filename reflects active index type (ndwi_2026-06-30.tif)
    exp_res = client.get(f"/api/thematic-maps/shared/{quick_share}/export/2026-06-30.tif")
    assert exp_res.status_code == 200
    assert "ndwi_2026-06-30.tif" in exp_res.headers.get("content-disposition", "")


def test_workbench_ndsi_numeric_publication(client, tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from time import sleep
    from rasterio.warp import transform
    from backend.app.main import app
    from backend.app.dependencies.config import settings
    from backend.core.processing.workflows.coverage import cached_window, materialize
    from shapely.geometry import mapping

    monkeypatch.setattr(settings, "data_dir", tmp_path / "data")
    geom = mapping(box(77.5, 34.1, 77.51, 34.11))
    grid = spectral_wf.metric_grid(geom)
    affine = rasterio.Affine(*grid["transform"])
    row, col = grid["height"] // 2, grid["width"] // 2
    assets = {}
    for band, fill in [("green", 7000), ("swir16", 3000), ("scl", 5)]:
        path = tmp_path / (band + ".tif")
        values = np.full((grid["height"], grid["width"]), fill, dtype="uint16")
        if band == "scl":
            values[row, col + 1] = 9
        else:
            values[row, col + 2] = 1000
        with rasterio.open(path, "w", driver="GTiff", width=grid["width"], height=grid["height"],
                           count=1, crs=grid["crs"], transform=affine, dtype=values.dtype, nodata=0) as dst:
            dst.write(values, 1)
        assets[band] = {"href": str(path), "scale": 1 if band == "scl" else .0001,
                        "offset": 0 if band == "scl" else -.1, "nodata": 0}
    scene = {"id": "fixture-S2", "cloud": 0, "day": "2024-05-28", "assets": assets}
    cache = settings.data_dir / "processed" / "workbench-inputs"
    materialize(cache, {**scene, "assets": {"green": assets["green"]}}, grid)
    green, _ = cached_window(cache, assets["green"], grid)
    stamp = green.stat().st_mtime_ns

    async def discover(_):
        return {scene["day"]: [scene]}, {scene["day"]: scene["day"]}, "One fixture acquisition."
    monkeypatch.setattr(spectral_wf, "discover_scenes", discover)
    def chat(**payload):
        body = editor.post("/api/ai/chat/stream", json={"provider": "ollama", **payload}).text
        return json.loads(body.split("event: done\ndata: ")[-1])
    with client as editor, TestClient(app) as reader:
        first = chat(prompt="Create an NDSI map for this AOI", active_aoi=geom)
        assert "dates" in first["text"] and not first["workbench"]["job_id"]
        second = chat(prompt=scene["day"], active_map_id=first["map_id"], conversation_id=first["conversation_id"])
        run = second["workbench"]
        share = "/api/thematic-maps/shared/" + first["workbench"]["share_url"].split("/")[-1]
        for _ in range(200):
            state = reader.get(share).json()
            if state["status"] == "COMPLETED":
                break
            assert state["status"] != "FAILED", editor.get("/api/jobs/" + run["job_id"]).json()
            sleep(.025)
        assert state["status"] == "COMPLETED" and state["coverage"]["local"] == 1
        assert green.stat().st_mtime_ns == stamp
        for offset, expected in enumerate((.5, None, None)):
            x, y = affine * (col + offset + .5, row + .5)
            lon, lat = transform(grid["crs"], "EPSG:4326", [x], [y])
            sample = reader.get(share + "/point", params={"lon": lon[0], "lat": lat[0], "day": scene["day"]}).json()
            assert sample["value"] == (pytest.approx(expected, abs=1e-6) if expected is not None else None)
        export = share + "/export/" + scene["day"] + ".tif"
        original = reader.get(export).content
        style = {**state["legends"]["default"], "colors": ["#000000", "#ffffff"]}
        edit = editor.put("/api/thematic-maps/edit/" + run["request_id"] + "/legend", json=style)
        assert edit.status_code == 200 and edit.json()["job_id"] == run["job_id"]
        assert reader.get(share).json()["legends"]["default"] == style
        assert reader.get(export).content == original


def test_ndsi_monthly_median_and_verified_restart(tmp_path, monkeypatch, db_session):
    import asyncio
    from shapely.geometry import mapping
    from backend.core.processing.executor import GeoProcessExecutor

    geometry = mapping(box(77.5, 34.1, 77.501, 34.101))
    grid = spectral_wf.metric_grid(geometry)
    values = {}
    scenes = []
    for n, index in enumerate((-.4, .2, .9), start=1):
        day = f"2024-05-0{n}"
        assets = {band: {"href": day + band} for band in ("green", "swir16", "scl")}
        scenes.append({"id": day, "day": day, "cloud": 0, "assets": assets})
        for band, value in (("green", (1+index)/2), ("swir16", (1-index)/2), ("scl", 5)):
            values[day + band] = np.full((grid["height"], grid["width"]), value, dtype="float32")
    monkeypatch.setattr(spectral_wf, "read_band", lambda asset, _: values[asset["href"]])
    layer = spectral_wf.composite_period(tmp_path, "2024-05-01", scenes, geometry, grid, "ndsi", "May", "monthly")
    assert layer["bands"][0]["mean"] == pytest.approx(.2, abs=1e-6)

    key = uuid.uuid4().hex
    job_id = "raster_" + key
    job = Job(id=job_id, type="raster_workflow", status=JobStatus.RUNNING)
    task = ProcessingTask(id=job_id, job=job, task_type="ndsi", attempt_count=1)
    db_session.add(task)
    db_session.commit()
    plan = {"key":key, "geometry":geometry, "groups":{s["day"]:[s] for s in scenes},
            "labels":{}, "discovery_summary":"Three fixture days."}
    calls = []
    async def render(_, directory, day, group, aoi, grid, idx, label, mode, cache):
        calls.append(day)
        if len(calls) == 2:
            raise ValueError("fixture interruption")
        return spectral_wf.render_day(directory, day, group, aoi, grid, idx, label)
    monkeypatch.setattr(GeoProcessExecutor, "run_cpu_bound", render)
    with pytest.raises(ValueError, match="fixture interruption"):
        asyncio.run(spectral_wf.execute(job_id, plan, tmp_path))
    db_session.refresh(task)
    first = task.checkpoint["manifest"]["outputs"][0]
    task.attempt_count = 2
    db_session.commit()
    result = asyncio.run(spectral_wf.execute(job_id, plan, tmp_path))
    assert calls.count(scenes[0]["day"]) == 1 and len(result["outputs"]) == 3
    assert result["outputs"][0]["sha256"] == first["sha256"]


def test_upgrade_preserves_legacy_map_link_and_style(tmp_path):
    from sqlalchemy import create_engine, text
    from backend.app.dependencies.database import ensure_thematic_map_schema

    engine = create_engine(f"sqlite:///{tmp_path / 'legacy.db'}")
    legend = {"2024-05-28": {"title": "Snow", "low": -1, "high": 1, "colors": ["#000000", "#ffffff"]}}
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE thematic_maps (id TEXT PRIMARY KEY, share_id TEXT, message_id INTEGER, "
                          "job_id TEXT, legends JSON, geometry JSON, start_date TEXT, end_date TEXT)"))
        conn.execute(text("INSERT INTO thematic_maps (id,share_id,message_id,job_id,legends) "
                          "VALUES ('old-map','old-share',17,'old-raster',:legend)"), {"legend": json.dumps(legend)})
    ensure_thematic_map_schema(engine)
    ensure_thematic_map_schema(engine)
    with engine.connect() as conn:
        row = conn.execute(text("SELECT * FROM thematic_maps")).mappings().one()
        assert (row["id"], row["share_id"], row["message_id"], row["job_id"]) == ("old-map","old-share",17,"old-raster")
        assert row["revision"] == 1 and row["index_type"] == "ndsi" and json.loads(row["legends"]) == legend
