"""Unit & Integration Tests for Dynamic Multi-Source Harvesting, GeoServer Storage & Physics Engine."""

from datetime import datetime, timezone
from pathlib import Path
import numpy as np
import pytest
import rasterio
from rasterio.transform import from_bounds
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.schema import CreateTable

from backend.core.geoserver.manager import (
    GeoServerManager,
    inspect_raster_metadata,
    sanitize_geoserver_identifier,
)
from backend.core.sources.discovery.ecmwf_cds import EcmwfCdsDiscoveryAdapter
from research.third_pole.models import ResearchHistoricalEvent
from research.third_pole.objectives.objective_01.temporal_windows import (
    build_event_reconstruction_schedule,
    validate_no_future_leakage,
)
from research.third_pole.physics.atmospheric import diagnose_wind_physical_role
from research.third_pole.physics.cryosphere import (
    surface_energy_snowmelt_rate,
    swe_conservation_residual,
)
from research.third_pole.physics.hydrology import (
    catchment_water_balance_residual,
    diagnose_flash_flood_potential,
)
from research.third_pole.physics.precipitation import (
    snowfall_phase_probability,
    verify_snowfall_ground_truth_label,
)
from research.third_pole.physics.thermodynamics import (
    clausius_clapeyron_slope,
    psychrometric_wet_bulb_temperature,
)
from research.third_pole.schemas import DataSourceSchema, HistoricalEventSchema


@pytest.mark.unit
@pytest.mark.asyncio
async def test_dynamic_cds_discovery_has_zero_hardcoded_bbox_fallback():
    adapter = EcmwfCdsDiscoveryAdapter()
    # Without AOI or bbox, must return empty list rather than a hardcoded Ladakh bbox
    empty = await adapter.discover(aoi=None, start_date="2023-07-01", end_date="2023-07-05", filters={})
    assert empty == []

    # With any dynamic bbox + variables, builds a dynamic item matching caller's exact inputs
    items = await adapter.discover(
        aoi=None,
        start_date="2023-07-08",
        end_date="2023-07-10",
        filters={
            "bbox": [75.1, 33.2, 76.4, 34.6],
            "collection": "custom-era5",
            "variables": ["temperature_2m", "snowfall"],
        },
    )
    assert len(items) == 1
    assert items[0]["bbox"] == [75.1, 33.2, 76.4, 34.6]
    assert items[0]["properties"]["variables"] == ["temperature_2m", "snowfall"]


@pytest.mark.unit
def test_geoserver_dynamic_raster_introspection_and_mock_publish(tmp_path: Path, monkeypatch, db_session):
    tif_path = tmp_path / "dynamic_multi_band.tif"
    arr = np.ones((2, 32, 32), dtype=np.float32) * 12.5
    transform = from_bounds(77.2, 34.0, 77.8, 34.5, 32, 32)
    with rasterio.open(
        tif_path,
        "w",
        driver="GTiff",
        height=32,
        width=32,
        count=2,
        dtype="float32",
        crs="EPSG:4326",
        transform=transform,
    ) as dst:
        dst.write(arr)
        dst.set_band_description(1, "temperature_2m_mean")
        dst.set_band_description(2, "precipitation_sum")

    meta = inspect_raster_metadata(tif_path)
    assert meta["crs"] == "EPSG:4326"
    assert meta["band_names"] == ["temperature_2m_mean", "precipitation_sum"]
    assert meta["wgs84_bbox"] == pytest.approx([77.2, 34.0, 77.8, 34.5])
    assert sanitize_geoserver_identifier("2025/Sentinel-2 L2A!") == "cov_2025_Sentinel-2_L2A" or sanitize_geoserver_identifier("2025/Sentinel-2 L2A!", prefix="cov").startswith("cov_")

    # Mock GeoServer REST API calls to verify dynamic workspace + coveragestore upload + DB persistence
    calls = []

    class DummyResp:
        def __init__(self, status_code=200, payload=None):
            self.status_code = status_code
            self._payload = payload or {}
            self.text = "OK"

        def json(self):
            return self._payload

    class DummyClient:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def get(self, url, **kwargs):
            calls.append(("GET", url))
            return DummyResp(404)

        def post(self, url, **kwargs):
            calls.append(("POST", url))
            return DummyResp(201)

        def put(self, url, **kwargs):
            calls.append(("PUT", url))
            return DummyResp(201)

    monkeypatch.setattr("backend.core.geoserver.manager.httpx.Client", DummyClient)
    mgr = GeoServerManager(
        base_url="http://geoserver:8080/geoserver",
        public_url="http://localhost:8080/geoserver",
        default_workspace="dynamic_ws",
    )
    res = mgr.publish_raster_sync(
        raster_path=tif_path,
        db=db_session,
        collection="era5-climate",
        source_provider="ecmwf-era5",
    )
    assert res["workspace"] == "dynamic_ws"
    assert res["wms_url"] == "http://localhost:8080/geoserver/dynamic_ws/wms"
    assert any(m == "PUT" and "file.geotiff" in u for m, u in calls)


@pytest.mark.unit
def test_physics_equations_and_soft_hard_constraints():
    s_cold = float(clausius_clapeyron_slope(-15.0, over_ice=True))
    s_warm = float(clausius_clapeyron_slope(10.0, over_ice=False))
    assert 0.0 < s_cold < s_warm

    t_w = float(psychrometric_wet_bulb_temperature(2.2, 25.0, 540.0))
    p_snow = float(snowfall_phase_probability(2.2, 25.0, 540.0, wet_bulb_c=t_w))
    assert t_w < 0.0
    assert p_snow > 0.65

    drift_check = verify_snowfall_ground_truth_label(
        measured_precip_mm_h=0.0,
        snow_depth_change_cm_h=4.0,
        wind_speed_ms=14.0,
        temp_c=-8.0,
        rh_percent=30.0,
        pressure_hpa=530.0,
        moisture_convergence=-0.0002,
    )
    assert drift_check["classification"] == "wind_snow_redistribution_artifact"
    assert drift_check["is_valid_snowfall_label"] is False

    upslope = diagnose_wind_physical_role(
        wind_speed_ms=10.0,
        wind_dir_deg=225.0,
        specific_humidity_kgkg=0.006,
        temp_c=-2.0,
        pressure_hpa=650.0,
        slope_deg=25.0,
        aspect_deg=225.0,
        moisture_convergence=0.0004,
    )
    assert upslope["w_terrain_ms"] > 0.5
    assert upslope["physical_wind_regime"] == "moist_orographic_uplift"

    wb = catchment_water_balance_residual(
        ds_dt_mm_h=4.2,
        precip_mm_h=6.0,
        q_in_mm_h=0.5,
        et_mm_h=0.2,
        q_out_mm_h=1.5,
        soft_uncertainty_margin_mm_h=1.0,
    )
    assert float(wb["hard_l2_loss"]) == pytest.approx(0.36)
    assert float(wb["soft_epsilon_insensitive_loss"]) == 0.0

    melt = surface_energy_snowmelt_rate(850.0, 0.55, 280.0, 315.6, 20.0, 15.0, 5.0, 0.0)
    assert float(melt["snowmelt_mm_h"]) > 2.5
    swe_res = swe_conservation_residual(-3.0, p_solid_mm_h=0.0, snowmelt_mm_h=2.8, sublimation_mm_h=0.1)
    assert float(swe_res["soft_hinge_l2_loss"]) == 0.0

    flood_diag = diagnose_flash_flood_potential(
        liquid_rain_mm_h=42.0,
        snowmelt_mm_h=1.2,
        soil_saturation_frac=0.65,
        k_sat_mm_h=10.0,
        slope_deg=32.0,
        drainage_area_km2=45.0,
        q_current_m3s=85.0,
        q_previous_m3s=9.0,
        flood_threshold_m3s=35.0,
    )
    assert flood_diag["is_flash_flood_candidate"] is True


@pytest.mark.unit
def test_postgis_ddl_and_leakage_guard():
    pg_ddl = str(CreateTable(ResearchHistoricalEvent.__table__).compile(dialect=postgresql.dialect()))
    sq_ddl = str(CreateTable(ResearchHistoricalEvent.__table__).compile(dialect=sqlite.dialect()))
    assert "geometry(Geometry, 4326)" in pg_ddl
    assert "geometry TEXT" in sq_ddl

    reanalysis_src = DataSourceSchema(
        source_id="SRC_DYN_ERA5",
        name="Dynamic ERA5",
        provider="ECMWF",
        origin_class="reanalysis",
        historical_coverage="1940-present",
        temporal_resolution="1h",
        spatial_resolution="0.25 deg",
        access_type="public",
        issue_time_forecast_safe=False,
        official_url="https://cds.climate.copernicus.eu",
        primary_purpose="Reanalysis",
    )
    forecast_src = DataSourceSchema(
        source_id="SRC_DYN_TIGGE",
        name="Dynamic TIGGE",
        provider="ECMWF",
        origin_class="forecast",
        historical_coverage="2006-present",
        temporal_resolution="6h",
        spatial_resolution="0.25 deg",
        access_type="public",
        issue_time_forecast_safe=True,
        official_url="https://ecds.ecmwf.int",
        primary_purpose="Forecast",
    )
    t0 = datetime(2023, 7, 8, 0, 0, tzinfo=timezone.utc)
    t_future = datetime(2023, 7, 8, 12, 0, tzinfo=timezone.utc)
    assert validate_no_future_leakage(reanalysis_src, t_future, t0, mode="operational_forecast_eval") is False
    assert validate_no_future_leakage(forecast_src, t_future, t0, mode="operational_forecast_eval") is True


@pytest.mark.integration
def test_dynamic_sources_and_dynamic_research_crud_endpoints(client):
    # 1. Dynamically register a new external STAC source at runtime
    r_src = client.post(
        "/api/sources",
        json={
            "source_id": "custom-dynamic-stac",
            "name": "Custom Dynamic STAC Endpoint",
            "endpoint_url": "https://earth-search.aws.element84.com/v1",
            "protocol_type": "stac",
            "default_collection": "cop-dem-glo-30",
            "collections": ["cop-dem-glo-30", "sentinel-2-l2a"],
        },
    )
    assert r_src.status_code == 200
    assert r_src.json()["id"] == "custom-dynamic-stac"

    # 2. Dynamically register data sources, parameters, equation, dependency edge, and event via API
    assert client.post(
        "/api/research/third-pole/data-sources",
        json=[
            {
                "source_id": "SRC_ERA5",
                "name": "ERA5",
                "provider": "ECMWF",
                "origin_class": "reanalysis",
                "historical_coverage": "1940-present",
                "temporal_resolution": "1h",
                "spatial_resolution": "9km",
                "access_type": "public",
                "issue_time_forecast_safe": False,
                "official_url": "https://cds.climate.copernicus.eu",
                "primary_purpose": "Reanalysis",
            }
        ],
    ).status_code == 200

    assert client.post(
        "/api/research/third-pole/parameters",
        json=[
            {
                "parameter_id": "P_WIND",
                "name": "Wind Speed",
                "symbol": "V",
                "family": "atmospheric_dynamics",
                "unit": "m/s",
                "valid_min": 0.0,
                "valid_max": 80.0,
                "primary_source_id": "SRC_ERA5",
                "secondary_source_id": "SRC_ERA5",
                "calculation_method": "sqrt(u^2+v^2)",
                "temporal_resolution": "1h",
                "spatial_resolution": "9km",
                "applicable_hazards": ["snowfall", "flash_flood"],
            },
            {
                "parameter_id": "P_MFLUX",
                "name": "Moisture Flux",
                "symbol": "F_q",
                "family": "atmospheric_dynamics",
                "unit": "kg/(m2*s)",
                "valid_min": 0.0,
                "valid_max": 2.0,
                "primary_source_id": "SRC_ERA5",
                "secondary_source_id": "SRC_ERA5",
                "calculation_method": "rho*q*V",
                "temporal_resolution": "1h",
                "spatial_resolution": "9km",
                "applicable_hazards": ["snowfall", "flash_flood"],
            },
        ],
    ).status_code == 200

    assert client.post(
        "/api/research/third-pole/dependencies",
        json=[
            {
                "dependency_id": "DEP_DYN_1",
                "source_param_id": "P_WIND",
                "target_param_id": "P_MFLUX",
                "interaction_type": "advection",
                "physical_mechanism": "Wind transports water vapour",
                "hazard_scope": ["snowfall"],
            }
        ],
    ).status_code == 200

    r_graph = client.get("/api/research/third-pole/dependency-graph?source_param_id=P_WIND&target_param_id=P_MFLUX")
    assert r_graph.status_code == 200
    assert r_graph.json()["causal_paths"] == [["P_WIND", "P_MFLUX"]]

    # 3. Dynamically create an event and compute its 11 reconstruction windows
    assert client.post(
        "/api/research/third-pole/events?publish_to_geoserver=false",
        json=[
            {
                "event_id": "EV_DYN_TEST",
                "event_type": "flash_flood",
                "event_subtype": "convective",
                "location_name": "Dynamic Valley",
                "district": "Dynamic",
                "catchment_name": "Dynamic Basin",
                "start_time": "2023-07-08T12:00:00Z",
                "end_time": "2023-07-08T18:00:00Z",
                "latitude": 34.16,
                "longitude": 77.58,
                "geometry": "POINT(77.58 34.16)",
                "trigger": "Convective storm",
                "source": "Dynamic Entry",
            }
        ],
    ).status_code == 200

    r_win = client.get("/api/research/third-pole/events/EV_DYN_TEST/reconstruction-windows")
    assert r_win.status_code == 200
    assert len(r_win.json()["windows"]) == 11

    # 4. Verify GeoServer layers endpoint & WMS presets dynamic injection
    r_layers = client.get("/api/geoserver/layers")
    assert r_layers.status_code == 200
    r_presets = client.get("/api/wms/presets")
    assert r_presets.status_code == 200
