"""Phase 3 acceptance, anti-leakage, modality-dropout, and Physics-GNN test suite."""

from __future__ import annotations

import copy
import math
import re
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest
import torch
import xarray as xr

from geoharvest_ai.causal import CausalDiscoveryArtifact, run_regime_causal_discovery
from geoharvest_ai.contracts.schemas import ExpertForecast, TargetVariable
from geoharvest_ai.data import CORE_VARIABLES, generate_synthetic_ladakh_cube
from geoharvest_ai.experts import (
    BaseExpert,
    ExpertRegistry,
    PhysicsConstrainedGraphExpert,
    SatelliteRemoteSensingExpert,
    StaticGNNExpert,
    create_expert,
    get_amp_context,
    get_expert,
    list_experts,
    select_torch_device,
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


def _make_fast_expert(name: str, *, seed: int = 42) -> BaseExpert:
    """Instantiate expert with CPU-fast test epochs for GNNs and deterministic seed."""
    if name in ("static_gnn", "physics_gnn"):
        return create_expert(
            name, epochs=8, hidden_dim=24, batch_size=128, prefer_gpu=False, seed=seed
        )
    return create_expert(name, seed=seed)


@pytest.fixture(scope="module")
def kg() -> PhysicalKnowledgeGraph:
    return PhysicalKnowledgeGraph.from_yaml(ONTOLOGY_PATH)


@pytest.fixture(scope="module")
def data_sources(tmp_path_factory: pytest.TempPathFactory) -> list[DataSourceConfig]:
    db_path = tmp_path_factory.mktemp("phase3_ops") / "observatory.db"
    store = ObservatoryStore(
        db_path=db_path,
        seed_path=DATA_SOURCES_PATH,
        ontology_path=ONTOLOGY_PATH,
    )
    return store.list_sources()


@pytest.fixture(scope="module")
def synthetic_cube(tmp_path_factory: pytest.TempPathFactory) -> xr.Dataset:
    cube_path = tmp_path_factory.mktemp("phase3_cube") / "ladakh.zarr"
    return generate_synthetic_ladakh_cube(
        cube_path, start="1981-01-01", end="2025-12-01", seed=42
    ).load()


@pytest.fixture(scope="module")
def mutated_future_cube(synthetic_cube: xr.Dataset) -> xr.Dataset:
    """Copy of synthetic cube corrupted by +500.0 for all timestamps strictly > 2015-12-01."""
    ds_mut = synthetic_cube.copy(deep=True)
    future_mask = pd.DatetimeIndex(ds_mut.coords["time"].values) > pd.Timestamp("2015-12-01")
    for var_name in CORE_VARIABLES:
        arr = ds_mut[var_name].to_numpy().astype(np.float64).copy()
        finite_future = future_mask[:, None] & np.isfinite(arr)
        arr[finite_future] = arr[finite_future] + 500.0
        ds_mut[var_name] = (("time", "unit_id"), arr)
    return ds_mut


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


# ---------------------------------------------------------------------------
# 1. Registry Discovery
# ---------------------------------------------------------------------------


def test_registry_discovers_and_instantiates_all_seven_experts() -> None:
    registered = set(list_experts())
    assert set(ALL_EXPERT_NAMES).issubset(registered)

    for expert_name in ALL_EXPERT_NAMES:
        cls = get_expert(expert_name)
        inst = create_expert(expert_name)
        assert isinstance(inst, cls)
        assert isinstance(inst, BaseExpert)
        assert inst.name == expert_name
        assert not inst.is_fitted

    with pytest.raises(KeyError):
        get_expert("nonexistent_expert")

    # Isolated registry duplicate-registration guard
    iso_reg = ExpertRegistry()
    iso_reg.register(StaticGNNExpert)
    with pytest.raises(ValueError, match="already registered"):
        iso_reg.register(StaticGNNExpert)
    iso_reg.register(StaticGNNExpert, override=True)
    assert iso_reg.list() == ["static_gnn"]


# ---------------------------------------------------------------------------
# 2. End-to-End Fit & Predict Contract Check
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("target_var", "lead_months"),
    [
        ("snow_cover_anomaly", 1),
        ("snow_cover_anomaly", 3),
        ("lst_anomaly", 1),
    ],
)
def test_all_seven_experts_fit_and_predict_valid_contracts(
    synthetic_cube: xr.Dataset,
    kg: PhysicalKnowledgeGraph,
    causal_artifact_2015: CausalDiscoveryArtifact,
    target_var: TargetVariable,
    lead_months: int,
) -> None:
    expected_units = [str(u) for u in synthetic_cube.coords["unit_id"].values]
    expected_target = (pd.Timestamp("2016-01-01") + pd.DateOffset(months=lead_months)).date()

    for expert_name in ALL_EXPERT_NAMES:
        expert = _make_fast_expert(expert_name, seed=42)
        expert.fit(
            synthetic_cube,
            target_var=target_var,
            lead_months=lead_months,
            fit_end_date="2015-12-01",
            causal_artifact=causal_artifact_2015,
            kg=kg,
        )
        assert expert.is_fitted

        forecasts = expert.predict(
            synthetic_cube,
            issuance_date="2016-01-01",
            lead_months=lead_months,
            kg=kg,
        )
        assert len(forecasts) == len(expected_units)
        assert [f.unit_id for f in forecasts] == expected_units

        for fc in forecasts:
            assert isinstance(fc, ExpertForecast)
            assert fc.expert_name == expert_name
            assert fc.target_variable == target_var
            assert fc.issuance_date == date(2016, 1, 1)
            assert fc.target_date == expected_target
            assert fc.lead_months == lead_months
            assert math.isfinite(fc.point_pred)
            assert math.isfinite(fc.pred_std) and fc.pred_std > 0.0
            assert len(fc.available_modalities) > 0
            # Strict frozen Pydantic JSON round-trip check
            reloaded = ExpertForecast.model_validate_json(fc.model_dump_json())
            assert reloaded == fc


# ---------------------------------------------------------------------------
# 3. Strict Anti-Leakage Mutation Test (All 7 Experts)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("expert_name", ALL_EXPERT_NAMES)
def test_strict_anti_leakage_future_mutation_invariance(
    synthetic_cube: xr.Dataset,
    mutated_future_cube: xr.Dataset,
    kg: PhysicalKnowledgeGraph,
    causal_artifact_2015: CausalDiscoveryArtifact,
    expert_name: str,
) -> None:
    """Corrupting timestamps > 2015-12-01 by +500 must leave fit+predict at 2015-12-01 identical."""
    clean_expert = _make_fast_expert(expert_name, seed=42)
    mut_expert = _make_fast_expert(expert_name, seed=42)

    clean_expert.fit(
        synthetic_cube,
        target_var="snow_cover_anomaly",
        lead_months=1,
        fit_end_date="2015-12-01",
        causal_artifact=causal_artifact_2015,
        kg=kg,
    )
    mut_expert.fit(
        mutated_future_cube,
        target_var="snow_cover_anomaly",
        lead_months=1,
        fit_end_date="2015-12-01",
        causal_artifact=causal_artifact_2015,
        kg=kg,
    )

    clean_fcs = clean_expert.predict(
        synthetic_cube, issuance_date="2015-12-01", lead_months=1, kg=kg
    )
    mut_fcs = mut_expert.predict(
        mutated_future_cube, issuance_date="2015-12-01", lead_months=1, kg=kg
    )

    assert len(clean_fcs) == len(mut_fcs)
    for c_fc, m_fc in zip(clean_fcs, mut_fcs, strict=True):
        assert c_fc.unit_id == m_fc.unit_id
        assert np.isclose(c_fc.point_pred, m_fc.point_pred, atol=1e-6), (
            f"Leakage detected in {expert_name} point_pred for {c_fc.unit_id}: "
            f"{c_fc.point_pred} vs {m_fc.point_pred}"
        )
        assert np.isclose(c_fc.pred_std, m_fc.pred_std, atol=1e-6), (
            f"Leakage detected in {expert_name} pred_std for {c_fc.unit_id}: "
            f"{c_fc.pred_std} vs {m_fc.pred_std}"
        )
        assert c_fc.available_modalities == m_fc.available_modalities


# ---------------------------------------------------------------------------
# 4. Cloud-Occlusion Modality Dropout & Source-Archive Pre-Launch Awareness
# ---------------------------------------------------------------------------


def test_satellite_cloud_occlusion_and_source_pre_launch_awareness(
    synthetic_cube: xr.Dataset,
    kg: PhysicalKnowledgeGraph,
    data_sources: list[DataSourceConfig],
) -> None:
    sat = SatelliteRemoteSensingExpert(seed=42)
    sat.fit(
        synthetic_cube,
        target_var="snow_cover_anomaly",
        lead_months=1,
        fit_end_date="2015-12-01",
        kg=kg,
    )

    issue_date = "2016-01-01"
    issue_ts = pd.Timestamp(issue_date)
    times = pd.DatetimeIndex(synthetic_cube.coords["time"].values)
    t_idx = int(np.where(times == issue_ts)[0][0])

    # Clear-sky context (cloud_fraction = 0.10, finite NDSI & SAR)
    ds_clear = synthetic_cube.copy(deep=True)
    cf_clear = ds_clear["cloud_fraction"].to_numpy().copy()
    ndsi_clear = ds_clear["ndsi"].to_numpy().copy()
    sar_clear = ds_clear["sar_wet_snow"].to_numpy().copy()
    cf_clear[t_idx, :] = 0.10
    ndsi_clear[t_idx, :] = 0.45
    sar_clear[t_idx, :] = 0.30
    ds_clear["cloud_fraction"] = (("time", "unit_id"), cf_clear)
    ds_clear["ndsi"] = (("time", "unit_id"), ndsi_clear)
    ds_clear["sar_wet_snow"] = (("time", "unit_id"), sar_clear)

    # Heavy-cloud context (cloud_fraction = 0.95, NaN NDSI, finite SAR)
    ds_cloudy = synthetic_cube.copy(deep=True)
    cf_cloudy = ds_cloudy["cloud_fraction"].to_numpy().copy()
    ndsi_cloudy = ds_cloudy["ndsi"].to_numpy().copy()
    sar_cloudy = ds_cloudy["sar_wet_snow"].to_numpy().copy()
    cf_cloudy[t_idx, :] = 0.95
    ndsi_cloudy[t_idx, :] = np.nan
    sar_cloudy[t_idx, :] = 0.30
    ds_cloudy["cloud_fraction"] = (("time", "unit_id"), cf_cloudy)
    ds_cloudy["ndsi"] = (("time", "unit_id"), ndsi_cloudy)
    ds_cloudy["sar_wet_snow"] = (("time", "unit_id"), sar_cloudy)

    clear_fcs = sat.predict(
        ds_clear, issuance_date=issue_date, lead_months=1, kg=kg, data_sources=data_sources
    )
    cloudy_fcs = sat.predict(
        ds_cloudy, issuance_date=issue_date, lead_months=1, kg=kg, data_sources=data_sources
    )

    for cl, cy in zip(clear_fcs, cloudy_fcs, strict=True):
        assert math.isfinite(cl.point_pred) and math.isfinite(cy.point_pred)
        assert "optical_ndsi" in cl.available_modalities
        assert "sar_wet_snow" in cl.available_modalities
        assert "optical_ndsi" not in cy.available_modalities
        assert "sar_wet_snow" in cy.available_modalities
        assert "optical_cloud_occluded" in cy.physics_flags
        assert cy.pred_std > cl.pred_std

    # Pre-launch satellite era check (1995-01-01: pre-MODIS 2000-02-24 & pre-Sentinel-1 2014-10-03)
    pre_launch_fcs = sat.predict(
        synthetic_cube,
        issuance_date="1995-01-01",
        lead_months=1,
        kg=kg,
        data_sources=data_sources,
    )
    assert len(pre_launch_fcs) == synthetic_cube.sizes["unit_id"]
    for fc in pre_launch_fcs:
        assert math.isfinite(fc.point_pred)
        assert fc.pred_std > 0.0
        assert "optical_ndsi" not in fc.available_modalities
        assert "sar_wet_snow" not in fc.available_modalities
        assert "source_pre_launch:optical_ndsi" in fc.physics_flags
        assert "source_pre_launch:sar_wet_snow" in fc.physics_flags
        assert "optical_cloud_occluded" not in fc.physics_flags


# ---------------------------------------------------------------------------
# 5. Physics-Constrained GNN Audit & Hardware VRAM Guard
# ---------------------------------------------------------------------------


def test_physics_constrained_gnn_audit_and_determinism(
    synthetic_cube: xr.Dataset,
    kg: PhysicalKnowledgeGraph,
    causal_artifact_2015: CausalDiscoveryArtifact,
) -> None:
    cpu_dev = select_torch_device(prefer_gpu=False)
    assert cpu_dev.type == "cpu"
    with get_amp_context(cpu_dev), torch_memory_guard(cpu_dev, max_vram_gb=4.0) as report:
        assert report.device == "cpu"
    assert report.peak_vram_mb == 0.0
    assert not report.exceeded_budget

    gnn_a = PhysicsConstrainedGraphExpert(
        hidden_dim=24, epochs=10, batch_size=128, prefer_gpu=True, max_vram_gb=4.0, seed=42
    )
    gnn_b = PhysicsConstrainedGraphExpert(
        hidden_dim=24, epochs=10, batch_size=128, prefer_gpu=True, max_vram_gb=4.0, seed=42
    )

    gnn_a.fit(
        synthetic_cube,
        target_var="snow_cover_anomaly",
        lead_months=1,
        fit_end_date="2015-12-01",
        causal_artifact=causal_artifact_2015,
        kg=kg,
    )
    gnn_b.fit(
        synthetic_cube,
        target_var="snow_cover_anomaly",
        lead_months=1,
        fit_end_date="2015-12-01",
        causal_artifact=causal_artifact_2015,
        kg=kg,
    )

    diag = gnn_a.last_training_diagnostics
    assert math.isfinite(float(diag["final_nll_loss"]))
    assert math.isfinite(float(diag["final_physics_penalty"]))
    assert float(diag["final_physics_penalty"]) >= 0.0
    assert int(diag["n_sign_rules"]) >= 3
    assert float(diag["peak_vram_mb"]) <= 4096.0

    preds_a = gnn_a.predict(synthetic_cube, issuance_date="2016-01-01", lead_months=1, kg=kg)
    preds_b = gnn_b.predict(synthetic_cube, issuance_date="2016-01-01", lead_months=1, kg=kg)

    for fa, fb in zip(preds_a, preds_b, strict=True):
        assert fa.point_pred == fb.point_pred
        assert fa.pred_std == fb.pred_std


# ---------------------------------------------------------------------------
# 6. Stateless Predict Check & Banned-Import Guard on Lab Script
# ---------------------------------------------------------------------------


def test_predict_is_stateless_and_idempotent(
    synthetic_cube: xr.Dataset,
    kg: PhysicalKnowledgeGraph,
) -> None:
    """Repeated predict() calls must emit identical outputs and leave fitted state unchanged."""
    for expert_name in ("climatology", "thermodynamic", "satellite", "physics_gnn"):
        expert = _make_fast_expert(expert_name, seed=42)
        expert.fit(
            synthetic_cube,
            target_var="snow_cover_anomaly",
            lead_months=1,
            fit_end_date="2015-12-01",
            kg=kg,
        )

        # Snapshot primitive/dict state and PyTorch parameter weights (if GNN)
        before_keys = set(expert.__dict__.keys())
        before_clim = copy.deepcopy(expert._target_clim_mean)
        before_params: dict[str, torch.Tensor] = {}
        if isinstance(expert, PhysicsConstrainedGraphExpert) and expert._module is not None:
            before_params = {
                k: v.detach().clone() for k, v in expert._module.state_dict().items()
            }

        first_run = expert.predict(synthetic_cube, issuance_date="2016-01-01", lead_months=1, kg=kg)
        _ = expert.predict(synthetic_cube, issuance_date="2016-06-01", lead_months=1, kg=kg)
        second_run = expert.predict(
            synthetic_cube, issuance_date="2016-01-01", lead_months=1, kg=kg
        )

        assert first_run == second_run
        assert set(expert.__dict__.keys()) == before_keys
        assert expert._target_clim_mean == before_clim
        if isinstance(expert, PhysicsConstrainedGraphExpert) and expert._module is not None:
            for k, orig_t in before_params.items():
                cur_t: Any = expert._module.state_dict()[k]
                assert torch.equal(orig_t, cur_t)


def test_lab_verifier_has_no_banned_phase1_5_imports() -> None:
    lab_script = REPO_ROOT / "scripts" / "verify_phase03_lab.py"
    assert lab_script.is_file()
    banned = re.compile(r"\b(neo4j|pymilvus|milvus|kubernetes)\b", re.IGNORECASE)
    assert not banned.search(lab_script.read_text(encoding="utf-8"))
