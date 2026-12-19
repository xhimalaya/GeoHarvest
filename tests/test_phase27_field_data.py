"""Phase 2.7 acceptance & anti-leakage tests: field ingestion, partitioning & Observatory API."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from backend.app.api.observatory import get_observatory_store
from backend.app.main import app
from fastapi.testclient import TestClient

from geoharvest_ai.data import (
    CORE_VARIABLES,
    generate_synthetic_ladakh_cube,
    open_cube_zarr_v3,
    write_cube_zarr_v3,
)
from geoharvest_ai.data.field_ingest import (
    FieldParseRequest,
    convert_to_canonical_unit,
    normalize_timestamp_utc,
    parse_field_data,
)
from geoharvest_ai.ops import ObservatoryStore, compare_field_against_cube

REPO_ROOT = Path(__file__).resolve().parent.parent
SEED_YAML = REPO_ROOT / "configs" / "data_sources.yaml"
ONTOLOGY_YAML = REPO_ROOT / "configs" / "physical_ontology.yaml"


@pytest.fixture(scope="module")
def phase27_cube_path(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Create a deterministic Phase 1 Zarr v3 Ladakh cube for field-vs-cube comparison tests."""
    cube_dir = tmp_path_factory.mktemp("phase27_cube") / "ladakh_p27.zarr"
    generate_synthetic_ladakh_cube(cube_dir, start="2020-01-01", end="2025-12-01", seed=42)
    return cube_dir


@pytest.fixture
def isolated_store(tmp_path: Path) -> ObservatoryStore:
    """Create an isolated SQLite ObservatoryStore for each test."""
    return ObservatoryStore(
        db_path=tmp_path / "observatory_p27.db",
        seed_path=SEED_YAML,
        ontology_path=ONTOLOGY_YAML,
    )


# ---------------------------------------------------------------------------
# 1. Labelled Free-Text Parsing, Unit Standardization & UTC Normalization
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_labelled_text_parsing_and_exact_standardization() -> None:
    """Parse labelled Ladakh AWS observation and verify exact SI/UTC standardization."""
    sample = "2025-01-15 09:00, station=Leh, air temperature=-6 C, wind speed=18 km/h, RH=70%"

    # Unconfirmed timezone MUST flag timezone_assumed_requires_confirmation
    unconfirmed = parse_field_data(
        FieldParseRequest(
            content=sample,
            input_format="auto",
            instrument_type="aws",
            default_timezone="Asia/Kolkata",
            timezone_confirmed=False,
        )
    )
    assert unconfirmed.detected_format == "labelled_text"
    assert unconfirmed.timezone_assumed_requires_confirmation is True
    assert "timezone_assumed_requires_confirmation" in unconfirmed.warnings

    # Confirmed timezone clears confirmation flag and produces exact standardized values
    report = parse_field_data(
        FieldParseRequest(
            content=sample,
            input_format="labelled_text",
            instrument_type="aws",
            default_timezone="Asia/Kolkata",
            timezone_confirmed=True,
        )
    )
    assert report.timezone_assumed_requires_confirmation is False
    assert report.blocking_errors == []
    assert report.invalid_count == 0
    assert report.valid_count == 3
    assert report.total_rows == 3
    assert report.stations == ["Leh"]
    assert report.date_start_utc == "2025-01-15T03:30:00Z"
    assert report.date_end_utc == "2025-01-15T03:30:00Z"

    by_param = {obs.parameter: obs for obs in report.observations}
    assert set(by_param.keys()) == {"air_temp_c", "wind_ms", "rh_pct"}

    assert by_param["air_temp_c"].station_id == "Leh"
    assert by_param["air_temp_c"].subregion == "Leh"
    assert by_param["air_temp_c"].standard_value == pytest.approx(-6.0)
    assert by_param["air_temp_c"].standard_unit == "°C"
    assert by_param["air_temp_c"].observed_at_utc == "2025-01-15T03:30:00Z"

    assert by_param["wind_ms"].standard_value == pytest.approx(5.0)
    assert by_param["wind_ms"].standard_unit == "m/s"
    assert by_param["wind_ms"].observed_at_utc == "2025-01-15T03:30:00Z"

    assert by_param["rh_pct"].standard_value == pytest.approx(70.0)
    assert by_param["rh_pct"].standard_unit == "%"
    assert by_param["rh_pct"].observed_at_utc == "2025-01-15T03:30:00Z"

    assert any("18 km/h -> 5 m/s" in note for note in report.unit_conversions)

    # Verify deterministic unit conversions across temperature, wind, pressure, depth, height, rad
    assert convert_to_canonical_unit("air_temp_c", 273.15, "K")[0] == pytest.approx(0.0)
    assert convert_to_canonical_unit("air_temp_c", 32.0, "°F")[0] == pytest.approx(0.0)
    assert convert_to_canonical_unit("wind_ms", 10.0, "mph")[0] == pytest.approx(4.4704)
    assert convert_to_canonical_unit("wind_ms", 10.0, "knots")[0] == pytest.approx(5.14444)
    assert convert_to_canonical_unit("pressure_hpa", 67000.0, "Pa")[0] == pytest.approx(670.0)
    assert convert_to_canonical_unit("pressure_hpa", 67.0, "kPa")[0] == pytest.approx(670.0)
    assert convert_to_canonical_unit("snow_depth_cm", 250.0, "mm")[0] == pytest.approx(25.0)
    assert convert_to_canonical_unit("snow_depth_cm", 1.2, "m")[0] == pytest.approx(120.0)
    assert convert_to_canonical_unit("snow_depth_cm", 10.0, "in")[0] == pytest.approx(25.4)
    assert convert_to_canonical_unit("cloud_base_height_m", 10000.0, "ft")[0] == pytest.approx(
        3048.0
    )
    assert convert_to_canonical_unit("elevation_m", 3.5, "km")[0] == pytest.approx(3500.0)
    assert convert_to_canonical_unit("solar_rad_wm2", 0.85, "kW/m2")[0] == pytest.approx(850.0)

    # Explicit offset timestamp does NOT assume timezone
    iso_explicit, assumed = normalize_timestamp_utc("2025-01-15T09:00:00+05:30", "UTC")
    assert iso_explicit == "2025-01-15T03:30:00Z"
    assert assumed is False


# ---------------------------------------------------------------------------
# 2. CSV/TXT Multi-Instrument Parsing & Quality / Ambiguity Diagnostics
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_multi_instrument_csv_txt_parsing_and_diagnostics(
    isolated_store: ObservatoryStore,
) -> None:
    """Verify all 8 instrument categories, ambiguity/missing-unit/bound/duplicate diagnostics."""
    # Multi-instrument CSV covering AWS, snow_survey, water_sensor, air_quality,
    # ceilometer, radiation_sensor, ground_thermal, plus ambiguous 'temp', missing unit,
    # invalid RH=145%, and within-batch duplicate row.
    csv_payload = "\n".join(
        [
            "timestamp,station,T_air,temp,RH,wind speed (km/h),pressure_pa,precip_mm,"
            "snow_depth_mm,snow_presence,snow_cover_pct,stream_discharge_m3s,water_level_m,"
            "water_temp_c,pm25_ugm3,cloud_base_height_m,solar_rad_wm2,lst_c,soil_temp_c,"
            "lat,lon,elev_m",
            "2025-01-15 09:00,Leh,-6.0,-5.5,70%,18,67000,2.5,240,continuous,85,12.4,1.35,"
            "1.5,14.2,2400,480,-9.2,-3.1,34.1526,77.5771,3505",
            "2025-01-15 10:00,Leh,-4.5,-4.0,145%,14.4,67100,0.0,-50,patchy,80,12.8,1.40,"
            "1.8,-3.0,2500,520,-6.0,-2.5,34.1526,77.5771,3505",
            # Duplicate of row 1 timestamp + station -> duplicates for every mapped parameter
            "2025-01-15 09:00,Leh,-6.0,-5.5,70%,18,67000,2.5,240,continuous,85,12.4,1.35,"
            "1.5,14.2,2400,480,-9.2,-3.1,34.1526,77.5771,3505",
        ]
    )

    report = parse_field_data(
        FieldParseRequest(
            content=csv_payload,
            input_format="csv",
            instrument_type="aws",
            default_timezone="Asia/Kolkata",
            timezone_confirmed=True,
        )
    )

    # 1. Ambiguous bare 'temp' column detected with all 4 thermal candidates
    ambig_by_col = {a.raw_column: a for a in report.ambiguous_columns}
    assert "temp" in ambig_by_col
    assert ambig_by_col["temp"].reason == "ambiguous_match"
    assert set(ambig_by_col["temp"].candidate_parameters) == {
        "air_temp_c",
        "lst_c",
        "water_temp_c",
        "soil_temp_c",
    }

    # 2. Missing units detected for bare 'T_air' (numeric values had no °C suffix)
    missing_cols = {m.raw_column for m in report.missing_units}
    assert "T_air" in missing_cols

    # 3. Invalid measurements detected: RH=145%, snow_depth=-5 cm, pm25=-3.0
    inv_params = {inv.parameter for inv in report.invalid_measurements}
    assert {"rh_pct", "snow_depth_cm", "pm25_ugm3"}.issubset(inv_params)

    # 4. Within-batch duplicates detected on row 3
    assert report.duplicate_count > 0
    assert any(
        d.source == "within_batch" and d.station_id == "Leh" and d.parameter == "wind_ms"
        for d in report.duplicate_observations
    )

    # 5. Standardized values across all non-GPS instrument categories present in summary_stats
    expected_params = {
        "air_temp_c",
        "rh_pct",
        "pressure_hpa",
        "wind_ms",
        "precip_mm",
        "snow_depth_cm",
        "snow_presence",
        "snow_cover_pct",
        "stream_discharge_m3s",
        "water_level_m",
        "water_temp_c",
        "pm25_ugm3",
        "cloud_base_height_m",
        "solar_rad_wm2",
        "lst_c",
        "soil_temp_c",
    }
    assert expected_params.issubset(set(report.summary_stats.keys()))
    assert report.summary_stats["pressure_hpa"].min == pytest.approx(670.0)
    assert report.summary_stats["snow_depth_cm"].mean == pytest.approx(24.0)
    assert report.summary_stats["wind_ms"].max == pytest.approx(5.0)
    # Invalid RH=145% excluded from summary_stats numeric range
    assert report.summary_stats["rh_pct"].max == pytest.approx(70.0)
    assert report.summary_stats["rh_pct"].flagged_count >= 2

    # 6. Resolve ambiguity via column_overrides + unit_overrides
    resolved = parse_field_data(
        FieldParseRequest(
            content="timestamp,station,temp,T_air\n2025-01-16 09:00,Leh,-5.0,-6.0\n",
            input_format="csv",
            default_timezone="UTC",
            timezone_confirmed=True,
            column_overrides={"temp": "lst_c"},
            unit_overrides={"temp": "°C", "T_air": "°C"},
        )
    )
    assert resolved.ambiguous_columns == []
    assert resolved.missing_units == []
    assert set(resolved.summary_stats.keys()) == {"lst_c", "air_temp_c"}

    # 7. GPS instrument CSV + invalid latitude outside [-90, 90]
    gps_report = parse_field_data(
        FieldParseRequest(
            content=(
                "timestamp,station,lat,lon,elev_ft\n"
                "2025-01-15T06:00:00Z,Padum,33.466,76.882,12000\n"
                "2025-01-15T07:00:00Z,Padum,95.2,76.882,12000\n"
            ),
            input_format="csv",
            instrument_type="gps",
            default_timezone="UTC",
            timezone_confirmed=True,
        )
    )
    assert set(gps_report.summary_stats.keys()) == {"latitude", "longitude", "elevation_m"}
    assert gps_report.summary_stats["elevation_m"].mean == pytest.approx(3657.6)
    assert any(inv.parameter == "latitude" for inv in gps_report.invalid_measurements)

    # 8. TXT TSV delimited table + existing-store duplicate detection
    tsv_text = (
        "timestamp\tstation\tair_temp_c\trh_pct\n"
        "2025-02-01 09:00\tDiskit\t-8.5\t62\n"
    )
    tsv_report = parse_field_data(
        FieldParseRequest(
            content=tsv_text,
            input_format="txt",
            instrument_type="aws",
            default_timezone="Asia/Kolkata",
            timezone_confirmed=True,
        )
    )
    assert tsv_report.detected_format == "txt"
    assert tsv_report.valid_count == 2
    isolated_store.ingest_field_dataset(
        name="Nubra TSV Batch",
        purpose="analysis_only",
        report=tsv_report,
    )
    # Re-parsing identical TSV against store detects existing_store duplicates
    reparse = parse_field_data(
        FieldParseRequest(
            content=tsv_text,
            input_format="txt",
            instrument_type="aws",
            default_timezone="Asia/Kolkata",
            timezone_confirmed=True,
        ),
        existing_keys=isolated_store.get_existing_field_observation_keys(),
    )
    assert reparse.duplicate_count == 2
    assert all(d.source == "existing_store" for d in reparse.duplicate_observations)


# ---------------------------------------------------------------------------
# 3. Strict 4-Purpose Anti-Leakage Partitioning & Future-Mutation Invariance
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_four_purpose_anti_leakage_partitioning_and_mutation_invariance(
    isolated_store: ObservatoryStore,
    phase27_cube_path: Path,
    tmp_path: Path,
) -> None:
    """Verify strict purpose isolation, temporal cutoff, auto-registration & mutation invariance."""
    purposes_and_rows = [
        (
            "training",
            "Leh Training AWS",
            "timestamp,station,air_temp_c,elev_m\n"
            "2022-01-15T06:00:00Z,Leh,-7.5,3505\n"
            "2022-02-15T06:00:00Z,Leh,-4.2,3505\n"
            "2023-03-15T06:00:00Z,Leh,2.1,3505\n",
        ),
        (
            "calibration",
            "Nubra Calibration AWS",
            "timestamp,station,air_temp_c,elev_m\n"
            "2022-01-15T06:00:00Z,Nubra,-9.0,3200\n"
            "2023-06-15T06:00:00Z,Nubra,15.5,3200\n",
        ),
        (
            "validation",
            "Zanskar Validation Holdout",
            "timestamp,station,air_temp_c,elev_m\n"
            "2022-01-15T06:00:00Z,Zanskar,-14.0,3650\n"
            "2024-01-15T06:00:00Z,Zanskar,-16.2,3650\n",
        ),
        (
            "analysis_only",
            "Changthang Exploratory Survey",
            "timestamp,station,air_temp_c,elev_m\n"
            "2022-01-15T06:00:00Z,Changthang,-18.0,4300\n",
        ),
    ]

    created_ids: dict[str, str] = {}
    for purpose, name, csv_txt in purposes_and_rows:
        rep = parse_field_data(
            FieldParseRequest(
                content=csv_txt,
                input_format="csv",
                instrument_type="aws",
                default_timezone="UTC",
                timezone_confirmed=True,
            )
        )
        ds = isolated_store.ingest_field_dataset(
            name=name,
            purpose=purpose,  # type: ignore[arg-type]
            report=rep,
        )
        created_ids[purpose] = ds.dataset_id

    # 1. Auto-registration into Observatory Data Sources
    sources = isolated_store.list_sources()
    field_sources = [s for s in sources if s.provider == "field_observation"]
    assert len(field_sources) == 4
    assert all(s.requires_spatial_aggregation is True for s in field_sources)
    enriched = isolated_store.list_sources_with_coverage(cube_path=phase27_cube_path)
    field_cov = [s for s in enriched if s.provider == "field_observation"]
    assert all(s.local_start_date is not None and s.local_end_date is not None for s in field_cov)

    # 2. Strict purpose isolation + temporal cutoff <= 2022-12-31T23:59:59Z
    cutoff_t0 = "2022-12-31T23:59:59Z"
    train_obs = isolated_store.get_training_field_observations(cutoff_utc=cutoff_t0)
    assert len(train_obs) == 2
    assert all(o.purpose == "training" for o in train_obs)
    assert all(o.observed_at_utc <= cutoff_t0 for o in train_obs)

    calib_obs = isolated_store.get_calibration_field_observations(cutoff_utc=cutoff_t0)
    assert len(calib_obs) == 1
    assert all(o.purpose == "calibration" for o in calib_obs)
    assert all(o.observed_at_utc <= cutoff_t0 for o in calib_obs)

    val_obs = isolated_store.get_validation_field_observations()
    assert len(val_obs) == 2
    assert all(o.purpose == "validation" for o in val_obs)

    # 3. Validation lock prevents silent purpose mutation until explicit force_unlock + reason
    val_id = created_ids["validation"]
    isolated_store.lock_field_dataset_purpose(val_id)
    with pytest.raises(ValueError, match="locked"):
        isolated_store.update_field_dataset_purpose(val_id, "training", reason="")

    # 4. MANDATORY ANTI-LEAKAGE MUTATION TEST (corrupt future timestamps > t0)
    baseline_train_json = json.dumps(
        [o.model_dump(mode="json") for o in train_obs], sort_keys=True
    )
    baseline_calib_json = json.dumps(
        [o.model_dump(mode="json") for o in calib_obs], sort_keys=True
    )
    baseline_cmp = compare_field_against_cube(
        isolated_store,
        phase27_cube_path,
        dataset_id=created_ids["training"],
        parameter="air_temp_c",
        cutoff_utc=cutoff_t0,
    )
    baseline_cmp_json = baseline_cmp.model_dump_json()

    # Corrupt future field observations (> cutoff_t0) and add new future validation/training rows
    future_rep = parse_field_data(
        FieldParseRequest(
            content=(
                "timestamp,station,air_temp_c,elev_m\n"
                "2024-01-15T06:00:00Z,Leh,54.9,3505\n"
                "2025-01-15T06:00:00Z,Leh,-64.9,3505\n"
            ),
            input_format="csv",
            instrument_type="aws",
            default_timezone="UTC",
            timezone_confirmed=True,
        )
    )
    isolated_store.ingest_field_dataset(
        name="Future Corrupted Training Batch",
        purpose="training",
        report=future_rep,
    )
    # Also mutate future timestamps > 2022-12-01 in a copy of the Zarr cube by +1e6
    ds_mut = open_cube_zarr_v3(phase27_cube_path).load()
    future_mask = pd.DatetimeIndex(ds_mut.coords["time"].values) > pd.Timestamp("2022-12-01")
    assert int(np.sum(future_mask)) > 0
    for var_name in CORE_VARIABLES:
        arr = ds_mut[var_name].to_numpy().copy()
        arr[future_mask, :] = arr[future_mask, :] + 1_000_000.0
        ds_mut[var_name] = (("time", "unit_id"), arr)
    mut_cube_path = tmp_path / "ladakh_p27_future_mutated.zarr"
    write_cube_zarr_v3(ds_mut, mut_cube_path)

    mutated_train = isolated_store.get_training_field_observations(cutoff_utc=cutoff_t0)
    mutated_calib = isolated_store.get_calibration_field_observations(cutoff_utc=cutoff_t0)
    mutated_cmp = compare_field_against_cube(
        isolated_store,
        mut_cube_path,
        dataset_id=created_ids["training"],
        parameter="air_temp_c",
        cutoff_utc=cutoff_t0,
    )

    assert json.dumps([o.model_dump(mode="json") for o in mutated_train], sort_keys=True) == (
        baseline_train_json
    )
    assert json.dumps([o.model_dump(mode="json") for o in mutated_calib], sort_keys=True) == (
        baseline_calib_json
    )
    normalized_mut_cmp = mutated_cmp.model_copy(update={"cube_path": str(phase27_cube_path)})
    assert normalized_mut_cmp.model_dump_json() == baseline_cmp_json


# ---------------------------------------------------------------------------
# 4. End-to-End FastAPI Parse -> Ingest -> Datasets -> Purpose -> Compare -> Delete
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_fastapi_field_data_parse_ingest_purpose_compare_workflow(
    isolated_store: ObservatoryStore,
    phase27_cube_path: Path,
) -> None:
    """Exercise all /api/v1/observatory/field-data endpoints end-to-end against Zarr v3 cube."""
    app.dependency_overrides[get_observatory_store] = lambda: isolated_store
    try:
        client = TestClient(app)

        csv_bytes = (
            b"timestamp,station,air temperature,wind speed (km/h),RH,elev_m\n"
            b"2023-01-15 09:00,Leh,-8.0 C,18,68%,3505\n"
            b"2023-02-15 09:00,Leh,-5.5 C,14.4,64%,3505\n"
            b"2023-03-15 09:00,Leh,1.2 C,10.8,52%,3505\n"
        )

        # 1. Dry-run multipart CSV parse with unconfirmed timezone
        parse_resp = client.post(
            "/api/v1/observatory/field-data/parse",
            files={"file": ("leh_winter_2023.csv", csv_bytes, "text/csv")},
            data={
                "instrument_type": "aws",
                "default_timezone": "Asia/Kolkata",
                "timezone_confirmed": "false",
            },
        )
        assert parse_resp.status_code == 200, parse_resp.text
        parsed = parse_resp.json()
        assert parsed["detected_format"] == "csv"
        assert parsed["timezone_assumed_requires_confirmation"] is True
        assert parsed["total_rows"] == 9
        assert parsed["valid_count"] == 9
        # Dry-run MUST NOT persist anything
        assert client.get("/api/v1/observatory/field-data/datasets").json() == []

        # 2. Reject /ingest when timezone_confirmed=False on offset-naive timestamps
        reject_resp = client.post(
            "/api/v1/observatory/field-data/ingest",
            files={"file": ("leh_winter_2023.csv", csv_bytes, "text/csv")},
            data={
                "name": "Leh Winter 2023 AWS",
                "purpose": "validation",
                "instrument_type": "aws",
                "default_timezone": "Asia/Kolkata",
                "timezone_confirmed": "false",
            },
        )
        assert reject_resp.status_code == 422
        assert "timezone" in reject_resp.json()["detail"].lower()

        # 3. Commit with timezone_confirmed=True
        ingest_resp = client.post(
            "/api/v1/observatory/field-data/ingest",
            files={"file": ("leh_winter_2023.csv", csv_bytes, "text/csv")},
            data={
                "name": "Leh Winter 2023 AWS",
                "purpose": "validation",
                "instrument_type": "aws",
                "default_timezone": "Asia/Kolkata",
                "timezone_confirmed": "true",
            },
        )
        assert ingest_resp.status_code == 201, ingest_resp.text
        ds = ingest_resp.json()
        ds_id = ds["dataset_id"]
        assert ds["purpose"] == "validation"
        assert ds["valid_row_count"] == 9
        assert ds["stations"] == ["Leh"]
        assert ds["date_start_utc"] == "2023-01-15T03:30:00Z"

        # 4. List datasets & verify auto-registered DataSource appears in /sources
        ds_list = client.get("/api/v1/observatory/field-data/datasets").json()
        assert len(ds_list) == 1
        assert ds_list[0]["dataset_id"] == ds_id

        sources = client.get("/api/v1/observatory/sources").json()
        linked = [s for s in sources if s["source_id"] == ds["linked_source_id"]]
        assert len(linked) == 1
        assert linked[0]["provider"] == "field_observation"
        assert linked[0]["requires_spatial_aggregation"] is True

        # 5. Compare station monthly means against synthetic Phase 1 Zarr v3 cube
        cmp_resp = client.get(
            f"/api/v1/observatory/field-data/datasets/{ds_id}/compare",
            params={"parameter": "air_temp_c", "cube_path": str(phase27_cube_path)},
        )
        assert cmp_resp.status_code == 200, cmp_resp.text
        cmp_data = cmp_resp.json()
        assert cmp_data["matched_unit_id"] == "Leh_3000_4000"
        assert cmp_data["matched_subregion"] == "Leh"
        assert cmp_data["matched_elevation_band_m"] == [3000, 4000]
        assert cmp_data["spatial_support_compatible"] is True
        assert "point_aws" in cmp_data["support_note"]
        assert cmp_data["n_paired_months"] == 3
        assert cmp_data["bias"] is not None
        assert cmp_data["rmse"] is not None and cmp_data["rmse"] >= 0.0
        assert cmp_data["mae"] is not None and cmp_data["mae"] >= 0.0
        assert cmp_data["correlation"] is not None
        assert len(cmp_data["series"]) == 3

        # 6. Purpose update with audit logging + lock protection
        patch_resp = client.patch(
            f"/api/v1/observatory/field-data/datasets/{ds_id}/purpose",
            json={"purpose": "calibration", "reason": "Move 2023 Leh AWS to bias calibration"},
        )
        assert patch_resp.status_code == 200, patch_resp.text
        patch_body = patch_resp.json()
        assert patch_body["dataset"]["purpose"] == "calibration"
        assert patch_body["audit"]["old_purpose"] == "validation"
        assert patch_body["audit"]["new_purpose"] == "calibration"

        # Switch back to validation, lock it, and verify HTTP 409 guard
        client.patch(
            f"/api/v1/observatory/field-data/datasets/{ds_id}/purpose",
            json={"purpose": "validation", "reason": "Restore validation holdout"},
        )
        isolated_store.lock_field_dataset_purpose(ds_id)
        blocked_patch = client.patch(
            f"/api/v1/observatory/field-data/datasets/{ds_id}/purpose",
            json={"purpose": "training", "reason": "Attempt silent unlock"},
        )
        assert blocked_patch.status_code == 409

        # 7. Delete locked dataset safely archives it
        del_resp = client.delete(f"/api/v1/observatory/field-data/datasets/{ds_id}")
        assert del_resp.status_code == 200
        assert del_resp.json() == {"dataset_id": ds_id, "action": "archived"}
        assert client.get("/api/v1/observatory/field-data/datasets").json() == []
    finally:
        app.dependency_overrides.pop(get_observatory_store, None)
