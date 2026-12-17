import pytest
from workspace_client import editor_client
from backend.app.main import app
from backend.core.earthengine.emulator import ee_emulator

client = editor_client(app)


def test_emulator_local_mode_basic_execution():
    code = """
print("Running GeoHarvest Local Script...")
x = 10 + 25
data["calculated_val"] = x
print(f"Calculated: {x}")
"""
    result = ee_emulator.execute(code=code, mode="local")
    assert result["success"] is True
    assert "Running GeoHarvest Local Script..." in result["logs"]
    assert "Calculated: 35" in result["logs"]
    assert result["data"]["calculated_val"] == 35
    assert result["execution_time_ms"] >= 0


def test_emulator_local_mode_with_aoi():
    sample_aoi = {
        "type": "Polygon",
        "coordinates": [
            [[77.5, 34.1], [77.6, 34.1], [77.6, 34.2], [77.5, 34.2], [77.5, 34.1]]
        ]
    }
    code = """
print("AOI received:", aoi["type"])
data["coord_count"] = len(aoi["coordinates"][0])
Map.addLayer(aoi, name="Study Boundary")
Map.setCenter(77.55, 34.15, 12)
"""
    result = ee_emulator.execute(code=code, mode="local", aoi_geojson=sample_aoi)
    assert result["success"] is True
    assert result["data"]["coord_count"] == 5
    assert len(result["layers"]) == 1
    assert result["layers"][0]["name"] == "Study Boundary"
    assert result["layers"][0]["layer_type"] == "geojson"
    assert result["center"] == [77.55, 34.15]
    assert result["zoom"] == 12


def test_emulator_error_traceback_capture():
    code = """
print("Step 1: start")
y = 100 / 0
print("Step 2: unreachable")
"""
    result = ee_emulator.execute(code=code, mode="local")
    assert result["success"] is False
    assert result["error"] is not None
    assert "division by zero" in result["error"].lower()
    assert "ZeroDivisionError" in result["logs"]


def test_api_emulator_run_endpoint():
    payload = {
        "code": "print('API Test'); data['status'] = 'ok'",
        "mode": "local",
        "aoi": None
    }
    response = client.post("/api/earthengine/emulator/run", json=payload)
    assert response.status_code == 200
    res_data = response.json()
    assert res_data["success"] is True
    assert res_data["data"]["status"] == "ok"
    assert "API Test" in res_data["logs"]


def test_api_emulator_snippets():
    response = client.get("/api/earthengine/emulator/snippets")
    assert response.status_code == 200
    snippets = response.json()
    assert len(snippets) >= 4
    ids = [s["id"] for s in snippets]
    assert "s2_ndvi" in ids
    assert "local_rasterio_ndvi" in ids


def test_api_emulator_template():
    response = client.get("/api/earthengine/emulator/template?dataset_id=COPERNICUS/S2_SR_HARMONIZED")
    assert response.status_code == 200
    data = response.json()
    assert "COPERNICUS/S2_SR_HARMONIZED" in data["code"]
    assert "Map.addLayer" in data["code"]


def test_api_emulator_local_files():
    response = client.get("/api/earthengine/emulator/local-files")
    assert response.status_code == 200
    files = response.json()
    assert isinstance(files, list)


def test_jupyter_session_variable_persistence_and_restart():
    session_id = "test-notebook-session-1"

    # Cell 1: define a variable and compute
    res1 = client.post("/api/earthengine/emulator/run", json={
        "code": "ndvi_threshold = 0.45\nbase_factor = 100",
        "mode": "local",
        "session_id": session_id,
        "cell_id": "cell-1"
    })
    assert res1.status_code == 200
    d1 = res1.json()
    assert d1["success"] is True
    assert d1["cell_id"] == "cell-1"

    # Cell 2: use the variable from Cell 1
    res2 = client.post("/api/earthengine/emulator/run", json={
        "code": "result_calc = ndvi_threshold * base_factor\nprint(f'Computed result: {result_calc}')\ndata['computed'] = result_calc",
        "mode": "local",
        "session_id": session_id,
        "cell_id": "cell-2"
    })
    assert res2.status_code == 200
    d2 = res2.json()
    assert d2["success"] is True
    assert "Computed result: 45.0" in d2["logs"]
    assert d2["data"]["computed"] == 45.0

    # Restart session
    restart_res = client.post("/api/earthengine/emulator/restart", json={"session_id": session_id})
    assert restart_res.status_code == 200
    assert restart_res.json()["status"] == "ok"

    # Cell 3 after restart: accessing ndvi_threshold should raise NameError
    res3 = client.post("/api/earthengine/emulator/run", json={
        "code": "print(ndvi_threshold)",
        "mode": "local",
        "session_id": session_id,
        "cell_id": "cell-3"
    })
    assert res3.status_code == 200
    d3 = res3.json()
    assert d3["success"] is False
    assert "NameError" in d3["logs"]


def test_gee_mode_ee_geometric_and_aoi_helpers():
    drawn_poly = {
        "type": "Polygon",
        "coordinates": [
            [[76.2, 32.1], [76.8, 32.1], [76.8, 32.5], [76.2, 32.5], [76.2, 32.1]]
        ],
    }
    code = """
import ee

roi = ee.geometric()
data["geom_type"] = roi.getInfo()["type"]
data["coords"] = roi.coordinates().getInfo()
data["bbox"] = get_aoi_bbox()
data["same_as_geometry"] = (geometry.getInfo() == roi.getInfo())
data["helper_geom_type"] = get_aoi_geometry().getInfo()["type"]

custom_box = ee.geometric([75.0, 31.0, 75.5, 31.5])
data["custom_box_type"] = custom_box.getInfo()["type"]

Map.centerObject(roi, 11)
Map.addLayer(roi, {"color": "#2DD4BF"}, "Drawn AOI")
"""
    result = ee_emulator.execute(code=code, mode="gee", aoi_geojson=drawn_poly)
    assert result["success"] is True, result.get("logs")
    assert result["data"]["geom_type"] == "Polygon"
    assert result["data"]["coords"] == drawn_poly["coordinates"]
    assert result["data"]["bbox"] == [76.2, 32.1, 76.8, 32.5]
    assert result["data"]["same_as_geometry"] is True
    assert result["data"]["helper_geom_type"] == "Polygon"
    assert result["data"]["custom_box_type"] == "Polygon"
    assert result["center"] is not None
    assert abs(result["center"][0] - 76.5) < 1e-2
    assert abs(result["center"][1] - 32.3) < 1e-2
    assert result["zoom"] == 11
    assert any(lyr["name"] == "Drawn AOI" and lyr["layer_type"] == "geojson" for lyr in result["layers"])

    # Without AOI, ee.geometric() raises a clear ValueError
    no_aoi_res = ee_emulator.execute(code="import ee\nroi = ee.geometric()", mode="gee", aoi_geojson=None)
    assert no_aoi_res["success"] is False
    assert "No AOI drawn or uploaded" in (no_aoi_res["error"] or "")


def test_simulated_gee_mode_ee_geometric_offline(monkeypatch):
    from backend.core.earthengine.auth import ee_auth_manager

    monkeypatch.setattr(ee_auth_manager, "get_status", lambda: {"initialized": False, "is_authenticated": False})
    drawn_poly = {
        "type": "Polygon",
        "coordinates": [
            [[77.1, 34.0], [77.5, 34.0], [77.5, 34.3], [77.1, 34.3], [77.1, 34.0]]
        ],
    }
    code = """
import ee
roi = ee.geometric()
data["coords"] = roi.coordinates().getInfo()
data["bbox"] = get_aoi_bbox()
data["area_m2"] = roi.area().getInfo()
Map.centerObject(roi, 10)
Map.addLayer(roi, {"color": "#2DD4BF"}, "Sim AOI")
"""
    res = ee_emulator.execute(code=code, mode="gee", aoi_geojson=drawn_poly)
    assert res["success"] is True, res.get("logs")
    assert res["data"]["coords"] == drawn_poly["coordinates"]
    assert res["data"]["bbox"] == [77.1, 34.0, 77.5, 34.3]
    assert res["data"]["area_m2"] > 1e6
    assert abs(res["center"][0] - 77.3) < 1e-3
    assert abs(res["center"][1] - 34.15) < 1e-3


def test_local_mode_prebuilt_aoi_helpers_and_projected_raster_clip(tmp_path):
    import numpy as np
    import rasterio
    from rasterio.transform import from_bounds
    from rasterio.warp import transform_bounds

    uploaded_fc = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "properties": {"region": "Kangra Valley"},
                "geometry": {
                    "type": "Polygon",
                    "coordinates": [
                        [[76.25, 32.15], [76.45, 32.15], [76.45, 32.35], [76.25, 32.35], [76.25, 32.15]]
                    ],
                },
            }
        ],
    }

    # Create a projected UTM Zone 43N (EPSG:32643) GeoTIFF covering [76.1, 32.0, 76.6, 32.5]
    utm_bounds = transform_bounds("EPSG:4326", "EPSG:32643", 76.1, 32.0, 76.6, 32.5)
    tif_path = tmp_path / "sample_utm_s2.tif"
    width, height = 100, 100
    transform = from_bounds(*utm_bounds, width, height)
    arr = np.ones((2, height, width), dtype=np.float32) * 42.0
    with rasterio.open(
        tif_path,
        "w",
        driver="GTiff",
        height=height,
        width=width,
        count=2,
        dtype="float32",
        crs="EPSG:32643",
        transform=transform,
    ) as dst:
        dst.write(arr)

    out_name = "pytest_aoi_clipped_utm_s2.tif"
    code = f"""
from pathlib import Path
import rasterio

aoi_fc = get_aoi_geojson()
aoi_geom = get_aoi_geometry()
aoi_ring_coords = get_aoi_coords()
aoi_bounds = get_aoi_bbox()
aoi_poly_wgs84 = get_aoi_shape()
aoi_poly_utm = get_aoi_shape("EPSG:32643")
aoi_gdf_utm = get_aoi_gdf(crs="EPSG:32643")

data["fc_type"] = aoi_fc["type"]
data["geom_type"] = aoi_geom["type"]
data["vertex_count"] = len(aoi_ring_coords[0])
data["bbox"] = aoi_bounds
data["gdf_len"] = len(aoi_gdf_utm)
data["utm_reprojected"] = (aoi_poly_utm.bounds[0] > 100000.0 and aoi_poly_wgs84.bounds[0] < 180.0)

clipped_path = clip_raster_to_aoi(r"{tif_path}", output_name="{out_name}")
with rasterio.open(clipped_path) as src:
    data["clipped_w"] = src.width
    data["clipped_h"] = src.height
    data["clipped_bands"] = src.count
    data["clipped_crs"] = str(src.crs)

Map.centerObject(aoi_fc, 12)
"""
    result = ee_emulator.execute(code=code, mode="local", aoi_geojson=uploaded_fc)
    try:
        assert result["success"] is True, result.get("logs")
        assert result["data"]["fc_type"] == "FeatureCollection"
        assert result["data"]["geom_type"] == "Polygon"
        assert result["data"]["vertex_count"] == 5
        assert result["data"]["bbox"] == [76.25, 32.15, 76.45, 32.35]
        assert result["data"]["gdf_len"] == 1
        assert result["data"]["utm_reprojected"] is True
        assert 0 < result["data"]["clipped_w"] < width
        assert 0 < result["data"]["clipped_h"] < height
        assert result["data"]["clipped_bands"] == 2
        assert "32643" in result["data"]["clipped_crs"]
        assert any(f["name"] == out_name for f in result["output_files"])
        assert result["center"] is not None
        assert abs(result["center"][0] - 76.35) < 1e-4
        assert abs(result["center"][1] - 32.25) < 1e-4
    finally:
        for f in result.get("output_files", []):
            if f.get("name") == out_name:
                from pathlib import Path
                Path(f["path"]).unlink(missing_ok=True)


def test_mid_session_aoi_draw_update():
    session_id = "test-mid-session-aoi-update"
    client.post("/api/earthengine/emulator/restart", json={"session_id": session_id})

    # Cell 1: no AOI drawn yet
    r1 = client.post("/api/earthengine/emulator/run", json={
        "code": "data['has_aoi_1'] = (get_aoi_geojson() is not None)",
        "mode": "gee",
        "aoi": None,
        "session_id": session_id,
        "cell_id": "c1",
    }).json()
    assert r1["success"] is True
    assert r1["data"]["has_aoi_1"] is False

    # Cell 2: user draws a box on the map in the same session
    drawn = {
        "type": "Polygon",
        "coordinates": [[[77.0, 34.0], [77.4, 34.0], [77.4, 34.4], [77.0, 34.4], [77.0, 34.0]]],
    }
    r2 = client.post("/api/earthengine/emulator/run", json={
        "code": "import ee\nroi = ee.geometric()\ndata['bbox_2'] = get_aoi_bbox()\ndata['type_2'] = roi.getInfo()['type']",
        "mode": "gee",
        "aoi": drawn,
        "session_id": session_id,
        "cell_id": "c2",
    }).json()
    assert r2["success"] is True, r2.get("logs")
    assert r2["data"]["bbox_2"] == [77.0, 34.0, 77.4, 34.4]
    assert r2["data"]["type_2"] == "Polygon"

    client.post("/api/earthengine/emulator/restart", json={"session_id": session_id})


def test_new_aoi_snippets_present():
    res = client.get("/api/earthengine/emulator/snippets")
    assert res.status_code == 200
    ids = {s["id"] for s in res.json()}
    assert "gee_aoi_geometric" in ids
    assert "local_aoi_helpers" in ids


def test_all_catalog_dataset_templates_and_simulated_execution(monkeypatch):
    from backend.core.earthengine.auth import ee_auth_manager
    from backend.core.earthengine.catalog import CURATED_EE_DATASETS, THEMATIC_SNIPPETS

    monkeypatch.setattr(ee_auth_manager, "get_status", lambda: {"initialized": False, "is_authenticated": False})

    sample_aoi = {
        "type": "Polygon",
        "coordinates": [[[77.5, 34.1], [77.6, 34.1], [77.6, 34.2], [77.5, 34.2], [77.5, 34.1]]],
    }

    # 1. Every single curated dataset template endpoint must return 200 and execute cleanly (no NameError: json)
    for ds in CURATED_EE_DATASETS:
        resp = client.get("/api/earthengine/emulator/template", params={"dataset_id": ds.id})
        assert resp.status_code == 200, f"Template failed for {ds.id}: {resp.text}"
        code = resp.json()["code"]
        assert ds.id in code
        exec_res = ee_emulator.execute(code=code, mode="gee", aoi_geojson=sample_aoi)
        assert exec_res["success"] is True, f"Dataset template {ds.id} failed in simulated GEE: {exec_res['logs']}"

    # 2. Every single thematic snippet must execute cleanly both with and without AOI in simulated mode
    for snip in THEMATIC_SNIPPETS:
        for aoi_val in (None, sample_aoi):
            exec_res = ee_emulator.execute(code=snip["code"], mode=snip["mode"], aoi_geojson=aoi_val)
            assert exec_res["success"] is True, (
                f"Snippet {snip['id']} (aoi={'yes' if aoi_val else 'no'}) failed: {exec_res['logs']}"
            )



