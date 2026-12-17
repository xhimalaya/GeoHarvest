"""Phase 0 + Phase 1 edge-case, stress, and pre-Phase 2 physical regime test suite."""

from __future__ import annotations

import ast
import copy
import re
from datetime import date
from pathlib import Path

import dask.array as da
import numpy as np
import pandas as pd
import pytest
import zarr
from zarr.core.metadata import ArrayV3Metadata

from geoharvest_ai.contracts import (
    ExpertForecast,
    NeuronInput,
    NeuronOutput,
    SpatialUnit,
)
from geoharvest_ai.data import (
    CORE_VARIABLES,
    LADAKH_SUBREGIONS,
    build_default_ladakh_spatial_units,
    compute_standardized_anomalies,
    generate_synthetic_ladakh_cube,
    open_cube_zarr_v3,
    write_cube_zarr_v3,
)
from geoharvest_ai.neurons import SensorQCNeuron

REPO_ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="module")
def stress_cube_path(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Generate a chunked Zarr v3 synthetic Ladakh cube for Phase 0+1 stress tests."""
    cube_dir = tmp_path_factory.mktemp("phase01_stress") / "ladakh_chunked.zarr"
    ds = generate_synthetic_ladakh_cube(cube_dir, start="1981-01-01", end="2025-12-01", seed=42)
    write_cube_zarr_v3(ds, cube_dir, chunks={"time": 120, "unit_id": 4})
    return cube_dir


# ---------------------------------------------------------------------------
# 1. Sensor QC Cold-Start & Short History
# ---------------------------------------------------------------------------


@pytest.mark.unit
@pytest.mark.parametrize(
    ("issuance_dt", "expected_history"),
    [
        (date(1981, 1, 1), 0),
        (date(1981, 6, 1), 5),
    ],
)
def test_sensor_qc_cold_start_and_short_history(
    stress_cube_path: Path, issuance_dt: date, expected_history: int
) -> None:
    """SensorQCNeuron must handle 0-month cold-start and 5-month history without crashing."""
    units = build_default_ladakh_spatial_units()
    neuron = SensorQCNeuron()

    out = neuron.run(
        NeuronInput(
            request_id=f"cold-start-{issuance_dt.isoformat()}",
            spatial_units=units,
            issuance_date=issuance_dt,
            target_date=issuance_dt,
            lead_months=0,
            cube_path=str(stress_cube_path),
        )
    )

    assert out.metadata["n_history_timestamps"] == expected_history
    assert out.metadata["coherence_flags"] == []
    assert out.flagged_units == []
    for unit in units:
        score = out.quality_score_by_unit[unit.unit_id]
        assert 0.0 <= score <= 1.0
        assert score >= 0.8


@pytest.mark.unit
def test_sensor_qc_cold_start_still_enforces_hard_physical_bounds(
    stress_cube_path: Path, tmp_path: Path
) -> None:
    """Even at 0 prior months (1981-01-01), hard physical bound violations must still be flagged."""
    ds = open_cube_zarr_v3(stress_cube_path).load()
    arr = ds["rh_pct"].to_numpy().copy()
    arr[0, 0] = 135.0  # Leh_3000_4000 at 1981-01-01
    ds["rh_pct"] = (("time", "unit_id"), arr)

    bad_cold_path = tmp_path / "cold_start_bound_fault.zarr"
    write_cube_zarr_v3(ds, bad_cold_path)

    units = build_default_ladakh_spatial_units()
    out = SensorQCNeuron().run(
        NeuronInput(
            request_id="cold-start-bound-check",
            spatial_units=units,
            issuance_date=date(1981, 1, 1),
            target_date=date(1981, 1, 1),
            lead_months=0,
            cube_path=str(bad_cold_path),
        )
    )

    assert "Leh_3000_4000" in out.flagged_units
    assert "rh_pct" in out.metadata["hard_bound_violations"]["Leh_3000_4000"]


# ---------------------------------------------------------------------------
# 2. Cloud-Occluded Optical NaN Resilience
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_sensor_qc_cloud_occluded_ndsi_nan_resilience(stress_cube_path: Path) -> None:
    """Heavy cloud (>0.8) causing NaN optical NDSI (with finite SAR) must not trigger false QC."""
    ds = open_cube_zarr_v3(stress_cube_path).load()
    cloud = ds["cloud_fraction"].to_numpy()
    ndsi = ds["ndsi"].to_numpy()
    sar = ds["sar_wet_snow"].to_numpy()
    times = pd.DatetimeIndex(ds.coords["time"].values)
    unit_ids = [str(u) for u in ds.coords["unit_id"].values]

    injected_fault_dates = {"2017-03-01", "2018-07-01"}
    cloudy_rows = [
        t_idx
        for t_idx in range(24, len(times))
        if times[t_idx].date().isoformat() not in injected_fault_dates
        and bool(np.any(cloud[t_idx, :] > 0.8))
    ]
    assert len(cloudy_rows) >= 5

    units = build_default_ladakh_spatial_units()
    neuron = SensorQCNeuron()

    for t_idx in cloudy_rows[-5:]:
        dt = times[t_idx].date()
        cloudy_unit_indices = [j for j in range(len(unit_ids)) if cloud[t_idx, j] > 0.8]
        for j in cloudy_unit_indices:
            assert np.isnan(ndsi[t_idx, j])
            assert np.isfinite(sar[t_idx, j])

        out = neuron.run(
            NeuronInput(
                request_id=f"cloudy-{dt.isoformat()}",
                spatial_units=units,
                issuance_date=dt,
                target_date=dt,
                lead_months=0,
                cube_path=str(stress_cube_path),
            )
        )
        for j in cloudy_unit_indices:
            uid = unit_ids[j]
            assert uid not in out.flagged_units
            assert out.missing_fraction_by_unit[uid] > 0.0
            assert out.quality_score_by_unit[uid] >= 0.8


# ---------------------------------------------------------------------------
# 3. Climatology Edge Cases & Non-Month-Start Anti-Leakage
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_climatology_mid_year_subannual_constant_and_mid_month_slicing(
    stress_cube_path: Path, tmp_path: Path
) -> None:
    """Verify mid-year fit_end_date, sub-annual fallback, constant std==0, and mid-month slicing."""
    ds = open_cube_zarr_v3(stress_cube_path).load()

    # 3a. Mid-year fit_end_date="2000-06-01": zero NaNs/Infs and strict future-mutation invariance
    mid_year_end = "2000-06-01"
    anom_base = compute_standardized_anomalies(
        ds, fit_end_date=mid_year_end, variables=("snow_cover_pct", "lst_c")
    )
    for var_name in ("snow_cover_anomaly", "lst_anomaly"):
        vals = anom_base[var_name].to_numpy()
        assert bool(np.all(np.isfinite(vals)))

    ds_mut = ds.copy(deep=True)
    future_mask = pd.DatetimeIndex(ds_mut["time"].values) > pd.Timestamp(mid_year_end)
    for var_name in ("snow_cover_pct", "lst_c"):
        arr = ds_mut[var_name].to_numpy().copy()
        arr[future_mask, :] = arr[future_mask, :] + 750.0
        ds_mut[var_name] = (("time", "unit_id"), arr)

    anom_mut = compute_standardized_anomalies(
        ds_mut, fit_end_date=mid_year_end, variables=("snow_cover_pct", "lst_c")
    )
    past_slice = slice(None, pd.Timestamp(mid_year_end))
    for var_name in ("snow_cover_anomaly", "lst_anomaly"):
        np.testing.assert_array_equal(
            anom_base[var_name].sel(time=past_slice).to_numpy(),
            anom_mut[var_name].sel(time=past_slice).to_numpy(),
        )

    # 3b. Sub-annual fit window (< 12 months): must not fail with KeyError or produce NaN/Inf
    anom_short = compute_standardized_anomalies(
        ds, fit_end_date="1981-06-01", variables=("snow_cover_pct",)
    )
    assert bool(np.all(np.isfinite(anom_short["snow_cover_anomaly"].to_numpy())))

    # 3c. Constant variable (std == 0): must produce exact finite 0.0 anomalies
    ds_const = ds.copy(deep=True)
    ds_const["lst_c"] = (("time", "unit_id"), np.full_like(ds_const["lst_c"].to_numpy(), -5.0))
    anom_const = compute_standardized_anomalies(
        ds_const, fit_end_date=mid_year_end, variables=("lst_c",)
    )
    const_vals = anom_const["lst_anomaly"].to_numpy()
    assert bool(np.all(np.isfinite(const_vals)))
    np.testing.assert_array_equal(const_vals, np.zeros_like(const_vals))

    # 3d. Non-month-start issuance date (2019-02-15): consistent slicing with zero March bleed
    mid_month_clim_a = compute_standardized_anomalies(
        ds, fit_end_date=date(2019, 2, 15), variables=("snow_cover_pct",)
    )
    mid_month_clim_b = compute_standardized_anomalies(
        ds, fit_end_date=date(2019, 2, 1), variables=("snow_cover_pct",)
    )
    np.testing.assert_array_equal(
        mid_month_clim_a["snow_cover_anomaly"].to_numpy(),
        mid_month_clim_b["snow_cover_anomaly"].to_numpy(),
    )

    # Also test SensorQCNeuron at mid-month 2019-02-15 with 2019-03-01+ corrupted
    ds_march_corrupt = ds.copy(deep=True)
    march_onward = pd.DatetimeIndex(ds_march_corrupt["time"].values) >= pd.Timestamp("2019-03-01")
    for var_name in CORE_VARIABLES:
        arr = ds_march_corrupt[var_name].to_numpy().copy()
        arr[march_onward, :] = arr[march_onward, :] + 1000.0
        ds_march_corrupt[var_name] = (("time", "unit_id"), arr)
    march_corrupt_path = tmp_path / "march_corrupt.zarr"
    write_cube_zarr_v3(ds_march_corrupt, march_corrupt_path)

    units = build_default_ladakh_spatial_units()
    neuron = SensorQCNeuron()
    qc_mid = neuron.run(
        NeuronInput(
            request_id="mid-month-base",
            spatial_units=units,
            issuance_date=date(2019, 2, 15),
            target_date=date(2019, 3, 15),
            lead_months=1,
            cube_path=str(stress_cube_path),
        )
    )
    qc_mid_corrupt = neuron.run(
        NeuronInput(
            request_id="mid-month-corrupt",
            spatial_units=units,
            issuance_date=date(2019, 2, 15),
            target_date=date(2019, 3, 15),
            lead_months=1,
            cube_path=str(march_corrupt_path),
        )
    )
    assert qc_mid.metadata["resolved_cube_date"] == "2019-02-01"
    assert qc_mid == qc_mid_corrupt


# ---------------------------------------------------------------------------
# 4. Pod-Readiness: JSON Round-Trip & Stateless Isolation
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_pod_readiness_json_roundtrip_and_stateless_neuron_reuse(
    stress_cube_path: Path,
) -> None:
    """Verify full JSON wire round-trip and stateless sequential reuse across multiple dates."""
    units = build_default_ladakh_spatial_units()
    sample_unit = units[0]
    assert SpatialUnit.model_validate_json(sample_unit.model_dump_json()) == sample_unit

    inp = NeuronInput(
        request_id="pod-json-roundtrip",
        spatial_units=units,
        issuance_date=date(2017, 3, 1),
        target_date=date(2017, 4, 1),
        lead_months=1,
        cube_path=str(stress_cube_path),
        quality_flags={"mode": "strict"},
    )
    assert NeuronInput.model_validate_json(inp.model_dump_json()) == inp

    forecast = ExpertForecast(
        expert_name="seas5_downscaled_v1",
        pathway_type="dynamical_seas5",
        issuance_date=date(2019, 2, 1),
        target_date=date(2019, 3, 1),
        lead_months=1,
        unit_id="Zanskar_4000_5000",
        target_variable="snow_cover_anomaly",
        point_pred=1.75,
        pred_std=0.55,
        available_modalities=["seas5", "era5", "sar"],
        physics_flags=["coherent_winter_storm"],
    )
    assert ExpertForecast.model_validate_json(forecast.model_dump_json()) == forecast

    # Stateless sequential reuse across multiple issuance dates
    neuron = SensorQCNeuron()
    initial_state = copy.deepcopy(neuron.__dict__)

    out_2017_first = neuron.run(inp)
    assert NeuronOutput.model_validate_json(out_2017_first.model_dump_json()) == out_2017_first

    out_2018 = neuron.run(
        NeuronInput(
            request_id="seq-2018",
            spatial_units=units,
            issuance_date=date(2018, 7, 1),
            target_date=date(2018, 7, 1),
            lead_months=0,
            cube_path=str(stress_cube_path),
        )
    )
    out_2019 = neuron.run(
        NeuronInput(
            request_id="seq-2019",
            spatial_units=units,
            issuance_date=date(2019, 2, 1),
            target_date=date(2019, 2, 1),
            lead_months=0,
            cube_path=str(stress_cube_path),
        )
    )
    out_2017_second = neuron.run(inp)

    assert "Leh_3000_4000" in out_2018.flagged_units
    assert "Zanskar_4000_5000" not in out_2019.flagged_units
    assert out_2017_first == out_2017_second
    assert neuron.__dict__ == initial_state


# ---------------------------------------------------------------------------
# 5. Lazy Dask Chunking & Zarr v3 Integrity
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_open_cube_zarr_v3_is_lazy_dask_with_expected_chunks(stress_cube_path: Path) -> None:
    """open_cube_zarr_v3 must keep arrays lazy (Dask-backed) and preserve Zarr v3 metadata."""
    ds = open_cube_zarr_v3(stress_cube_path)
    try:
        for var_name in CORE_VARIABLES:
            arr_data = ds[var_name].data
            assert isinstance(arr_data, da.Array), f"{var_name} was eagerly loaded!"
            assert not isinstance(arr_data, np.ndarray)
            assert ds[var_name].chunks == ((120, 120, 120, 120, 60), (4, 4, 4))

        zarr_group = zarr.open(stress_cube_path, mode="r")
        assert isinstance(zarr_group, zarr.Group)
        for var_name in ("snow_cover_pct", "lst_c", "ndsi"):
            zarr_arr = zarr_group[var_name]
            assert isinstance(zarr_arr, zarr.Array)
            assert isinstance(zarr_arr.metadata, ArrayV3Metadata)
            assert zarr_arr.metadata.zarr_format == 3
            assert zarr_arr.metadata.dimension_names == ("time", "unit_id")
    finally:
        ds.close()


# ---------------------------------------------------------------------------
# 6. Synthetic Physical & Regime Signal Sanity Check (Pre-Phase 2 Gate)
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_synthetic_physical_lapse_rates_and_regional_regimes(stress_cube_path: Path) -> None:
    """Confirm elevation lapse rate and distinct Zanskar vs. Changthang causal regimes."""
    ds = open_cube_zarr_v3(stress_cube_path).load()

    # 6a. Monotonic lapse rate between -4.5 and -8.5 C/km in all 4 Ladakh sub-regions
    for subregion in LADAKH_SUBREGIONS:
        t_low = float(ds["air_temp_c"].sel(unit_id=f"{subregion}_3000_4000").mean().item())
        t_mid = float(ds["air_temp_c"].sel(unit_id=f"{subregion}_4000_5000").mean().item())
        t_high = float(ds["air_temp_c"].sel(unit_id=f"{subregion}_5000_6500").mean().item())
        assert t_low > t_mid > t_high

        lapse_c_per_km = (t_high - t_low) / 2.25
        assert -8.5 <= lapse_c_per_km <= -4.5, (
            f"{subregion} lapse rate {lapse_c_per_km:.2f} C/km outside [-8.5, -4.5]"
        )

    months = pd.DatetimeIndex(ds.coords["time"].values).month
    djf = np.isin(months, [12, 1, 2])
    mam_jja = np.isin(months, [3, 4, 5, 6, 7, 8])

    # 6b. Winter (DJF) lag-1 correlation in Zanskar: WD & precip drive snow cover (r > 0.20)
    z_snow = ds["snow_cover_pct"].sel(unit_id="Zanskar_4000_5000").to_numpy()
    z_wd = ds["wd_index"].sel(unit_id="Zanskar_4000_5000").to_numpy()
    z_precip = ds["precip_mm"].sel(unit_id="Zanskar_4000_5000").to_numpy()

    r_z_wd = float(np.corrcoef(z_wd[:-1][djf[1:]], z_snow[1:][djf[1:]])[0, 1])
    r_z_precip = float(np.corrcoef(z_precip[:-1][djf[1:]], z_snow[1:][djf[1:]])[0, 1])
    assert r_z_wd > 0.20, f"Expected Zanskar DJF lag-1 r(wd, snow) > 0.20, got {r_z_wd:.3f}"
    assert r_z_precip > 0.20, (
        f"Expected Zanskar DJF lag-1 r(precip, snow) > 0.20, got {r_z_precip:.3f}"
    )

    # 6c. Spring/summer (MAM/JJA) thermal & radiative coupling in Changthang
    c_temp = ds["air_temp_c"].sel(unit_id="Changthang_4000_5000").to_numpy()
    c_rad = ds["solar_rad_wm2"].sel(unit_id="Changthang_4000_5000").to_numpy()
    c_lst = ds["lst_c"].sel(unit_id="Changthang_4000_5000").to_numpy()
    c_snow = ds["snow_cover_pct"].sel(unit_id="Changthang_4000_5000").to_numpy()

    r_c_temp_lst = float(np.corrcoef(c_temp[mam_jja], c_lst[mam_jja])[0, 1])
    r_c_rad_snow = float(np.corrcoef(c_rad[mam_jja], c_snow[mam_jja])[0, 1])
    assert r_c_temp_lst > 0.70, (
        f"Expected Changthang MAM/JJA r(temp, lst) > 0.70, got {r_c_temp_lst:.3f}"
    )
    assert r_c_rad_snow < -0.50, (
        f"Expected Changthang MAM/JJA r(rad, snow) < -0.50, got {r_c_rad_snow:.3f}"
    )


# ---------------------------------------------------------------------------
# 7. Phase 0 Invariant Regression Check on Lab Verification Script
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_lab_verification_script_introduces_zero_banned_imports() -> None:
    """scripts/verify_phase01_lab.py must not import banned Phase 1-5 dependencies."""
    script_path = REPO_ROOT / "scripts" / "verify_phase01_lab.py"
    assert script_path.is_file(), "scripts/verify_phase01_lab.py is missing"

    source = script_path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(script_path))

    banned_modules = {"neo4j", "pymilvus", "milvus", "kubernetes"}
    imported_roots: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported_roots.add(alias.name.split(".")[0].lower())
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported_roots.add(node.module.split(".")[0].lower())

    assert imported_roots.isdisjoint(banned_modules), (
        f"Banned Phase 1-5 imports in verify_phase01_lab.py: {imported_roots & banned_modules}"
    )
    banned_re = re.compile(r"\b(neo4j|pymilvus|milvus|kubernetes)\b", re.IGNORECASE)
    assert banned_re.search(source) is None
