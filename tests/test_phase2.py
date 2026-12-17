"""Phase 2 acceptance and anti-leakage tests: ontology, neurons, PCMCI+, and templates."""

from __future__ import annotations

import ast
import copy
import re
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from geoharvest_ai.causal import (
    CAUSAL_CANDIDATE_VARS,
    CausalDiscoveryArtifact,
    run_regime_causal_discovery,
    summarize_driver_dominance,
)
from geoharvest_ai.contracts import NeuronInput
from geoharvest_ai.data import (
    CORE_VARIABLES,
    build_default_ladakh_spatial_units,
    generate_synthetic_ladakh_cube,
    open_cube_zarr_v3,
    write_cube_zarr_v3,
)
from geoharvest_ai.knowledge import (
    ExpertGraphTemplate,
    PhysicalKnowledgeGraph,
    build_pathway_templates,
)
from geoharvest_ai.neurons import (
    create_neuron,
    list_neurons,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
ONTOLOGY_PATH = REPO_ROOT / "configs" / "physical_ontology.yaml"


@pytest.fixture(scope="module")
def knowledge_graph() -> PhysicalKnowledgeGraph:
    """Load the canonical Third Pole physical ontology."""
    return PhysicalKnowledgeGraph.from_yaml(ONTOLOGY_PATH)


@pytest.fixture(scope="module")
def phase2_cube_path(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Generate a deterministic synthetic Ladakh cube for Phase 2 tests."""
    cube_dir = tmp_path_factory.mktemp("phase2_cube") / "ladakh_phase2.zarr"
    generate_synthetic_ladakh_cube(cube_dir, start="1981-01-01", end="2025-12-01", seed=42)
    return cube_dir


@pytest.fixture(scope="module")
def causal_artifact_2015(
    phase2_cube_path: Path,
    knowledge_graph: PhysicalKnowledgeGraph,
    tmp_path_factory: pytest.TempPathFactory,
) -> tuple[CausalDiscoveryArtifact, Path]:
    """Run ontology-constrained regime PCMCI+ up to 2015-12-01 and save artifact JSON."""
    out_dir = tmp_path_factory.mktemp("phase2_causal_artifacts")
    artifact = run_regime_causal_discovery(
        phase2_cube_path,
        knowledge_graph,
        train_end_date="2015-12-01",
        target_vars=("snow_cover_pct", "lst_c"),
        tau_max=3,
        pc_alpha=0.05,
        alpha_level=0.05,
        artifact_dir=out_dir,
    )
    return artifact, out_dir / "2015-12-01.json"


# ---------------------------------------------------------------------------
# 1. Ontology & Symbolic Tigramite Masking
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_ontology_loads_all_15_vars_and_forbids_reverse_exogenous_edges(
    knowledge_graph: PhysicalKnowledgeGraph,
) -> None:
    """Verify all 15 variables load and Tigramite link_assumptions block forbidden edges."""
    assert set(CORE_VARIABLES) == set(knowledge_graph.node_names)
    assert len(knowledge_graph.node_names) == 15

    # Candidate drivers via NetworkX traversal
    snow_drivers = knowledge_graph.get_candidate_drivers("snow_cover_pct", max_hops=2)
    assert {"wd_index", "precip_mm", "air_temp_c", "solar_rad_wm2", "enso_index"}.issubset(
        set(snow_drivers)
    )
    lst_drivers = knowledge_graph.get_candidate_drivers("lst_c", max_hops=1)
    assert {"air_temp_c", "solar_rad_wm2", "snow_cover_pct", "soil_moisture"}.issubset(
        set(lst_drivers)
    )

    # Reverse edges into exogenous drivers strictly blocked
    forbidden_pairs = (
        ("snow_cover_pct", "wd_index"),
        ("lst_c", "solar_rad_wm2"),
        ("snow_cover_pct", "enso_index"),
        ("air_temp_c", "nao_index"),
        ("snow_cover_pct", "seas5_snow_anom"),
        ("snow_cover_pct", "precip_mm"),  # forbidden_reverse=True
        ("wd_index", "enso_index"),  # reverse exogenous
    )
    for src, tgt in forbidden_pairs:
        assert not knowledge_graph.is_edge_physically_allowed(src, tgt), (
            f"Expected {src} -> {tgt} to be physically forbidden"
        )

    # Explicit physical edges allowed
    assert knowledge_graph.is_edge_physically_allowed("enso_index", "wd_index")
    assert knowledge_graph.is_edge_physically_allowed("wd_index", "snow_cover_pct")
    assert knowledge_graph.is_edge_physically_allowed("solar_rad_wm2", "lst_c")

    # Export Tigramite link_assumptions and confirm zero forbidden entries
    var_names = list(CORE_VARIABLES)
    assumptions = knowledge_graph.export_tigramite_link_assumptions(var_names, tau_max=3)
    idx_of = {v: i for i, v in enumerate(var_names)}

    for src, tgt in forbidden_pairs:
        src_i, tgt_j = idx_of[src], idx_of[tgt]
        for tau in (1, 2, 3):
            assert (src_i, -tau) not in assumptions[tgt_j], (
                f"Forbidden edge {src} -> {tgt} (lag {tau}) leaked into Tigramite assumptions"
            )

    # Endogenous self-links permitted; exogenous root has no incoming self-links
    snow_idx = idx_of["snow_cover_pct"]
    enso_idx = idx_of["enso_index"]
    assert all((snow_idx, -tau) in assumptions[snow_idx] for tau in (1, 2, 3))
    assert assumptions[enso_idx] == {}


# ---------------------------------------------------------------------------
# 2. Physical Guardrail Validator
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_validate_prediction_physics_flags_out_of_range_and_inconsistent_predictions(
    knowledge_graph: PhysicalKnowledgeGraph,
) -> None:
    """Confirm physical guardrail returns [] for valid forecasts and flags violations."""
    # Valid snow cover anomaly: 50 + 1.2 * 15 = 68% in [0, 100]
    assert (
        knowledge_graph.validate_prediction_physics(
            "snow_cover_pct", 1.2, clim_mean=50.0, clim_std=15.0
        )
        == []
    )
    assert (
        knowledge_graph.validate_prediction_physics(
            "snow_cover_anomaly", 0.5, clim_mean=40.0, clim_std=10.0
        )
        == []
    )

    # Exceeds 100% snow cover: 85 + 2.0 * 15 = 115%
    high_flags = knowledge_graph.validate_prediction_physics(
        "snow_cover_pct", 2.0, clim_mean=85.0, clim_std=15.0
    )
    assert any("above_valid_range" in flag for flag in high_flags)

    # Below 0% snow cover: 10 + (-2.0) * 10 = -10%
    low_flags = knowledge_graph.validate_prediction_physics(
        "snow_cover_pct", -2.0, clim_mean=10.0, clim_std=10.0
    )
    assert any("below_valid_range" in flag for flag in low_flags)

    # Contextual inconsistency: extreme positive snow anomaly under hot & dry conditions
    ctx_flags = knowledge_graph.validate_prediction_physics(
        "snow_cover_pct",
        3.0,
        clim_mean=10.0,
        clim_std=5.0,
        context={"air_temp_c": 26.0, "precip_mm": 0.0},
    )
    assert "inconsistent_extreme_snow_under_hot_dry_context" in ctx_flags


# ---------------------------------------------------------------------------
# 3. Domain Parameter Neurons (Registry, Cloud Resilience, Stateless, Anti-Leakage)
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_parameter_neurons_registered_cloud_resilient_stateless_and_leak_free(
    phase2_cube_path: Path, tmp_path: Path
) -> None:
    """Verify all 3 domain neurons register, handle cloudy NaN NDSI, stay stateless & leak-free."""
    expected_neurons = (
        "sensor_qc",
        "thermodynamic_state",
        "atmospheric_teleconnection",
        "cryosphere_optical_sar",
    )
    registered = list_neurons()
    for name in expected_neurons:
        assert name in registered

    ds = open_cube_zarr_v3(phase2_cube_path).load()
    cloud = ds["cloud_fraction"].to_numpy()
    times = pd.DatetimeIndex(ds.coords["time"].values)
    unit_ids = [str(u) for u in ds.coords["unit_id"].values]

    # Pick a timestamp that has BOTH clear-sky and heavily clouded (>0.8, NaN NDSI) units
    mixed_t_idx = next(
        t
        for t in range(120, len(times) - 24)
        if bool(np.any(cloud[t, :] > 0.8)) and bool(np.any(cloud[t, :] < 0.5))
    )
    issue_dt = times[mixed_t_idx].date()
    cloudy_uids = [unit_ids[j] for j in range(len(unit_ids)) if cloud[mixed_t_idx, j] > 0.8]
    clear_uids = [unit_ids[j] for j in range(len(unit_ids)) if cloud[mixed_t_idx, j] < 0.5]

    units = build_default_ladakh_spatial_units()
    inp = NeuronInput(
        request_id="phase2-neuron-check",
        spatial_units=units,
        issuance_date=issue_dt,
        target_date=issue_dt,
        lead_months=0,
        cube_path=str(phase2_cube_path),
    )

    # Create a future-mutated cube corrupting all timestamps strictly > issue_dt
    ds_mut = ds.copy(deep=True)
    future_mask = times > pd.Timestamp(issue_dt)
    assert int(np.sum(future_mask)) > 0
    for var_name in CORE_VARIABLES:
        arr = ds_mut[var_name].to_numpy().copy()
        arr[future_mask, :] = arr[future_mask, :] + 500.0
        ds_mut[var_name] = (("time", "unit_id"), arr)
    mut_path = tmp_path / "phase2_future_mutated.zarr"
    write_cube_zarr_v3(ds_mut, mut_path)

    inp_mut = NeuronInput(
        request_id="phase2-neuron-check-mut",
        spatial_units=units,
        issuance_date=issue_dt,
        target_date=issue_dt,
        lead_months=0,
        cube_path=str(mut_path),
    )

    for neuron_name in (
        "thermodynamic_state",
        "atmospheric_teleconnection",
        "cryosphere_optical_sar",
    ):
        neuron = create_neuron(neuron_name)
        state_before = copy.deepcopy(neuron.__dict__)

        out_base = neuron.run(inp)
        out_repeat = neuron.run(inp)
        out_mut = neuron.run(inp_mut)

        # Statelessness + determinism + strict anti-leakage
        assert out_base == out_repeat
        assert out_base == out_mut
        assert neuron.__dict__ == state_before
        for unit in units:
            assert out_base.values_by_unit[unit.unit_id] is not None

        if neuron_name == "cryosphere_optical_sar":
            assert out_base.metadata["optical_occluded"] is True
            for cuid in cloudy_uids:
                assert out_base.metadata["optical_occluded_by_unit"][cuid] is True
                assert out_base.quality_score_by_unit[cuid] < 0.70
            for cluid in clear_uids:
                assert out_base.metadata["optical_occluded_by_unit"][cluid] is False
                assert out_base.quality_score_by_unit[cluid] >= 0.80


# ---------------------------------------------------------------------------
# 4. Regime-Aware PCMCI+ Discovery & Physical Constraints
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_pcmci_regime_discovery_respects_constraints_and_recovers_regimes(
    causal_artifact_2015: tuple[CausalDiscoveryArtifact, Path],
    knowledge_graph: PhysicalKnowledgeGraph,
) -> None:
    """Verify PCMCI+ blocks forbidden edges and recovers Zanskar DJF vs. Changthang regimes."""
    artifact, artifact_file = causal_artifact_2015
    assert artifact_file.is_file()
    assert CausalDiscoveryArtifact.model_validate_json(
        artifact_file.read_text(encoding="utf-8")
    ) == artifact
    assert len(artifact.regimes) == 16  # 4 subregions x 4 seasons

    # Zero physically forbidden edges in ANY (subregion, season)
    for regime in artifact.regimes:
        for edge in regime.edges:
            assert knowledge_graph.is_edge_physically_allowed(edge.source, edge.target), (
                f"Forbidden edge {edge.source} -> {edge.target} appeared in "
                f"{regime.subregion}:{regime.season}"
            )

    regime_map = {(r.subregion, r.season): r for r in artifact.regimes}

    # Zanskar DJF: strong positive lagged wd_index and/or precip_mm -> snow_cover_pct
    zanskar_djf = regime_map[("Zanskar", "DJF")]
    z_snow_drivers = [
        e
        for e in zanskar_djf.edges
        if e.target == "snow_cover_pct"
        and e.source in ("wd_index", "precip_mm")
        and e.sign == "positive"
        and e.effect_strength > 0.25
    ]
    assert z_snow_drivers, (
        f"Expected strong positive lagged wd_index/precip_mm -> snow_cover_pct in Zanskar DJF, "
        f"got: {zanskar_djf.edges}"
    )

    # Changthang MAM/JJA: significant radiative/thermal drivers for snow_cover_pct or lst_c
    changthang_warm_edges = (
        regime_map[("Changthang", "MAM")].edges + regime_map[("Changthang", "JJA")].edges
    )
    c_thermal_rad_drivers = [
        e
        for e in changthang_warm_edges
        if e.target in ("snow_cover_pct", "lst_c")
        and e.source in ("solar_rad_wm2", "air_temp_c")
    ]
    assert c_thermal_rad_drivers, (
        f"Expected significant solar_rad_wm2/air_temp_c drivers in Changthang MAM/JJA, "
        f"got: {changthang_warm_edges}"
    )

    # Driver dominance summary helper returns ranked DataFrame
    dom_df = summarize_driver_dominance(artifact, "snow_cover_pct")
    assert not dom_df.empty
    assert {"subregion", "season", "rank", "source", "lag_months", "effect_strength"}.issubset(
        set(dom_df.columns)
    )


# ---------------------------------------------------------------------------
# 5. Strict Anti-Leakage Mutation Test — PCMCI+ Causal Discovery
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_pcmci_future_mutation_invariance(
    phase2_cube_path: Path,
    knowledge_graph: PhysicalKnowledgeGraph,
    causal_artifact_2015: tuple[CausalDiscoveryArtifact, Path],
    tmp_path: Path,
) -> None:
    """Mutating timestamps > 2015-12-01 by +500.0 must yield bit-identical PCMCI+ artifact JSON."""
    baseline_artifact, _ = causal_artifact_2015
    ds_mut = open_cube_zarr_v3(phase2_cube_path).load()
    future_mask = pd.DatetimeIndex(ds_mut.coords["time"].values) > pd.Timestamp("2015-12-01")
    assert int(np.sum(future_mask)) > 0

    for var_name in CAUSAL_CANDIDATE_VARS:
        arr = ds_mut[var_name].to_numpy().copy()
        arr[future_mask, :] = arr[future_mask, :] + 500.0
        ds_mut[var_name] = (("time", "unit_id"), arr)

    mutated_path = tmp_path / "ladakh_pcmci_mutated.zarr"
    write_cube_zarr_v3(ds_mut, mutated_path)

    mutated_artifact = run_regime_causal_discovery(
        mutated_path,
        knowledge_graph,
        train_end_date="2015-12-01",
        target_vars=("snow_cover_pct", "lst_c"),
        tau_max=3,
        pc_alpha=0.05,
        alpha_level=0.05,
    )

    assert baseline_artifact.model_dump_json() == mutated_artifact.model_dump_json()


# ---------------------------------------------------------------------------
# 6. Validated Expert Graph Templates & Lab Script Hygiene
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_pathway_templates_validate_ontology_and_enrich_with_causal_lags(
    knowledge_graph: PhysicalKnowledgeGraph,
    causal_artifact_2015: tuple[CausalDiscoveryArtifact, Path],
) -> None:
    """Verify all 5 pathway templates validate against ontology and enrich with PCMCI+ lags."""
    artifact, _ = causal_artifact_2015
    expected_pathways = {
        "climatology",
        "thermodynamic",
        "atmospheric",
        "satellite",
        "dynamical_seas5",
    }

    # Without causal artifact: falls back cleanly to ontology allowed lags
    base_templates = build_pathway_templates(knowledge_graph)
    assert set(base_templates.keys()) == expected_pathways
    for tmpl in base_templates.values():
        assert isinstance(tmpl, ExpertGraphTemplate)
        assert tmpl.regime_lags_by_subregion_season == {}
        for var_name in tmpl.input_variables + tmpl.fallback_variables:
            knowledge_graph.get_node(var_name)
        for neuron_name in tmpl.required_neurons:
            assert neuron_name in list_neurons()

    assert "sar_wet_snow" in base_templates["satellite"].fallback_variables

    # With causal artifact: enriches regime_lags_by_subregion_season
    enriched = build_pathway_templates(knowledge_graph, causal_artifact=artifact)
    assert set(enriched.keys()) == expected_pathways
    assert "Zanskar:DJF" in enriched["atmospheric"].regime_lags_by_subregion_season
    z_djf_lags = enriched["atmospheric"].regime_lags_by_subregion_season["Zanskar:DJF"]
    assert "wd_index" in z_djf_lags or "precip_mm" in z_djf_lags

    # Confirm lab verification script has zero banned imports
    lab_script = REPO_ROOT / "scripts" / "verify_phase02_lab.py"
    assert lab_script.is_file()
    source = lab_script.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(lab_script))
    banned = {"neo4j", "pymilvus", "milvus", "kubernetes"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert alias.name.split(".")[0].lower() not in banned
        elif isinstance(node, ast.ImportFrom) and node.module:
            assert node.module.split(".")[0].lower() not in banned
    assert re.search(r"\b(neo4j|pymilvus|milvus|kubernetes)\b", source, re.IGNORECASE) is None
