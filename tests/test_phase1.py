"""Phase 1 acceptance and anti-leakage tests for GeoHarvest AI."""

from __future__ import annotations

import copy
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import zarr
from pydantic import ValidationError
from zarr.core.metadata import ArrayV3Metadata

from geoharvest_ai.contracts import (
    ExpertForecast,
    NeuronInput,
    NeuronOutput,
    SpatialUnit,
    check_spatial_support_compatibility,
)
from geoharvest_ai.data import (
    CORE_VARIABLES,
    build_default_ladakh_spatial_units,
    compute_standardized_anomalies,
    generate_synthetic_ladakh_cube,
    open_cube_zarr_v3,
    write_cube_zarr_v3,
)
from geoharvest_ai.neurons import (
    BaseNeuron,
    NeuronRegistry,
    SensorQCNeuron,
    create_neuron,
    get_neuron,
    list_neurons,
)


@pytest.fixture(scope="module")
def synthetic_cube_path(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Generate a single deterministic synthetic Ladakh Zarr v3 cube for Phase 1 tests."""
    cube_dir = tmp_path_factory.mktemp("ladakh_cube") / "ladakh_synthetic.zarr"
    generate_synthetic_ladakh_cube(cube_dir, start="1981-01-01", end="2025-12-01", seed=42)
    return cube_dir


def _sample_unit() -> SpatialUnit:
    return SpatialUnit(
        unit_id="Zanskar_4000_5000",
        basin="Indus_Ladakh",
        subregion="Zanskar",
        elevation_band_m=(4000, 5000),
        area_km2=2875.0,
        centroid_lat=33.48,
        centroid_lon=76.88,
        support_type="elevation_band",
    )


# ---------------------------------------------------------------------------
# 1. Pydantic v2 Contract Strictness
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_pydantic_contracts_strictness_immutability_and_roundtrip() -> None:
    """Verify strict field validation, extra='forbid', frozen=True, and JSON round-trip."""
    unit = _sample_unit()
    assert SpatialUnit.model_validate_json(unit.model_dump_json()) == unit

    with pytest.raises(ValidationError):
        unit.area_km2 = 100.0  # type: ignore[misc]

    # Extra field rejected
    with pytest.raises(ValidationError):
        SpatialUnit(
            unit_id="Leh_3000_4000",
            subregion="Leh",
            elevation_band_m=(3000, 4000),
            area_km2=2000.0,
            centroid_lat=34.15,
            centroid_lon=77.58,
            unexpected_field="nope",  # type: ignore[call-arg]
        )

    # Invalid elevation bands (low >= high or low < 0)
    for bad_band in ((4000, 4000), (5000, 4000), (-100, 3000)):
        with pytest.raises(ValidationError):
            SpatialUnit(
                unit_id="Bad_Band",
                subregion="Leh",
                elevation_band_m=bad_band,
                area_km2=1000.0,
                centroid_lat=34.15,
                centroid_lon=77.58,
            )

    # NeuronInput: target_date < issuance_date rejected
    with pytest.raises(ValidationError):
        NeuronInput(
            request_id="req-bad-date",
            spatial_units=[unit],
            issuance_date=date(2020, 6, 1),
            target_date=date(2020, 5, 1),
            lead_months=1,
            cube_path="/tmp/fake.zarr",
        )

    # NeuronInput: empty spatial_units rejected
    with pytest.raises(ValidationError):
        NeuronInput(
            request_id="req-empty-units",
            spatial_units=[],
            issuance_date=date(2020, 6, 1),
            target_date=date(2020, 6, 1),
            lead_months=0,
            cube_path="/tmp/fake.zarr",
        )

    # NeuronOutput bounds validation
    with pytest.raises(ValidationError):
        NeuronOutput(
            neuron_name="sensor_qc",
            version="1.0.0",
            variable="sensor_qc_quality",
            values_by_unit={"Zanskar_4000_5000": 0.9},
            uncertainty_by_unit={"Zanskar_4000_5000": -0.1},
            quality_score_by_unit={"Zanskar_4000_5000": 0.9},
            missing_fraction_by_unit={"Zanskar_4000_5000": 0.0},
        )

    with pytest.raises(ValidationError):
        NeuronOutput(
            neuron_name="sensor_qc",
            version="1.0.0",
            variable="sensor_qc_quality",
            values_by_unit={"Zanskar_4000_5000": 0.9},
            uncertainty_by_unit={"Zanskar_4000_5000": 0.1},
            quality_score_by_unit={"Zanskar_4000_5000": 1.2},
            missing_fraction_by_unit={"Zanskar_4000_5000": 0.0},
        )

    # ExpertForecast strict checks
    valid_fc = ExpertForecast(
        expert_name="thermodynamic_v1",
        pathway_type="thermodynamic",
        issuance_date=date(2020, 1, 1),
        target_date=date(2020, 2, 1),
        lead_months=1,
        unit_id="Zanskar_4000_5000",
        target_variable="snow_cover_anomaly",
        point_pred=0.85,
        pred_std=0.42,
        available_modalities=["era5", "sar"],
    )
    assert ExpertForecast.model_validate_json(valid_fc.model_dump_json()) == valid_fc

    # pred_std <= 0 rejected
    for bad_std in (0.0, -0.5, float("nan"), float("inf")):
        with pytest.raises(ValidationError):
            ExpertForecast(
                expert_name="thermodynamic_v1",
                pathway_type="thermodynamic",
                issuance_date=date(2020, 1, 1),
                target_date=date(2020, 2, 1),
                lead_months=1,
                unit_id="Zanskar_4000_5000",
                target_variable="snow_cover_anomaly",
                point_pred=0.5,
                pred_std=bad_std,
                available_modalities=["era5"],
            )

    # Non-finite point_pred rejected
    for bad_pred in (float("nan"), float("inf"), float("-inf")):
        with pytest.raises(ValidationError):
            ExpertForecast(
                expert_name="thermodynamic_v1",
                pathway_type="thermodynamic",
                issuance_date=date(2020, 1, 1),
                target_date=date(2020, 2, 1),
                lead_months=1,
                unit_id="Zanskar_4000_5000",
                target_variable="lst_anomaly",
                point_pred=bad_pred,
                pred_std=0.5,
                available_modalities=["era5"],
            )

    # Extra field on ExpertForecast rejected
    with pytest.raises(ValidationError):
        ExpertForecast(
            expert_name="thermodynamic_v1",
            pathway_type="thermodynamic",
            issuance_date=date(2020, 1, 1),
            target_date=date(2020, 2, 1),
            lead_months=1,
            unit_id="Zanskar_4000_5000",
            target_variable="lst_anomaly",
            point_pred=0.1,
            pred_std=0.5,
            available_modalities=["era5"],
            bonus="forbidden",  # type: ignore[call-arg]
        )


# ---------------------------------------------------------------------------
# 2. Spatial Support Compatibility Guard
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_spatial_support_guard_blocks_unaggregated_point_aws() -> None:
    """Verify point_aws cannot validate zonal targets unless explicitly aggregated."""
    for zonal_target in ("zonal_subbasin", "elevation_band", "gridded_raster"):
        ok, reason = check_spatial_support_compatibility(
            "point_aws", zonal_target, aggregated_to_target=False
        )
        assert not ok
        assert "point_aws" in reason

        ok_agg, reason_agg = check_spatial_support_compatibility(
            "point_aws", zonal_target, aggregated_to_target=True
        )
        assert ok_agg
        assert "aggregated" in reason_agg.lower()

    for support in ("point_aws", "zonal_subbasin", "elevation_band", "gridded_raster"):
        ok_exact, _ = check_spatial_support_compatibility(support, support)
        assert ok_exact

    ok_mismatch, _ = check_spatial_support_compatibility(
        "gridded_raster", "elevation_band", aggregated_to_target=False
    )
    assert not ok_mismatch
    ok_matched, _ = check_spatial_support_compatibility(
        "gridded_raster", "elevation_band", aggregated_to_target=True
    )
    assert ok_matched


# ---------------------------------------------------------------------------
# 3. Zarr v3 Round-Trip, Metadata, and Physical Realism
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_zarr_v3_roundtrip_schema_and_physical_structure(
    synthetic_cube_path: Path, tmp_path: Path
) -> None:
    """Verify Zarr v3 metadata, 15 variables, 12 units, 540 months, and physical properties."""
    ds = open_cube_zarr_v3(synthetic_cube_path)
    try:
        assert ds.sizes["time"] == 540
        assert ds.sizes["unit_id"] == 12
        assert ds.coords["time"].dtype == np.dtype("datetime64[ns]")
        for var_name in CORE_VARIABLES:
            assert var_name in ds.data_vars
            assert ds[var_name].dims == ("time", "unit_id")

        # Confirm strict Zarr v3 array metadata and dimension names
        zarr_group = zarr.open(synthetic_cube_path, mode="r")
        assert isinstance(zarr_group, zarr.Group)
        snow_arr = zarr_group["snow_cover_pct"]
        assert isinstance(snow_arr, zarr.Array)
        assert isinstance(snow_arr.metadata, ArrayV3Metadata)
        assert snow_arr.metadata.zarr_format == 3
        assert snow_arr.metadata.dimension_names == ("time", "unit_id")

        # Confirm elevation lapse rate: upper band is colder than lower band in every subregion
        for subregion in ("Leh", "Nubra", "Zanskar", "Changthang"):
            low_mean = float(
                ds["air_temp_c"].sel(unit_id=f"{subregion}_3000_4000").mean().compute().item()
            )
            high_mean = float(
                ds["air_temp_c"].sel(unit_id=f"{subregion}_5000_6500").mean().compute().item()
            )
            assert high_mean < low_mean - 10.0

        # Confirm heavy cloud events occlude optical NDSI while SAR remains available
        cloud_vals = ds["cloud_fraction"].to_numpy()
        ndsi_vals = ds["ndsi"].to_numpy()
        sar_vals = ds["sar_wet_snow"].to_numpy()
        heavy_cloud_mask = cloud_vals > 0.8
        assert int(np.sum(heavy_cloud_mask)) > 0
        assert bool(np.all(np.isnan(ndsi_vals[heavy_cloud_mask])))
        assert bool(np.all(np.isfinite(sar_vals[heavy_cloud_mask])))

        # Confirm synthetic_audit metadata persisted in Zarr v3 attrs
        assert "synthetic_audit" in ds.attrs
        audit = ds.attrs["synthetic_audit"]
        assert len(audit["extreme_events"]) == 1
        assert len(audit["sensor_faults"]) == 3

        # Re-write round-trip with explicit chunks and verify invalid chunks fail fast
        rewritten_path = tmp_path / "rewritten.zarr"
        write_cube_zarr_v3(ds.load(), rewritten_path, chunks={"time": 60, "unit_id": 6})
        ds2 = open_cube_zarr_v3(rewritten_path)
        try:
            np.testing.assert_array_equal(
                ds["snow_cover_pct"].to_numpy(), ds2["snow_cover_pct"].to_numpy()
            )
        finally:
            ds2.close()

        with pytest.raises(ValueError, match="Chunk size"):
            write_cube_zarr_v3(ds, tmp_path / "bad_chunk.zarr", chunks={"time": 0})
    finally:
        ds.close()


# ---------------------------------------------------------------------------
# 4. Strict Anti-Leakage Mutation Test — Climatology Anomalies
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_climatology_anomalies_future_mutation_invariance(synthetic_cube_path: Path) -> None:
    """Mutating timestamps > fit_end_date must leave anomalies <= fit_end_date bit-identical."""
    fit_end = "2015-12-01"
    ds = open_cube_zarr_v3(synthetic_cube_path).load()

    baseline_anom = compute_standardized_anomalies(
        ds, fit_end_date=fit_end, variables=("snow_cover_pct", "lst_c")
    )
    assert baseline_anom.attrs["fit_end_date"] == fit_end
    assert set(baseline_anom.data_vars) == {"snow_cover_anomaly", "lst_anomaly"}

    # Mutate ALL values strictly after fit_end_date by +500.0
    ds_mutated = ds.copy(deep=True)
    future_mask = pd.DatetimeIndex(ds_mutated["time"].values) > pd.Timestamp(fit_end)
    assert int(np.sum(future_mask)) > 0
    for var_name in ("snow_cover_pct", "lst_c"):
        arr = ds_mutated[var_name].to_numpy().copy()
        arr[future_mask, :] = arr[future_mask, :] + 500.0
        ds_mutated[var_name] = (("time", "unit_id"), arr)

    mutated_anom = compute_standardized_anomalies(
        ds_mutated, fit_end_date=fit_end, variables=("snow_cover_pct", "lst_c")
    )

    # Past (<= fit_end_date) MUST be bit-for-bit identical
    past_slice = slice(None, pd.Timestamp(fit_end))
    for anom_var in ("snow_cover_anomaly", "lst_anomaly"):
        np.testing.assert_array_equal(
            baseline_anom[anom_var].sel(time=past_slice).to_numpy(),
            mutated_anom[anom_var].sel(time=past_slice).to_numpy(),
        )

    # Guard against zero-std constant series producing NaN/Inf
    ds_const = ds.copy(deep=True)
    ds_const["snow_cover_pct"] = (
        ("time", "unit_id"),
        np.full_like(ds_const["snow_cover_pct"].to_numpy(), 42.0),
    )
    const_anom = compute_standardized_anomalies(
        ds_const, fit_end_date=fit_end, variables=("snow_cover_pct",)
    )
    assert bool(np.all(np.isfinite(const_anom["snow_cover_anomaly"].to_numpy())))
    np.testing.assert_array_equal(
        const_anom["snow_cover_anomaly"].to_numpy(),
        np.zeros_like(const_anom["snow_cover_anomaly"].to_numpy()),
    )


# ---------------------------------------------------------------------------
# 5. Strict Anti-Leakage Mutation Test — Sensor QC Neuron
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_sensor_qc_future_mutation_invariance(
    synthetic_cube_path: Path, tmp_path: Path
) -> None:
    """Mutating timestamps > issuance_date must leave SensorQCNeuron outputs bit-identical."""
    issuance = date(2018, 7, 1)
    units = build_default_ladakh_spatial_units()
    neuron = SensorQCNeuron()

    base_inp = NeuronInput(
        request_id="qc-leakage-base",
        spatial_units=units,
        issuance_date=issuance,
        target_date=issuance,
        lead_months=0,
        cube_path=str(synthetic_cube_path),
    )
    base_out = neuron.run(base_inp)

    # Create a future-mutated cube corrupting EVERY variable for time > issuance_date
    ds_mut = open_cube_zarr_v3(synthetic_cube_path).load()
    future_mask = pd.DatetimeIndex(ds_mut["time"].values) > pd.Timestamp(issuance)
    assert int(np.sum(future_mask)) > 0
    for var_name in CORE_VARIABLES:
        arr = ds_mut[var_name].to_numpy().copy()
        arr[future_mask, :] = arr[future_mask, :] + 999.0
        ds_mut[var_name] = (("time", "unit_id"), arr)

    mutated_path = tmp_path / "ladakh_future_mutated.zarr"
    write_cube_zarr_v3(ds_mut, mutated_path)

    mut_inp = NeuronInput(
        request_id="qc-leakage-mutated",
        spatial_units=units,
        issuance_date=issuance,
        target_date=issuance,
        lead_months=0,
        cube_path=str(mutated_path),
    )
    mut_out = neuron.run(mut_inp)

    assert base_out == mut_out


# ---------------------------------------------------------------------------
# 6. Sensor QC Discrimination Test (Faults Flagged vs. True Extreme Preserved)
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_sensor_qc_flags_faults_and_preserves_coherent_extreme_snowfall(
    synthetic_cube_path: Path,
) -> None:
    """Verify SensorQCNeuron flags hard-bound & incoherent spikes, NOT true extreme snowfall."""
    units = build_default_ladakh_spatial_units()
    neuron = SensorQCNeuron()
    state_before = copy.deepcopy(neuron.__dict__)

    # Case A: Hard physical bound violations on 2017-03-01
    out_bounds = neuron.run(
        NeuronInput(
            request_id="qc-hard-bounds",
            spatial_units=units,
            issuance_date=date(2017, 3, 1),
            target_date=date(2017, 3, 1),
            lead_months=0,
            cube_path=str(synthetic_cube_path),
        )
    )
    assert "Nubra_3000_4000" in out_bounds.flagged_units
    assert "Changthang_4000_5000" in out_bounds.flagged_units
    assert "snow_cover_pct" in out_bounds.metadata["hard_bound_violations"]["Nubra_3000_4000"]
    assert "rh_pct" in out_bounds.metadata["hard_bound_violations"]["Changthang_4000_5000"]
    assert out_bounds.quality_score_by_unit["Nubra_3000_4000"] <= 0.2
    assert out_bounds.quality_score_by_unit["Changthang_4000_5000"] <= 0.2

    # Case B: Isolated incoherent temperature spike on 2018-07-01 at Leh_3000_4000
    out_spike = neuron.run(
        NeuronInput(
            request_id="qc-incoherent-spike",
            spatial_units=units,
            issuance_date=date(2018, 7, 1),
            target_date=date(2018, 7, 1),
            lead_months=0,
            cube_path=str(synthetic_cube_path),
        )
    )
    assert "Leh_3000_4000" in out_spike.flagged_units
    assert "Leh_3000_4000" in out_spike.metadata["coherence_flags"]
    assert "Leh_3000_4000" not in out_spike.metadata["hard_bound_violations"]
    assert "Leh_4000_5000" not in out_spike.flagged_units
    assert "Leh_5000_6500" not in out_spike.flagged_units
    assert out_spike.quality_score_by_unit["Leh_3000_4000"] <= 0.25

    # Case C: Physically coherent extreme snowfall event on 2019-02-01 in Zanskar
    out_extreme = neuron.run(
        NeuronInput(
            request_id="qc-extreme-snowfall",
            spatial_units=units,
            issuance_date=date(2019, 2, 1),
            target_date=date(2019, 2, 1),
            lead_months=0,
            cube_path=str(synthetic_cube_path),
        )
    )
    for zanskar_uid in ("Zanskar_3000_4000", "Zanskar_4000_5000", "Zanskar_5000_6500"):
        assert zanskar_uid not in out_extreme.flagged_units
        assert out_extreme.quality_score_by_unit[zanskar_uid] >= 0.8

    # Confirm statelessness: repeated execution produces identical output and no state mutation
    out_extreme_repeat = neuron.run(
        NeuronInput(
            request_id="qc-extreme-snowfall",
            spatial_units=units,
            issuance_date=date(2019, 2, 1),
            target_date=date(2019, 2, 1),
            lead_months=0,
            cube_path=str(synthetic_cube_path),
        )
    )
    assert out_extreme_repeat == out_extreme
    assert neuron.__dict__ == state_before


# ---------------------------------------------------------------------------
# 7. Neuron Registry Discovery & Lifecycle
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_neuron_registry_discovery_and_error_guards() -> None:
    """Verify default registry exposes 'sensor_qc' and enforces duplicate/unknown errors."""
    assert "sensor_qc" in list_neurons()
    assert get_neuron("sensor_qc") is SensorQCNeuron

    inst1 = create_neuron("sensor_qc")
    inst2 = create_neuron("sensor_qc")
    assert isinstance(inst1, SensorQCNeuron)
    assert inst1 is not inst2

    with pytest.raises(KeyError):
        get_neuron("nonexistent_neuron")

    with pytest.raises(KeyError):
        create_neuron("nonexistent_neuron")

    # Isolated registry test for duplicate registration & override=True
    class _DummyNeuron(BaseNeuron):
        name = "dummy_test"
        version = "0.1.0"
        required_vars = ("air_temp_c",)

        def run(self, inp: NeuronInput) -> NeuronOutput:
            return NeuronOutput(
                neuron_name=self.name,
                version=self.version,
                variable="dummy",
                values_by_unit={u.unit_id: 0.0 for u in inp.spatial_units},
                uncertainty_by_unit={u.unit_id: 0.0 for u in inp.spatial_units},
                quality_score_by_unit={u.unit_id: 1.0 for u in inp.spatial_units},
                missing_fraction_by_unit={u.unit_id: 0.0 for u in inp.spatial_units},
            )

    local_registry = NeuronRegistry()
    local_registry.register(_DummyNeuron)
    assert local_registry.list() == ["dummy_test"]

    with pytest.raises(ValueError, match="already registered"):
        local_registry.register(_DummyNeuron)

    local_registry.register(_DummyNeuron, override=True)
    assert isinstance(local_registry.create("dummy_test"), _DummyNeuron)
