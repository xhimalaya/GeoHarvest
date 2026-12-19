"""Phase 2.5 acceptance tests: AI Observatory CRUD, native downloader bridge, scheduler & audit."""

from __future__ import annotations

import asyncio
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest
from backend.app.api.observatory import (
    get_observatory_scheduler,
    get_observatory_store,
)
from backend.app.main import app
from backend.app.services.observatory_bridge import OBSERVATORY_JOB_TYPE, observatory_bridge
from fastapi.testclient import TestClient
from pydantic import ValidationError

from geoharvest_ai.data import generate_synthetic_ladakh_cube
from geoharvest_ai.ops import (
    DataSourceCreate,
    DataSourceUpdate,
    ObservatoryStore,
    PredictionCreate,
    QueryAuditCreate,
    RetrainScheduleCreate,
    RetrainScheduler,
    compute_next_run_at,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
SEED_YAML = REPO_ROOT / "configs" / "data_sources.yaml"
ONTOLOGY_YAML = REPO_ROOT / "configs" / "physical_ontology.yaml"


@pytest.fixture(scope="module")
def observatory_cube_path(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Create a deterministic Phase 1 Zarr v3 cube for Phase 2.5 coverage and verification tests."""
    cube_dir = tmp_path_factory.mktemp("phase25_cube") / "ladakh_obs.zarr"
    generate_synthetic_ladakh_cube(cube_dir, start="1981-01-01", end="2025-12-01", seed=42)
    return cube_dir


@pytest.fixture
def isolated_store(tmp_path: Path) -> ObservatoryStore:
    """Provide an isolated SQLite ObservatoryStore seeded from configs/data_sources.yaml."""
    return ObservatoryStore(
        db_path=tmp_path / "observatory.db",
        seed_path=SEED_YAML,
        ontology_path=ONTOLOGY_YAML,
    )


# ---------------------------------------------------------------------------
# 1. Data Source CRUD + Google Earth Engine Validation
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_data_source_seed_crud_gee_validation_and_audit_archival(tmp_path: Path) -> None:
    """Verify YAML seeding, GEE validation, CRUD persistence, hard-delete & safe archival."""
    db_path = tmp_path / "crud.db"
    store = ObservatoryStore(db_path=db_path, seed_path=SEED_YAML, ontology_path=ONTOLOGY_YAML)

    seeded = store.list_sources()
    seeded_ids = {s.source_id for s in seeded}
    assert {
        "gee_era5_land_monthly",
        "gee_modis_snow_v61",
        "gee_modis_lst_v61",
        "gee_sentinel1_grd",
        "gee_sentinel2_sr",
        "cds_ecmwf_seas5",
        "noaa_cpc_teleconnections",
        "ladakh_aws_network",
    }.issubset(seeded_ids)

    aws = store.get_source("ladakh_aws_network")
    assert aws.requires_spatial_aggregation is True

    # Reject empty GEE asset_id and invalid date ranges
    with pytest.raises(ValidationError):
        DataSourceCreate(
            source_id="bad_gee",
            name="Bad GEE",
            provider="google_earth_engine",
            asset_id="",
            variables=["ndsi"],
            spatial_resolution="10 m",
            temporal_cadence="5 days",
            archive_start_date=date(2017, 3, 28),
        )

    with pytest.raises(ValidationError):
        DataSourceCreate(
            source_id="bad_dates",
            name="Bad Dates",
            provider="google_earth_engine",
            asset_id="COPERNICUS/S2_SR_HARMONIZED",
            variables=["ndsi"],
            spatial_resolution="10 m",
            temporal_cadence="5 days",
            archive_start_date=date(2024, 1, 1),
            archive_end_date=date(2020, 1, 1),
        )

    # Create custom GEE source
    created = store.create_source(
        DataSourceCreate(
            source_id="gee_s2_ladakh_custom",
            name="Custom Sentinel-2 Ladakh NDSI",
            provider="google_earth_engine",
            asset_id="COPERNICUS/S2_SR_HARMONIZED",
            variables=["ndsi", "cloud_fraction"],
            band_mapping={"ndsi": "B3,B11"},
            spatial_resolution="20 m",
            temporal_cadence="5 days",
            archive_start_date=date(2017, 3, 28),
            latency_days=2,
        )
    )
    assert created.provider == "google_earth_engine"
    assert created.band_mapping == {"ndsi": "B3,B11"}

    # Update date range and band mapping and confirm persistence after reopening SQLite
    updated = store.update_source(
        "gee_s2_ladakh_custom",
        DataSourceUpdate(
            archive_end_date=date(2025, 12, 1),
            band_mapping={"ndsi": "B3,B11", "cloud_fraction": "SCL"},
        ),
    )
    assert updated.archive_end_date == date(2025, 12, 1)
    assert updated.band_mapping["cloud_fraction"] == "SCL"

    reopened = ObservatoryStore(db_path=db_path, seed_path=SEED_YAML, ontology_path=ONTOLOGY_YAML)
    persisted = reopened.get_source("gee_s2_ladakh_custom")
    assert persisted.archive_end_date == date(2025, 12, 1)
    assert persisted.band_mapping == {"ndsi": "B3,B11", "cloud_fraction": "SCL"}

    # Unreferenced source hard-deletes cleanly
    del_res = reopened.delete_source("gee_s2_ladakh_custom")
    assert del_res == {"source_id": "gee_s2_ladakh_custom", "action": "deleted"}
    with pytest.raises(KeyError):
        reopened.get_source("gee_s2_ladakh_custom")

    # Referenced source safely archives to preserve query/retrain provenance
    reopened.log_query(
        QueryAuditCreate(
            question_text="Check MODIS LST coverage",
            data_sources_used=[{"source_id": "gee_modis_lst_v61", "version": "v20251201"}],
            summary_answer="Verified MODIS LST.",
        )
    )
    arch_res = reopened.delete_source("gee_modis_lst_v61")
    assert arch_res == {"source_id": "gee_modis_lst_v61", "action": "archived"}
    archived_src = reopened.get_source("gee_modis_lst_v61")
    assert archived_src.archived is True
    assert archived_src.enabled is False


# ---------------------------------------------------------------------------
# 2. Zarr v3 Cube Coverage Prober
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_cube_coverage_prober_reports_dates_and_cloud_ndsi_missingness(
    isolated_store: ObservatoryStore,
    observatory_cube_path: Path,
) -> None:
    """Prober must accurately report 1981-2025 dates and non-zero missingness for occluded NDSI."""
    probed = isolated_store.probe_cube_coverage(observatory_cube_path)
    assert probed["snow_cover_pct"]["local_start_date"] == date(1981, 1, 1)
    assert probed["snow_cover_pct"]["local_end_date"] == date(2025, 12, 1)
    assert probed["ndsi"]["missing_fraction"] > 0.0
    assert probed["sar_wet_snow"]["missing_fraction"] == 0.0

    enriched = isolated_store.list_sources_with_coverage(
        cube_path=observatory_cube_path,
        reference_date=date(2025, 12, 15),
    )
    by_id = {s.source_id: s for s in enriched}
    assert by_id["gee_modis_snow_v61"].local_start_date == date(1981, 1, 1)
    assert by_id["gee_modis_snow_v61"].local_end_date == date(2025, 12, 1)
    assert (by_id["gee_modis_snow_v61"].missing_fraction or 0.0) > 0.0
    assert by_id["gee_modis_snow_v61"].freshness_status == "fresh"


# ---------------------------------------------------------------------------
# 3. Zero-Duplicate Native GeoHarvest Downloader Integration
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_observatory_download_dispatches_into_native_geoharvest_downloads(
    isolated_store: ObservatoryStore,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """POST /api/v1/observatory/sources/.../download must appear in native /api/jobs & downloads."""

    async def _fake_provider_download(
        obs_meta: dict[str, Any], destination: Path
    ) -> dict[str, Any]:
        destination.parent.mkdir(parents=True, exist_ok=True)
        payload = f"mock-gee:{obs_meta['asset_id']}:{obs_meta['dataset_version']}".encode()
        destination.write_bytes(payload)
        return {"output_path": str(destination), "bytes_written": len(payload)}

    monkeypatch.setattr(observatory_bridge, "execute_provider_download", _fake_provider_download)

    app.dependency_overrides[get_observatory_store] = lambda: isolated_store
    try:
        client = TestClient(app)
        resp = client.post(
            "/api/v1/observatory/sources/gee_modis_lst_v61/download",
            json={
                "date_start": "2024-01-01",
                "date_end": "2025-12-01",
                "dataset_version": "v20251201_test",
                "destination_dir": str(tmp_path / "native_downloads"),
            },
        )
        assert resp.status_code == 200, resp.text
        dl_summary = resp.json()
        job_id = dl_summary["job_id"]
        assert dl_summary["source_id"] == "gee_modis_lst_v61"
        assert dl_summary["dataset_version"] == "v20251201_test"
        assert dl_summary["provider"] == "google_earth_engine"

        # Execute queued observatory job deterministically if not already completed
        detail_resp = client.get(f"/api/jobs/{job_id}")
        assert detail_resp.status_code == 200
        detail = detail_resp.json()
        if detail["status"] == "QUEUED":
            asyncio.run(observatory_bridge.run_download_job(job_id, lambda _ev: None))
            detail_resp = client.get(f"/api/jobs/{job_id}")
            detail = detail_resp.json()

        # Confirm native GeoHarvest /api/jobs shows the exact job with Observatory metadata
        jobs_resp = client.get("/api/jobs")
        assert jobs_resp.status_code == 200
        matching = [j for j in jobs_resp.json() if j["id"] == job_id]
        assert len(matching) == 1
        native_job = matching[0]
        assert native_job["type"] == OBSERVATORY_JOB_TYPE
        assert native_job["job_metadata"]["observatory"]["dataset_version"] == "v20251201_test"
        assert native_job["job_metadata"]["observatory"]["provider"] == "google_earth_engine"
        assert native_job["status"] in ("RUNNING", "COMPLETED")

        assert detail["total_downloads"] == 1
        assert detail["status"] == "COMPLETED"
        assert detail["downloads"][0]["status"] == "COMPLETED"

        # Confirm Observatory /downloads & /sources reflect exact synchronized state
        obs_dls = client.get(
            "/api/v1/observatory/downloads?source_id=gee_modis_lst_v61"
        ).json()
        matched_obs = [d for d in obs_dls if d["job_id"] == job_id]
        assert len(matched_obs) == 1
        assert matched_obs[0]["status"] == "downloaded"
        assert matched_obs[0]["dataset_version"] == "v20251201_test"

        sources_resp = client.get("/api/v1/observatory/sources").json()
        modis_lst = next(s for s in sources_resp if s["source_id"] == "gee_modis_lst_v61")
        assert any(v["job_id"] == job_id for v in modis_lst["downloaded_versions"])
    finally:
        app.dependency_overrides.pop(get_observatory_store, None)


# ---------------------------------------------------------------------------
# 4. Scheduled Retraining, Promotion Gate & Anti-Leakage Cutoff
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_retrain_scheduler_due_dates_promotion_gate_and_cutoff_guard(
    isolated_store: ObservatoryStore,
) -> None:
    """Verify due schedules, champion-challenger promotion/rejection, and anti-leakage cutoff."""
    ref_now = datetime(2025, 1, 5, 10, 0, tzinfo=UTC)

    # Interval calculations
    next_days = compute_next_run_at("interval_days", "30", after=ref_now)
    assert next_days == datetime(2025, 2, 4, 10, 0, tzinfo=UTC)

    next_monthly = compute_next_run_at("monthly_day", "6", after=ref_now)
    assert next_monthly == datetime(2025, 1, 6, 2, 0, tzinfo=UTC)

    next_cron = compute_next_run_at("cron", "0 3 10 * *", after=ref_now)
    assert next_cron == datetime(2025, 1, 10, 3, 0, tzinfo=UTC)

    # 1. Regressing candidate MUST be rejected
    def _regressing_runner(
        _cutoff: date,
        _versions: dict[str, str],
        _targets: list[str],
        _leads: list[int],
    ) -> tuple[dict[str, float], dict[str, float]]:
        return ({"rmse": 0.50, "crps": 0.30}, {"rmse": 0.58, "crps": 0.34})

    sched_reg = RetrainScheduler(isolated_store, training_runner=_regressing_runner)
    created_sched = sched_reg.create_schedule(
        RetrainScheduleCreate(
            schedule_id="monthly_day6",
            name="Monthly Day 6",
            interval_type="monthly_day",
            interval_value="6",
            sync_sources_before_retrain=False,
            auto_promote_on_improvement=True,
            max_rmse_regression_pct=0.0,
        ),
        now=ref_now,
    )
    assert created_sched.next_run_at == datetime(2025, 1, 6, 2, 0, tzinfo=UTC)

    # Not due on Jan 5, due on Jan 6 at 02:30 UTC
    assert sched_reg.get_due_schedules(ref_now) == []
    due_jan6 = sched_reg.get_due_schedules(datetime(2025, 1, 6, 2, 30, tzinfo=UTC))
    assert [s.schedule_id for s in due_jan6] == ["monthly_day6"]

    rejected_runs = sched_reg.run_due_schedules(datetime(2025, 1, 6, 2, 30, tzinfo=UTC))
    assert len(rejected_runs) == 1
    assert rejected_runs[0].status == "rejected"
    assert "regressed" in (rejected_runs[0].promotion_decision or "").lower()
    assert rejected_runs[0].data_cutoff_date == date(2025, 1, 6)

    # 2. Improving candidate MUST be promoted
    def _improving_runner(
        _cutoff: date,
        _versions: dict[str, str],
        _targets: list[str],
        _leads: list[int],
    ) -> tuple[dict[str, float], dict[str, float]]:
        return ({"rmse": 0.55, "crps": 0.35}, {"rmse": 0.49, "crps": 0.31})

    sched_imp = RetrainScheduler(
        isolated_store,
        download_dispatcher=lambda srcs, cutoff: {
            srcs[0].source_id: f"v{cutoff.strftime('%Y%m%d')}"
        },
        training_runner=_improving_runner,
    )
    promoted = sched_imp.trigger_run(
        schedule_id="monthly_day6",
        trigger="manual",
        data_cutoff_date=date(2025, 1, 6),
        now=datetime(2025, 1, 6, 3, 0, tzinfo=UTC),
        sync_sources=True,
    )
    assert promoted.status == "promoted"
    assert promoted.dataset_versions_used

    # 3. Anti-leakage guard: future data_cutoff_date MUST fail fast
    with pytest.raises(ValueError, match="Anti-leakage"):
        sched_imp.trigger_run(
            data_cutoff_date=date(2025, 2, 1),
            now=datetime(2025, 1, 6, 3, 0, tzinfo=UTC),
        )


# ---------------------------------------------------------------------------
# 5. Prediction Verification & Questions Asked Audit (End-to-End API)
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_prediction_verification_and_questions_audit_api(
    isolated_store: ObservatoryStore,
    observatory_cube_path: Path,
) -> None:
    """Log query + pending predictions, verify against Zarr v3 cube, and assert exact metrics."""
    app.dependency_overrides[get_observatory_store] = lambda: isolated_store
    app.dependency_overrides[get_observatory_scheduler] = lambda: RetrainScheduler(isolated_store)
    try:
        client = TestClient(app)
        create_q = client.post(
            "/api/v1/observatory/queries",
            json={
                "question_text": "What is the Feb 2019 snow cover anomaly outlook for Zanskar?",
                "parsed_intent": {
                    "subregion": "Zanskar",
                    "target": "snow_cover_anomaly",
                    "lead_months": 1,
                },
                "data_sources_used": [
                    {"source_id": "gee_modis_snow_v61", "version": "v20190101"},
                    {"source_id": "gee_era5_land_monthly", "version": "v20190101"},
                ],
                "model_version": "geoharvest_ai_e09_v1",
                "activated_experts": ["atmospheric", "satellite", "dynamical_seas5"],
                "expert_weights": {
                    "atmospheric": 0.55,
                    "satellite": 0.25,
                    "dynamical_seas5": 0.20,
                },
                "summary_answer": (
                    "Strong positive snow-cover anomaly expected across Zanskar 4000-5000m."
                ),
                "latency_ms": 142.5,
                "predictions": [
                    PredictionCreate(
                        model_version="geoharvest_ai_e09_v1",
                        issuance_date=date(2019, 1, 1),
                        target_date=date(2019, 2, 1),
                        lead_months=1,
                        unit_id="Zanskar_4000_5000",
                        subregion="Zanskar",
                        target_variable="snow_cover_anomaly",
                        combined_pred=2.5,
                        lower_bound=0.5,
                        upper_bound=6.0,
                        expert_weights={"atmospheric": 0.6, "satellite": 0.4},
                        expert_predictions={"atmospheric": 2.7, "satellite": 2.2},
                    ).model_dump(mode="json"),
                    PredictionCreate(
                        model_version="geoharvest_ai_e09_v1",
                        issuance_date=date(2025, 12, 1),
                        target_date=date(2027, 2, 1),
                        lead_months=14,
                        unit_id="Zanskar_4000_5000",
                        subregion="Zanskar",
                        target_variable="snow_cover_anomaly",
                        combined_pred=0.4,
                        lower_bound=-0.6,
                        upper_bound=1.4,
                        expert_weights={"atmospheric": 0.6, "satellite": 0.4},
                        expert_predictions={"atmospheric": 0.5, "satellite": 0.25},
                    ).model_dump(mode="json"),
                ],
            },
        )
        assert create_q.status_code == 201, create_q.text
        query_record = create_q.json()
        assert len(query_record["prediction_ids"]) == 2

        # Verify pending predictions against synthetic cube
        verify_resp = client.post(
            "/api/v1/observatory/accuracy/verify",
            json={"cube_path": str(observatory_cube_path)},
        )
        assert verify_resp.status_code == 200, verify_resp.text
        v_data = verify_resp.json()
        assert v_data["checked"] == 2
        assert v_data["verified"] == 1
        assert v_data["still_pending"] == 1

        # Check /accuracy scoreboard
        acc_resp = client.get(
            "/api/v1/observatory/accuracy?subregion=Zanskar&target_variable=snow_cover_anomaly"
        )
        assert acc_resp.status_code == 200
        acc = acc_resp.json()
        assert acc["total_predictions"] == 2
        assert acc["verified_count"] == 1
        assert acc["pending_count"] == 1
        assert acc["rmse"] is not None and acc["rmse"] >= 0.0
        assert acc["mae"] is not None and acc["mae"] >= 0.0
        assert acc["empirical_coverage"] in (0.0, 1.0)
        assert "atmospheric" in acc["per_expert_mae"]
        assert "satellite" in acc["per_expert_mae"]

        verified_rec = next(
            r for r in acc["records"] if r["verification_status"] == "verified"
        )
        assert verified_rec["realized_value"] is not None
        assert abs(
            verified_rec["abs_error"]
            - abs(verified_rec["realized_value"] - verified_rec["combined_pred"])
        ) < 1e-5

        # Check searchable /queries log reflects updated verification summary
        q_resp = client.get("/api/v1/observatory/queries?search=Zanskar")
        assert q_resp.status_code == 200
        q_list = q_resp.json()
        assert len(q_list) == 1
        assert q_list[0]["verification_summary"]["verified"] == 1
        assert q_list[0]["verification_summary"]["pending"] == 1
    finally:
        app.dependency_overrides.pop(get_observatory_store, None)
        app.dependency_overrides.pop(get_observatory_scheduler, None)


# ---------------------------------------------------------------------------
# 6. Observatory AOI Selection, Default Ladakh GeoJSON & Frozen Data Catalog
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_observatory_aoi_default_ladakh_selection_upload_and_download_wiring(
    isolated_store: ObservatoryStore,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Default AOI uses configs/aois/ladakh.geojson; selecting/uploading flows into downloads."""
    import json

    from backend.app.dependencies.config import settings

    aois_tmp = tmp_path / "aois"
    aois_tmp.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(settings, "aois_dir", aois_tmp)

    async def _fake_provider_download(
        obs_meta: dict[str, Any], destination: Path
    ) -> dict[str, Any]:
        destination.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(
            {"aoi_id": obs_meta.get("aoi_id"), "bbox": obs_meta.get("bbox")}
        ).encode("utf-8")
        destination.write_bytes(payload)
        return {"output_path": str(destination), "bytes_written": len(payload)}

    monkeypatch.setattr(observatory_bridge, "execute_provider_download", _fake_provider_download)

    app.dependency_overrides[get_observatory_store] = lambda: isolated_store
    try:
        client = TestClient(app)

        # 1. Default AOI resolves to configs/aois/ladakh.geojson with exact bounds
        aois_resp = client.get("/api/v1/observatory/aois")
        assert aois_resp.status_code == 200, aois_resp.text
        aoi_state = aois_resp.json()
        assert aoi_state["active_aoi_id"] == "default_ladakh"
        active = aoi_state["active_aoi"]
        assert active["is_default"] is True
        assert active["area_km2"] > 200_000.0
        assert active["bbox"] == pytest.approx([72.51277, 32.25944, 80.419054, 37.08942], abs=1e-4)

        geojson_resp = client.get("/api/v1/observatory/aoi/geojson")
        assert geojson_resp.status_code == 200
        gj = geojson_resp.json()
        assert gj["geojson"]["type"] == "FeatureCollection"
        assert gj["geojson"]["features"][0]["geometry"]["type"] in ("Polygon", "MultiPolygon")

        # 2. Upload a custom Zanskar GeoJSON AOI -> saved to aois_dir & set active
        zanskar_gj = {
            "type": "FeatureCollection",
            "features": [
                {
                    "type": "Feature",
                    "properties": {"name": "Zanskar Sub-Basin"},
                    "geometry": {
                        "type": "Polygon",
                        "coordinates": [
                            [
                                [76.2, 33.1],
                                [77.4, 33.1],
                                [77.4, 34.0],
                                [76.2, 34.0],
                                [76.2, 33.1],
                            ]
                        ],
                    },
                }
            ],
        }
        up_resp = client.post(
            "/api/v1/observatory/aoi/upload",
            files={
                "file": (
                    "zanskar_test.geojson",
                    json.dumps(zanskar_gj).encode("utf-8"),
                    "application/geo+json",
                )
            },
            data={"name": "Zanskar Sub-Basin"},
        )
        assert up_resp.status_code == 201, up_resp.text
        up_state = up_resp.json()
        uploaded_id = up_state["active_aoi_id"]
        assert uploaded_id.startswith("aoi_")
        assert up_state["active_aoi"]["name"] == "Zanskar Sub-Basin"
        assert up_state["active_aoi"]["bbox"] == pytest.approx([76.2, 33.1, 77.4, 34.0], abs=1e-4)
        assert (aois_tmp / f"{uploaded_id}.geojson").is_file()

        # 3. Enqueue download without explicit bbox -> automatically uses active uploaded AOI
        dl_resp = client.post(
            "/api/v1/observatory/sources/cds_era5_land_monthly/download",
            json={
                "date_start": "2024-01-01",
                "date_end": "2024-06-01",
                "dataset_version": "v20240601_zanskar",
                "destination_dir": str(tmp_path / "dl_zanskar"),
            },
        )
        assert dl_resp.status_code == 200, dl_resp.text
        dl_data = dl_resp.json()
        assert dl_data["aoi_id"] == uploaded_id
        assert dl_data["aoi_name"] == "Zanskar Sub-Basin"
        assert dl_data["bbox"] == pytest.approx([76.2, 33.1, 77.4, 34.0], abs=1e-4)

        job_detail = client.get(f"/api/jobs/{dl_data['job_id']}").json()
        obs_meta = job_detail["job_metadata"]["observatory"]
        assert obs_meta["aoi_id"] == uploaded_id
        assert obs_meta["aoi"]["type"] == "Polygon"
        assert obs_meta["bbox"] == pytest.approx([76.2, 33.1, 77.4, 34.0], abs=1e-4)

        # 4. Switch back to default Ladakh AOI & verify 404 on unknown AOI
        sel_resp = client.put("/api/v1/observatory/aoi", json={"aoi_id": "default_ladakh"})
        assert sel_resp.status_code == 200
        assert sel_resp.json()["active_aoi_id"] == "default_ladakh"

        bad_resp = client.put("/api/v1/observatory/aoi", json={"aoi_id": "nonexistent_aoi"})
        assert bad_resp.status_code == 404
    finally:
        app.dependency_overrides.pop(get_observatory_store, None)


@pytest.mark.unit
def test_frozen_five_category_catalog_and_non_destructive_v1_upgrade(tmp_path: Path) -> None:
    """Verify 5-category frozen catalog seeding and non-destructive upgrade of pre-v2 SQLite DB."""
    import sqlite3

    # 1. Fresh DB gets all 5 frozen categories + postponed entries
    fresh_store = ObservatoryStore(
        db_path=tmp_path / "fresh_v2.db",
        seed_path=SEED_YAML,
        ontology_path=ONTOLOGY_YAML,
    )
    by_id = {s.source_id: s for s in fresh_store.list_sources(include_disabled=True)}

    categories = {s.extra_params.get("category") for s in by_id.values()}
    assert {
        "primary_training",
        "satellite_validation",
        "physics_agents",
        "ground_observations",
        "scientific_knowledge",
        "postponed",
    }.issubset(categories)

    # Verify key frozen catalog entries & invariants
    assert by_id["cds_era5_land_monthly"].asset_id == "reanalysis-era5-land-monthly-means"
    assert (
        by_id["cds_era5_pressure_levels"].asset_id
        == "reanalysis-era5-pressure-levels-monthly-means"
    )
    assert by_id["nasa_viirs_noaa20_snow"].asset_id == "VJ110A1.002"
    assert by_id["nasa_viirs_noaa21_snow"].asset_id == "VJ210A1.002"
    assert by_id["nasa_viirs_noaa20_lst"].asset_id == "VJ121A1D/N.002"
    assert by_id["nasa_viirs_noaa21_lst"].asset_id == "VJ221A1D/N.002"
    assert by_id["gee_copernicus_dem_glo30"].asset_id == "COPERNICUS/DEM/GLO30_2024_1"
    assert by_id["cds_era5_land_hourly_physics"].temporal_cadence == "hourly"
    assert by_id["ladakh_cryo_ground_instruments"].requires_spatial_aggregation is True
    assert by_id["scientific_knowledge_corpus"].extra_params["category"] == "scientific_knowledge"
    assert by_id["postponed_gpm_imerg"].enabled is False
    assert by_id["postponed_icesat2"].enabled is False

    # 2. Simulate pre-v2 DB (only 1 legacy source, catalog_initialized set, no catalog_version)
    legacy_db = tmp_path / "legacy_v1.db"
    v1_store = ObservatoryStore(db_path=legacy_db, seed_path=None, ontology_path=ONTOLOGY_YAML)
    v1_store.create_source(
        DataSourceCreate(
            source_id="gee_modis_snow_v61",
            name="User Custom MODIS Name",
            provider="google_earth_engine",
            asset_id="MODIS/061/MOD10A1",
            variables=["snow_cover_pct", "ndsi", "cloud_fraction"],
            spatial_resolution="500 m",
            temporal_cadence="daily",
            archive_start_date=date(2000, 2, 24),
            extra_params={"custom_flag": True},
        )
    )
    with sqlite3.connect(legacy_db) as conn:
        conn.execute("INSERT OR IGNORE INTO observatory_settings VALUES ('catalog_initialized')")

    upgraded = ObservatoryStore(db_path=legacy_db, seed_path=SEED_YAML, ontology_path=ONTOLOGY_YAML)
    upgraded_by_id = {s.source_id: s for s in upgraded.list_sources(include_disabled=True)}
    assert "cds_era5_land_monthly" in upgraded_by_id
    assert "gee_copernicus_dem_glo30" in upgraded_by_id
    # User's custom name and custom extra_params key must remain intact
    modis = upgraded_by_id["gee_modis_snow_v61"]
    assert modis.name == "User Custom MODIS Name"
    assert modis.extra_params.get("custom_flag") is True
    assert modis.extra_params.get("category") == "satellite_validation"
    assert upgraded.get_setting("catalog_version") == "2.0.0"

    # Deleting a source after v2 upgrade must persist across restarts
    upgraded.delete_source("postponed_cmip6")
    reopened = ObservatoryStore(db_path=legacy_db, seed_path=SEED_YAML, ontology_path=ONTOLOGY_YAML)
    reopened_ids = {s.source_id for s in reopened.list_sources(include_disabled=True)}
    assert "postponed_cmip6" not in reopened_ids
