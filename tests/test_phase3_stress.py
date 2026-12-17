"""Phase 3 stress-test & diagnostic hardening suite covering all 7 scientific experts."""

from __future__ import annotations

import math
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest
import torch
import xarray as xr

from geoharvest_ai.causal import CausalDiscoveryArtifact, run_regime_causal_discovery
from geoharvest_ai.contracts.schemas import ExpertForecast
from geoharvest_ai.data import CORE_VARIABLES, generate_synthetic_ladakh_cube
from geoharvest_ai.experts import (
    BaseExpert,
    PhysicsConstrainedGraphExpert,
    StaticGNNExpert,
    create_expert,
    torch_memory_guard,
)
from geoharvest_ai.knowledge import PhysicalKnowledgeGraph
from geoharvest_ai.ops import DataSourceConfig, ObservatoryStore

REPO_ROOT = Path(__file__).resolve().parents[1]
ONTOLOGY_PATH = REPO_ROOT / "configs" / "physical_ontology.yaml"
DATA_SOURCES_PATH = REPO_ROOT / "configs" / "data_sources.yaml"

ALL_EXPERT_NAMES: tuple[str, ...] = (
    "climatology",
    "thermodynamic",
    "atmospheric",
    "satellite",
    "dynamical_seas5",
    "static_gnn",
    "physics_gnn",
)


def _make_fast_expert(name: str, *, seed: int = 42, epochs: int = 6) -> BaseExpert:
    """Instantiate expert with CPU-fast deterministic settings for stress tests."""
    if name in ("static_gnn", "physics_gnn"):
        return create_expert(
            name, epochs=epochs, hidden_dim=24, batch_size=128, prefer_gpu=False, seed=seed
        )
    return create_expert(name, seed=seed)


@pytest.fixture(scope="module")
def kg() -> PhysicalKnowledgeGraph:
    return PhysicalKnowledgeGraph.from_yaml(ONTOLOGY_PATH)


@pytest.fixture(scope="module")
def data_sources(tmp_path_factory: pytest.TempPathFactory) -> list[DataSourceConfig]:
    db_path = tmp_path_factory.mktemp("phase3_stress_ops") / "observatory.db"
    return ObservatoryStore(
        db_path=db_path,
        seed_path=DATA_SOURCES_PATH,
        ontology_path=ONTOLOGY_PATH,
    ).list_sources()


@pytest.fixture(scope="module")
def synthetic_cube(tmp_path_factory: pytest.TempPathFactory) -> xr.Dataset:
    cube_path = tmp_path_factory.mktemp("phase3_stress_cube") / "ladakh.zarr"
    return generate_synthetic_ladakh_cube(
        cube_path, start="1981-01-01", end="2025-12-01", seed=42
    ).load()


@pytest.fixture(scope="module")
def causal_artifact_2015(
    synthetic_cube: xr.Dataset,
    kg: PhysicalKnowledgeGraph,
) -> CausalDiscoveryArtifact:
    return run_regime_causal_discovery(
        synthetic_cube,
        kg,
        train_end_date="2015-12-01",
        target_vars=("snow_cover_pct", "lst_c"),
        tau_max=3,
        pc_alpha=0.05,
        alpha_level=0.05,
    )


@pytest.fixture(scope="module")
def window_corrupted_cube(synthetic_cube: xr.Dataset) -> xr.Dataset:
    """Corrupt ONLY 2016-01-01 through 2016-06-01 by +500.0 (off-by-lead target window)."""
    ds_mut = synthetic_cube.copy(deep=True)
    times = pd.DatetimeIndex(ds_mut.coords["time"].values)
    window_mask = (times >= pd.Timestamp("2016-01-01")) & (times <= pd.Timestamp("2016-06-01"))
    for var_name in CORE_VARIABLES:
        arr = ds_mut[var_name].to_numpy().astype(np.float64).copy()
        finite_win = window_mask[:, None] & np.isfinite(arr)
        arr[finite_win] = arr[finite_win] + 500.0
        ds_mut[var_name] = (("time", "unit_id"), arr)
    return ds_mut


@pytest.fixture(scope="module")
def fitted_experts_lead1(
    synthetic_cube: xr.Dataset,
    kg: PhysicalKnowledgeGraph,
    causal_artifact_2015: CausalDiscoveryArtifact,
) -> dict[str, BaseExpert]:
    """Fit all 7 experts once on <= 2015-12-01 (lead=1) for stateless predict stress tests."""
    fitted: dict[str, BaseExpert] = {}
    for name in ALL_EXPERT_NAMES:
        exp = _make_fast_expert(name, seed=42)
        exp.fit(
            synthetic_cube,
            target_var="snow_cover_anomaly",
            lead_months=1,
            fit_end_date="2015-12-01",
            causal_artifact=causal_artifact_2015,
            kg=kg,
        )
        fitted[name] = exp
    return fitted


# ---------------------------------------------------------------------------
# 1. Multi-Lead Off-by-Lead Anti-Leakage Test (lead_months=3 and lead_months=6)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("lead_months", [3, 6])
def test_multi_lead_off_by_lead_anti_leakage(
    synthetic_cube: xr.Dataset,
    window_corrupted_cube: xr.Dataset,
    kg: PhysicalKnowledgeGraph,
    causal_artifact_2015: CausalDiscoveryArtifact,
    lead_months: int,
) -> None:
    """Corrupting 2016-01..2016-06 must not leak into lead=3/6 training fit <= 2015-12-01."""
    for name in ALL_EXPERT_NAMES:
        clean = _make_fast_expert(name, seed=42)
        mut = _make_fast_expert(name, seed=42)

        clean.fit(
            synthetic_cube,
            target_var="snow_cover_anomaly",
            lead_months=lead_months,
            fit_end_date="2015-12-01",
            causal_artifact=causal_artifact_2015,
            kg=kg,
        )
        mut.fit(
            window_corrupted_cube,
            target_var="snow_cover_anomaly",
            lead_months=lead_months,
            fit_end_date="2015-12-01",
            causal_artifact=causal_artifact_2015,
            kg=kg,
        )

        fcs_clean = clean.predict(
            synthetic_cube, issuance_date="2015-12-01", lead_months=lead_months, kg=kg
        )
        fcs_mut = mut.predict(
            window_corrupted_cube, issuance_date="2015-12-01", lead_months=lead_months, kg=kg
        )

        for a, b in zip(fcs_clean, fcs_mut, strict=True):
            assert a.unit_id == b.unit_id
            assert np.isclose(a.point_pred, b.point_pred, atol=1e-6), (
                f"Off-by-lead leakage ({lead_months}m) in {name} point_pred for {a.unit_id}: "
                f"{a.point_pred} vs {b.point_pred}"
            )
            assert np.isclose(a.pred_std, b.pred_std, atol=1e-6), (
                f"Off-by-lead leakage ({lead_months}m) in {name} pred_std for {a.unit_id}: "
                f"{a.pred_std} vs {b.pred_std}"
            )


# ---------------------------------------------------------------------------
# 2. Non-Month-Start Issuance Date Alignment
# ---------------------------------------------------------------------------


def test_non_month_start_issuance_date_alignment_and_zero_future_bleed(
    synthetic_cube: xr.Dataset,
    fitted_experts_lead1: dict[str, BaseExpert],
    kg: PhysicalKnowledgeGraph,
) -> None:
    """Issuing at 2016-02-15 resolves to 2016-02-01 -> target 2016-03-01 with zero March bleed."""
    ds_mut_march = synthetic_cube.copy(deep=True)
    times = pd.DatetimeIndex(ds_mut_march.coords["time"].values)
    march_mask = times == pd.Timestamp("2016-03-01")
    for var_name in CORE_VARIABLES:
        arr = ds_mut_march[var_name].to_numpy().astype(np.float64).copy()
        finite_m = march_mask[:, None] & np.isfinite(arr)
        arr[finite_m] = arr[finite_m] + 500.0
        ds_mut_march[var_name] = (("time", "unit_id"), arr)

    for name, expert in fitted_experts_lead1.items():
        clean_fcs = expert.predict(
            synthetic_cube, issuance_date="2016-02-15", lead_months=1, kg=kg
        )
        mut_fcs = expert.predict(
            ds_mut_march, issuance_date="2016-02-15", lead_months=1, kg=kg
        )
        assert len(clean_fcs) == synthetic_cube.sizes["unit_id"]
        for c_fc, m_fc in zip(clean_fcs, mut_fcs, strict=True):
            assert c_fc.issuance_date == date(2016, 2, 1)
            assert c_fc.target_date == date(2016, 3, 1)
            assert np.isclose(c_fc.point_pred, m_fc.point_pred, atol=1e-6), (
                f"Mid-month future bleed detected in {name}: {c_fc.point_pred} vs {m_fc.point_pred}"
            )
            assert np.isclose(c_fc.pred_std, m_fc.pred_std, atol=1e-6)


# ---------------------------------------------------------------------------
# 3. Partial unit_ids Subsetting & Pod Isolation
# ---------------------------------------------------------------------------


def test_partial_unit_ids_subsetting_matches_full_graph_predictions(
    synthetic_cube: xr.Dataset,
    fitted_experts_lead1: dict[str, BaseExpert],
    kg: PhysicalKnowledgeGraph,
) -> None:
    """Requesting 2 unit_ids must match full 12-unit output (including full-graph GNNs)."""
    subset = ["Zanskar_4000_5000", "Leh_3000_4000"]

    for name, expert in fitted_experts_lead1.items():
        full_fcs = expert.predict(synthetic_cube, issuance_date="2016-01-01", lead_months=1, kg=kg)
        sub_fcs = expert.predict(
            synthetic_cube, issuance_date="2016-01-01", lead_months=1, unit_ids=subset, kg=kg
        )

        assert [fc.unit_id for fc in sub_fcs] == subset
        full_by_uid = {fc.unit_id: fc for fc in full_fcs}
        for s_fc in sub_fcs:
            f_fc = full_by_uid[s_fc.unit_id]
            assert np.isclose(s_fc.point_pred, f_fc.point_pred, atol=1e-6), (
                f"Subset mismatch in {name} point_pred for {s_fc.unit_id}"
            )
            assert np.isclose(s_fc.pred_std, f_fc.pred_std, atol=1e-6), (
                f"Subset mismatch in {name} pred_std for {s_fc.unit_id}"
            )
            assert s_fc.available_modalities == f_fc.available_modalities


# ---------------------------------------------------------------------------
# 4. Severe Modality Degradation & All-NaN Resilience
# ---------------------------------------------------------------------------


def test_severe_modality_degradation_and_nan_resilience(
    synthetic_cube: xr.Dataset,
    fitted_experts_lead1: dict[str, BaseExpert],
    kg: PhysicalKnowledgeGraph,
    data_sources: list[DataSourceConfig],
) -> None:
    """All 7 experts remain finite under NaN optical/SAR, NaN SEAS5, and NaN weather drivers."""
    issue_date = "2016-01-01"
    times = pd.DatetimeIndex(synthetic_cube.coords["time"].values)
    t_idx = int(np.where(times == pd.Timestamp(issue_date))[0][0])
    target_uid = "Zanskar_4000_5000"
    unit_ids = [str(u) for u in synthetic_cube.coords["unit_id"].values]
    u_idx = unit_ids.index(target_uid)

    # (a) Both ndsi AND sar_wet_snow NaN with cloud_fraction = 1.0
    ds_deg_a = synthetic_cube.copy(deep=True)
    for var_name, fill_val in (("ndsi", np.nan), ("sar_wet_snow", np.nan), ("cloud_fraction", 1.0)):
        arr = ds_deg_a[var_name].to_numpy().astype(np.float64).copy()
        arr[t_idx, u_idx] = fill_val
        ds_deg_a[var_name] = (("time", "unit_id"), arr)

    # (b) seas5_snow_anom NaN for target_uid
    ds_deg_b = synthetic_cube.copy(deep=True)
    s5_arr = ds_deg_b["seas5_snow_anom"].to_numpy().astype(np.float64).copy()
    s5_arr[t_idx, u_idx] = np.nan
    ds_deg_b["seas5_snow_anom"] = (("time", "unit_id"), s5_arr)

    # (c) solar_rad_wm2 AND wd_index NaN for target_uid
    ds_deg_c = synthetic_cube.copy(deep=True)
    for var_name in ("solar_rad_wm2", "wd_index"):
        arr = ds_deg_c[var_name].to_numpy().astype(np.float64).copy()
        arr[t_idx, u_idx] = np.nan
        ds_deg_c[var_name] = (("time", "unit_id"), arr)

    scenarios = (
        ("sat_all_nan", ds_deg_a),
        ("seas5_nan", ds_deg_b),
        ("drv_nan", ds_deg_c),
    )
    for scenario_label, ds_deg in scenarios:
        for name, expert in fitted_experts_lead1.items():
            fcs = expert.predict(
                ds_deg,
                issuance_date=issue_date,
                lead_months=1,
                kg=kg,
                data_sources=data_sources,
            )
            assert len(fcs) == len(unit_ids)
            for fc in fcs:
                assert isinstance(fc, ExpertForecast)
                assert math.isfinite(fc.point_pred), f"Non-finite pred in {name}/{scenario_label}"
                assert math.isfinite(fc.pred_std) and fc.pred_std > 0.0
                assert len(fc.available_modalities) > 0

            fc_target = {f.unit_id: f for f in fcs}[target_uid]
            if scenario_label == "sat_all_nan" and name == "satellite":
                assert "optical_ndsi" not in fc_target.available_modalities
                assert "sar_wet_snow" not in fc_target.available_modalities
                assert "optical_cloud_occluded" in fc_target.physics_flags
            elif scenario_label == "seas5_nan" and name == "dynamical_seas5":
                assert "dynamical_seas5" not in fc_target.available_modalities
                assert "climatology_prior" in fc_target.available_modalities
                assert "missing_modality:dynamical_seas5" in fc_target.physics_flags
            elif scenario_label == "drv_nan":
                if name == "thermodynamic":
                    assert "radiative_energy_balance" not in fc_target.available_modalities
                    assert "missing_modality:radiative_energy_balance" in fc_target.physics_flags
                elif name == "atmospheric":
                    assert "wd_synoptic" not in fc_target.available_modalities
                    assert "missing_modality:wd_synoptic" in fc_target.physics_flags
                elif name in ("static_gnn", "physics_gnn"):
                    assert "radiative_solar" not in fc_target.available_modalities
                    assert "wd_synoptic" not in fc_target.available_modalities


# ---------------------------------------------------------------------------
# 5. Short Burn-In / Cold-Start Stability
# ---------------------------------------------------------------------------


def test_short_burn_in_cold_start_stability(
    synthetic_cube: xr.Dataset,
    kg: PhysicalKnowledgeGraph,
) -> None:
    """All 7 experts fit cleanly on a 4-year slice (1981-1984) with no causal/source metadata."""
    ds_short = synthetic_cube.sel(time=slice("1981-01-01", "1985-06-01")).load()

    for name in ALL_EXPERT_NAMES:
        exp = _make_fast_expert(name, seed=42)
        exp.fit(
            ds_short,
            target_var="snow_cover_anomaly",
            lead_months=1,
            fit_end_date="1984-12-01",
            causal_artifact=None,
            kg=kg,
            data_sources=None,
        )
        assert exp.is_fitted
        fcs = exp.predict(ds_short, issuance_date="1985-01-01", lead_months=1, kg=kg)
        assert len(fcs) == ds_short.sizes["unit_id"]
        for fc in fcs:
            assert fc.issuance_date == date(1985, 1, 1)
            assert fc.target_date == date(1985, 2, 1)
            assert math.isfinite(fc.point_pred)
            assert math.isfinite(fc.pred_std) and fc.pred_std > 0.0


# ---------------------------------------------------------------------------
# 6. Physics-GNN vs. Static-GNN Calibration, Causal Optionality & VRAM Guard
# ---------------------------------------------------------------------------


def test_physics_gnn_causal_optionality_std_floor_and_vram_guard(
    synthetic_cube: xr.Dataset,
    kg: PhysicalKnowledgeGraph,
    causal_artifact_2015: CausalDiscoveryArtifact,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Audit Physics-GNN with/without causal_artifact, non-collapsed std, and CUDA VRAM limit."""
    phys_with = PhysicsConstrainedGraphExpert(
        hidden_dim=24, epochs=8, batch_size=128, prefer_gpu=False, seed=42
    )
    phys_without = PhysicsConstrainedGraphExpert(
        hidden_dim=24, epochs=8, batch_size=128, prefer_gpu=False, seed=42
    )
    static_gnn = StaticGNNExpert(
        hidden_dim=24, epochs=8, batch_size=128, prefer_gpu=False, seed=42
    )

    phys_with.fit(
        synthetic_cube,
        target_var="snow_cover_anomaly",
        lead_months=1,
        fit_end_date="2015-12-01",
        causal_artifact=causal_artifact_2015,
        kg=kg,
    )
    phys_without.fit(
        synthetic_cube,
        target_var="snow_cover_anomaly",
        lead_months=1,
        fit_end_date="2015-12-01",
        causal_artifact=None,
        kg=kg,
    )
    static_gnn.fit(
        synthetic_cube,
        target_var="snow_cover_anomaly",
        lead_months=1,
        fit_end_date="2015-12-01",
        kg=kg,
    )

    for gnn in (phys_with, phys_without):
        diag = gnn.last_training_diagnostics
        assert math.isfinite(float(diag["final_physics_penalty"]))
        assert float(diag["initial_physics_penalty"]) > 0.0
        assert float(diag["final_physics_penalty"]) >= 0.0
        fcs = gnn.predict(synthetic_cube, issuance_date="2016-01-01", lead_months=1, kg=kg)
        stds = [f.pred_std for f in fcs]
        assert min(stds) >= 0.05
        assert all(math.isfinite(s) for s in stds)

    static_fcs = static_gnn.predict(
        synthetic_cube, issuance_date="2016-01-01", lead_months=1, kg=kg
    )
    assert min(f.pred_std for f in static_fcs) >= 0.05

    # Mock CUDA peak allocation exceeding max_vram_gb (5.0 GB > 4.0 GB budget)
    empty_cache_calls: list[bool] = []
    reset_calls: list[Any] = []
    fake_peak_bytes = int(5.0 * (1024**3))

    monkeypatch.setattr(torch.cuda, "is_available", lambda: True)
    monkeypatch.setattr(
        torch.cuda, "reset_peak_memory_stats", lambda dev=None: reset_calls.append(dev)
    )
    monkeypatch.setattr(torch.cuda, "max_memory_allocated", lambda dev=None: fake_peak_bytes)
    monkeypatch.setattr(torch.cuda, "empty_cache", lambda: empty_cache_calls.append(True))

    cuda_dev = torch.device("cuda")
    with torch_memory_guard(cuda_dev, max_vram_gb=4.0, raise_on_exceed=False) as report:
        pass
    assert report.exceeded_budget is True
    assert report.peak_vram_mb == pytest.approx(5120.0, rel=1e-3)
    assert len(reset_calls) == 1
    assert len(empty_cache_calls) == 1

    with (
        pytest.raises(MemoryError, match="exceeded configured budget"),
        torch_memory_guard(cuda_dev, max_vram_gb=4.0, raise_on_exceed=True),
    ):
        pass
    assert len(empty_cache_calls) == 2


# ---------------------------------------------------------------------------
# 7. JSON Serialization Round-Trip (All 7 Experts)
# ---------------------------------------------------------------------------


def test_json_serialization_roundtrip_all_seven_experts(
    synthetic_cube: xr.Dataset,
    fitted_experts_lead1: dict[str, BaseExpert],
    kg: PhysicalKnowledgeGraph,
) -> None:
    """All 7 experts emit strict Pydantic v2 ExpertForecast payloads surviving JSON round-trip."""
    for name, expert in fitted_experts_lead1.items():
        fcs = expert.predict(synthetic_cube, issuance_date="2016-01-01", lead_months=1, kg=kg)
        assert len(fcs) == synthetic_cube.sizes["unit_id"]
        for fc in fcs:
            raw_json = fc.model_dump_json()
            reloaded = ExpertForecast.model_validate_json(raw_json)
            assert reloaded == fc, f"JSON round-trip mismatch for {name}/{fc.unit_id}"
