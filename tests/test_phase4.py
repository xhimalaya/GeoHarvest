"""Phase 4 acceptance, anti-leakage, E01/E02 baseline, metrics, and hindcast test suite."""

from __future__ import annotations

import math
import re
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import xarray as xr
from pydantic import ValidationError

from geoharvest_ai.contracts.schemas import ExpertForecast
from geoharvest_ai.data import CORE_VARIABLES, generate_synthetic_ladakh_cube, write_cube_zarr_v3
from geoharvest_ai.evaluation import (
    anomaly_correlation_coeff,
    calibration_ratio,
    compute_stratified_metrics,
    empirical_coverage,
    extreme_brier_skill_score,
    gaussian_crps,
    mae,
    rmse,
    skill_score_vs_baseline,
)
from geoharvest_ai.experts import create_expert, list_experts
from geoharvest_ai.hindcast import (
    HindcastRunConfig,
    HindcastSplitConfig,
    RandomForestBaselineExpert,
    XGBoostBaselineExpert,
    add_rolling_past_expert_errors,
    assert_no_temporal_leakage,
    generate_rolling_folds,
    run_rolling_hindcast,
)
from geoharvest_ai.knowledge import PhysicalKnowledgeGraph

REPO_ROOT = Path(__file__).resolve().parents[1]
ONTOLOGY_PATH = REPO_ROOT / "configs" / "physical_ontology.yaml"
DATA_SOURCES_PATH = REPO_ROOT / "configs" / "data_sources.yaml"
DEFAULT_CONFIG_PATH = REPO_ROOT / "configs" / "hindcast_default.yaml"

ALL_NINE_EXPERTS: tuple[str, ...] = (
    "rf_baseline",
    "xgb_baseline",
    "static_gnn",
    "physics_gnn",
    "climatology",
    "thermodynamic",
    "atmospheric",
    "satellite",
    "dynamical_seas5",
)


@pytest.fixture(scope="module")
def kg() -> PhysicalKnowledgeGraph:
    return PhysicalKnowledgeGraph.from_yaml(ONTOLOGY_PATH)


@pytest.fixture(scope="module")
def synthetic_cube_path(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cube_path = tmp_path_factory.mktemp("phase4_cube") / "ladakh.zarr"
    # 16-year slice (2005-2020: 10-yr burn-in + 3-yr OOF + 2-yr blind) includes all injected
    # 2017-2019 test events while keeping CPU unit tests well under 45 seconds.
    generate_synthetic_ladakh_cube(cube_path, start="2005-01-01", end="2020-12-01", seed=42)
    return cube_path


@pytest.fixture(scope="module")
def synthetic_cube(synthetic_cube_path: Path) -> xr.Dataset:
    from geoharvest_ai.data import open_cube_zarr_v3

    return open_cube_zarr_v3(synthetic_cube_path).load()


# ---------------------------------------------------------------------------
# 1. Temporal Leakage Guard & Split Configuration Validation
# ---------------------------------------------------------------------------


def test_temporal_leakage_guard_and_split_validation() -> None:
    train_dates = pd.date_range("1981-01-01", "2000-12-01", freq="MS")

    # Valid call passes cleanly
    assert_no_temporal_leakage(
        train_dates, date(2001, 1, 1), date(2001, 2, 1), lead_months=1
    )
    assert_no_temporal_leakage(
        train_dates, date(2000, 12, 1), date(2001, 3, 1), lead_months=3
    )

    # Off-by-one training date > issuance date MUST raise
    with pytest.raises(ValueError, match="Temporal leakage"):
        assert_no_temporal_leakage(
            pd.date_range("1981-01-01", "2001-02-01", freq="MS"),
            date(2001, 1, 1),
            date(2001, 2, 1),
            lead_months=1,
        )

    # Empty train_dates MUST raise
    with pytest.raises(ValueError, match="cannot be empty"):
        assert_no_temporal_leakage([], date(2001, 1, 1), date(2001, 2, 1), lead_months=1)

    # target_date <= issuance_date MUST raise
    with pytest.raises(ValueError, match="Invalid forecast horizon"):
        assert_no_temporal_leakage(
            train_dates, date(2001, 1, 1), date(2001, 1, 1), lead_months=1
        )

    # Wrong lead offset MUST raise
    with pytest.raises(ValueError, match="Lead mismatch"):
        assert_no_temporal_leakage(
            train_dates, date(2001, 1, 1), date(2001, 4, 1), lead_months=1
        )

    # Supervised train_target_dates > issuance_date MUST raise
    with pytest.raises(ValueError, match="Supervised target leakage"):
        assert_no_temporal_leakage(
            train_dates,
            date(2000, 12, 1),
            date(2001, 3, 1),
            lead_months=3,
            train_target_dates=[pd.Timestamp("2001-01-01")],
        )

    # Overlapping OOF and blind_test splits MUST fail Pydantic validation
    with pytest.raises(ValidationError):
        HindcastSplitConfig(
            burn_in_end=date(2000, 12, 1),
            oof_start=date(2001, 1, 1),
            oof_end=date(2021, 1, 1),
            blind_start=date(2021, 1, 1),
            blind_end=date(2025, 12, 1),
        )

    # Default YAML loads cleanly and generates non-overlapping OOF & blind folds
    cfg = HindcastRunConfig.from_yaml(DEFAULT_CONFIG_PATH)
    assert cfg.experts == ALL_NINE_EXPERTS
    times = pd.date_range("1981-01-01", "2025-12-01", freq="MS")
    folds = generate_rolling_folds(times, cfg.split, lead_months=3)
    oof_folds = [f for f in folds if f.split == "oof"]
    blind_folds = [f for f in folds if f.split == "blind_test"]
    assert len(oof_folds) >= 15
    assert len(blind_folds) >= 4
    assert all(f.fit_end_date <= cfg.split.oof_end for f in oof_folds)
    assert max(d for f in oof_folds for d in f.issuance_dates) < min(
        d for f in blind_folds for d in f.issuance_dates
    )


# ---------------------------------------------------------------------------
# 2. E01 (rf_baseline) & E02 (xgb_baseline) Contracts & Anti-Leakage
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("expert_name", "expected_cls"),
    [
        ("rf_baseline", RandomForestBaselineExpert),
        ("xgb_baseline", XGBoostBaselineExpert),
    ],
)
def test_e01_and_e02_baselines_register_and_pass_future_mutation_invariance(
    synthetic_cube: xr.Dataset,
    kg: PhysicalKnowledgeGraph,
    expert_name: str,
    expected_cls: type[object],
) -> None:
    assert set(ALL_NINE_EXPERTS).issubset(set(list_experts()))
    clean_exp = create_expert(expert_name, seed=42)
    mut_exp = create_expert(expert_name, seed=42)
    assert isinstance(clean_exp, expected_cls)

    ds_mut = synthetic_cube.copy(deep=True)
    future_mask = pd.DatetimeIndex(ds_mut.coords["time"].values) > pd.Timestamp("2015-12-01")
    for var_name in CORE_VARIABLES:
        arr = ds_mut[var_name].to_numpy().astype(np.float64).copy()
        fin_fut = future_mask[:, None] & np.isfinite(arr)
        arr[fin_fut] = arr[fin_fut] + 500.0
        ds_mut[var_name] = (("time", "unit_id"), arr)

    clean_exp.fit(
        synthetic_cube,
        target_var="snow_cover_anomaly",
        lead_months=1,
        fit_end_date="2015-12-01",
        kg=kg,
    )
    mut_exp.fit(
        ds_mut,
        target_var="snow_cover_anomaly",
        lead_months=1,
        fit_end_date="2015-12-01",
        kg=kg,
    )

    clean_fcs = clean_exp.predict(synthetic_cube, issuance_date="2015-12-01", lead_months=1, kg=kg)
    mut_fcs = mut_exp.predict(ds_mut, issuance_date="2015-12-01", lead_months=1, kg=kg)

    assert len(clean_fcs) == synthetic_cube.sizes["unit_id"]
    for c_fc, m_fc in zip(clean_fcs, mut_fcs, strict=True):
        assert isinstance(c_fc, ExpertForecast)
        assert math.isfinite(c_fc.point_pred)
        assert math.isfinite(c_fc.pred_std) and c_fc.pred_std > 0.0
        assert c_fc.point_pred == m_fc.point_pred
        assert c_fc.pred_std == m_fc.pred_std


# ---------------------------------------------------------------------------
# 3. Climate-Grade Evaluation Metrics Accuracy
# ---------------------------------------------------------------------------


def test_climate_evaluation_metrics_accuracy_and_edge_cases() -> None:
    rng = np.random.default_rng(123)

    # Analytic Gaussian CRPS vs Monte Carlo numerical integration:
    # CRPS(N(mu, sigma^2), y) = E|X - y| - 0.5 * E|X - X'|
    mu = np.array([0.5, -1.2, 0.0, 2.1])
    sigma = np.array([0.8, 1.5, 0.4, 1.1])
    y = np.array([0.2, -0.5, 0.9, 1.8])
    analytic = gaussian_crps(y, mu, sigma)

    n_mc = 120_000
    x1 = rng.normal(loc=mu[:, None], scale=sigma[:, None], size=(len(y), n_mc))
    x2 = rng.normal(loc=mu[:, None], scale=sigma[:, None], size=(len(y), n_mc))
    mc_per_sample = np.mean(np.abs(x1 - y[:, None]), axis=1) - 0.5 * np.mean(
        np.abs(x1 - x2), axis=1
    )
    mc_crps = float(np.mean(mc_per_sample))
    assert np.isclose(analytic, mc_crps, atol=2e-3)

    # Extreme Brier Skill Score: sharp accurate tail forecast > 0, wrong tail forecast < 0
    y_obs = rng.normal(0.0, 1.0, size=600)
    thr_high = float(np.percentile(y_obs, 90))
    thr_low = float(np.percentile(y_obs, 10))
    sharp_good = y_obs + rng.normal(0.0, 0.25, size=600)
    sharp_bad = -y_obs
    std_vec = np.full(600, 0.35)

    bss_high_good = extreme_brier_skill_score(
        y_obs, sharp_good, std_vec, thr_high, tail="high", base_rate=0.10
    )
    bss_high_bad = extreme_brier_skill_score(
        y_obs, sharp_bad, std_vec, thr_high, tail="high", base_rate=0.10
    )
    bss_low_good = extreme_brier_skill_score(
        y_obs, sharp_good, std_vec, thr_low, tail="low", base_rate=0.10
    )
    assert bss_high_good > 0.3
    assert bss_low_good > 0.3
    assert bss_high_bad < 0.0

    # ACC zero-variance edge case returns 0.0 cleanly (not NaN)
    assert anomaly_correlation_coeff([1.0, 1.0, 1.0], [0.1, 0.2, 0.3]) == 0.0
    assert np.isclose(anomaly_correlation_coeff([1.0, 2.0, 3.0], [2.0, 4.0, 6.0]), 1.0)
    assert np.isclose(rmse([1.0, 3.0], [2.0, 2.0]), 1.0)
    assert np.isclose(mae([1.0, 3.0], [2.0, 2.0]), 1.0)
    assert np.isclose(skill_score_vs_baseline(0.75, 1.00), 0.25)
    assert np.isclose(calibration_ratio([1.0, 3.0], [2.0, 2.0], [0.5, 0.5]), 2.0)
    assert np.isclose(empirical_coverage([0.0, 2.0], [-1.0, 0.0], [1.0, 1.0]), 0.5)


# ---------------------------------------------------------------------------
# 4. Leak-Free Rolling Past Expert Error Computation
# ---------------------------------------------------------------------------


def test_rolling_past_expert_errors_strictly_exclude_unverified_future_targets() -> None:
    """Error from a lead=3 forecast (2010-01 -> 2010-04) MUST NOT appear before 2010-04."""
    rows = [
        # Issued 2010-01 -> target 2010-04: HUGE error of +100.0
        {
            "target_variable": "snow_cover_anomaly",
            "lead_months": 3,
            "unit_id": "Zanskar_4000_5000",
            "issuance_date": pd.Timestamp("2010-01-01"),
            "target_date": pd.Timestamp("2010-04-01"),
            "pred_climatology": 100.0,
            "obs_target_anomaly": 0.0,
        },
        # Issued 2010-02 -> target 2010-05: target 2010-04 is NOT realized yet!
        {
            "target_variable": "snow_cover_anomaly",
            "lead_months": 3,
            "unit_id": "Zanskar_4000_5000",
            "issuance_date": pd.Timestamp("2010-02-01"),
            "target_date": pd.Timestamp("2010-05-01"),
            "pred_climatology": 1.0,
            "obs_target_anomaly": 0.0,
        },
        # Issued 2010-03 -> target 2010-06: target 2010-04 is STILL NOT realized yet!
        {
            "target_variable": "snow_cover_anomaly",
            "lead_months": 3,
            "unit_id": "Zanskar_4000_5000",
            "issuance_date": pd.Timestamp("2010-03-01"),
            "target_date": pd.Timestamp("2010-06-01"),
            "pred_climatology": 1.0,
            "obs_target_anomaly": 0.0,
        },
        # Issued 2010-04 -> target 2010-07: target 2010-04 IS NOW realized (<= 2010-04)!
        {
            "target_variable": "snow_cover_anomaly",
            "lead_months": 3,
            "unit_id": "Zanskar_4000_5000",
            "issuance_date": pd.Timestamp("2010-04-01"),
            "target_date": pd.Timestamp("2010-07-01"),
            "pred_climatology": 1.0,
            "obs_target_anomaly": 0.0,
        },
        # Issued 2010-05 -> target 2010-08: both 2010-04 (err=100) and 2010-05 (err=1) realized!
        {
            "target_variable": "snow_cover_anomaly",
            "lead_months": 3,
            "unit_id": "Zanskar_4000_5000",
            "issuance_date": pd.Timestamp("2010-05-01"),
            "target_date": pd.Timestamp("2010-08-01"),
            "pred_climatology": 1.0,
            "obs_target_anomaly": 0.0,
        },
    ]
    df = pd.DataFrame(rows)
    res = add_rolling_past_expert_errors(df, ["climatology"], window_months=24)

    # Rows 0, 1, 2 (issued 2010-01, 02, 03): ZERO verified past targets yet
    for idx in (0, 1, 2):
        assert int(res.loc[idx, "past_verified_count"]) == 0
        assert math.isnan(float(res.loc[idx, "rolling_mae_climatology"]))
        assert math.isnan(float(res.loc[idx, "rolling_rmse_climatology"]))

    # Row 3 (issued 2010-04): sees ONLY target=2010-04 (err=100.0)
    assert int(res.loc[3, "past_verified_count"]) == 1
    assert np.isclose(float(res.loc[3, "rolling_mae_climatology"]), 100.0)
    assert np.isclose(float(res.loc[3, "rolling_rmse_climatology"]), 100.0)

    # Row 4 (issued 2010-05): sees target=2010-04 (err=100.0) and target=2010-05 (err=1.0)
    assert int(res.loc[4, "past_verified_count"]) == 2
    assert np.isclose(float(res.loc[4, "rolling_mae_climatology"]), 50.5)
    assert np.isclose(
        float(res.loc[4, "rolling_rmse_climatology"]),
        math.sqrt((100.0**2 + 1.0**2) / 2.0),
    )


# ---------------------------------------------------------------------------
# 5. End-to-End Fast Rolling Hindcast + Future-Mutation Invariance + MLflow
# ---------------------------------------------------------------------------


def test_end_to_end_rolling_hindcast_parquet_and_future_mutation_invariance(
    synthetic_cube_path: Path,
    synthetic_cube: xr.Dataset,
    tmp_path: Path,
) -> None:
    """Compact 6-year rolling hindcast across all 9 experts + +500 future-mutation invariance."""
    split_cfg = HindcastSplitConfig(
        burn_in_end=date(2014, 12, 1),
        oof_start=date(2015, 1, 1),
        oof_end=date(2017, 12, 1),
        blind_start=date(2018, 1, 1),
        blind_end=date(2019, 12, 1),
        refit_stride_months=12,
    )
    clean_out = tmp_path / "clean_hindcast"
    cfg_clean = HindcastRunConfig(
        target_variables=("snow_cover_anomaly",),
        lead_months=(1,),
        experts=ALL_NINE_EXPERTS,
        split=split_cfg,
        use_causal_discovery=False,
        gnn_epochs=6,
        sensor_qc_mode="per_fold",
        ontology_path=str(ONTOLOGY_PATH),
        data_sources_path=str(DATA_SOURCES_PATH),
        output_dir=str(clean_out),
    )

    res_clean = run_rolling_hindcast(synthetic_cube_path, cfg_clean, enable_mlflow=False)
    assert res_clean.oof_path.is_file()
    assert res_clean.blind_test_path.is_file()
    assert res_clean.metrics_path.is_file()
    assert res_clean.oof_rows > 0
    assert res_clean.blind_rows > 0

    oof_clean = pd.read_parquet(res_clean.oof_path)
    blind_clean = pd.read_parquet(res_clean.blind_test_path)

    # Strict OOF vs blind_test separation
    assert pd.to_datetime(oof_clean["issuance_date"]).max() <= pd.Timestamp("2017-12-01")
    assert pd.to_datetime(oof_clean["target_date"]).max() <= pd.Timestamp("2017-12-01")
    assert pd.to_datetime(blind_clean["issuance_date"]).min() >= pd.Timestamp("2018-01-01")

    # All 9 experts present with zero NaNs in required predictions & target
    for df_part in (oof_clean, blind_clean):
        assert not df_part["obs_target_anomaly"].isna().any()
        assert not df_part["sensor_qc_score_at_issue"].isna().any()
        for exp in ALL_NINE_EXPERTS:
            assert f"pred_{exp}" in df_part.columns
            assert f"std_{exp}" in df_part.columns
            assert f"available_{exp}" in df_part.columns
            assert f"rolling_mae_{exp}" in df_part.columns
            assert not df_part[f"pred_{exp}"].isna().any()
            assert (df_part[f"std_{exp}"] > 0.0).all()

    # Verify SensorQC flags the injected March 2017 hard-bound fault in OOF
    mar_2017 = oof_clean[
        (pd.to_datetime(oof_clean["issuance_date"]) == pd.Timestamp("2017-03-01"))
        & (oof_clean["unit_id"] == "Nubra_3000_4000")
    ]
    assert len(mar_2017) == 1
    assert bool(mar_2017["sensor_qc_flagged_at_issue"].iloc[0]) is True

    # Verify stratified metrics table computed cleanly for all 9 experts
    strat_df = compute_stratified_metrics(
        oof_clean, ALL_NINE_EXPERTS, group_by=("target_variable", "lead_months")
    )
    assert set(strat_df["expert"]) == set(ALL_NINE_EXPERTS)
    assert strat_df["rmse"].notna().all()
    assert strat_df["crps"].notna().all()

    # Strict anti-leakage mutation: corrupt ALL cube values strictly > 2017-12-01 by +500.0
    ds_mut = synthetic_cube.copy(deep=True)
    future_mask = pd.DatetimeIndex(ds_mut.coords["time"].values) > pd.Timestamp("2017-12-01")
    for var_name in CORE_VARIABLES:
        arr = ds_mut[var_name].to_numpy().astype(np.float64).copy()
        fin_fut = future_mask[:, None] & np.isfinite(arr)
        arr[fin_fut] = arr[fin_fut] + 500.0
        ds_mut[var_name] = (("time", "unit_id"), arr)

    mut_cube_path = tmp_path / "mutated.zarr"
    write_cube_zarr_v3(ds_mut, mut_cube_path)

    mut_out = tmp_path / "mut_hindcast"
    cfg_mut = cfg_clean.model_copy(update={"output_dir": str(mut_out)})
    res_mut = run_rolling_hindcast(
        mut_cube_path, cfg_mut, enable_mlflow=False, splits_to_run=("oof",)
    )
    oof_mut = pd.read_parquet(res_mut.oof_path)

    assert len(oof_clean) == len(oof_mut)
    for exp in ALL_NINE_EXPERTS:
        assert np.allclose(
            oof_clean[f"pred_{exp}"].to_numpy(),
            oof_mut[f"pred_{exp}"].to_numpy(),
            atol=1e-6,
        ), f"Future leakage detected in OOF hindcast pred_{exp}"
        assert np.allclose(
            oof_clean[f"std_{exp}"].to_numpy(),
            oof_mut[f"std_{exp}"].to_numpy(),
            atol=1e-6,
        ), f"Future leakage detected in OOF hindcast std_{exp}"
        assert np.allclose(
            oof_clean[f"rolling_mae_{exp}"].to_numpy(),
            oof_mut[f"rolling_mae_{exp}"].to_numpy(),
            atol=1e-6,
            equal_nan=True,
        )
    assert np.allclose(
        oof_clean["obs_target_anomaly"].to_numpy(),
        oof_mut["obs_target_anomaly"].to_numpy(),
        atol=1e-6,
    )


def test_mlflow_local_tracking_and_lab_verifier_no_banned_imports(
    synthetic_cube_path: Path,
    tmp_path: Path,
) -> None:
    """Smoke-test local MLflow SQLite tracking and verify lab script has zero banned imports."""
    lab_script = REPO_ROOT / "scripts" / "verify_phase04_lab.py"
    assert lab_script.is_file()
    banned = re.compile(r"\b(neo4j|pymilvus|milvus|kubernetes)\b", re.IGNORECASE)
    assert not banned.search(lab_script.read_text(encoding="utf-8"))

    cfg = HindcastRunConfig(
        target_variables=("snow_cover_anomaly",),
        lead_months=(1,),
        experts=("climatology", "dynamical_seas5"),
        split=HindcastSplitConfig(
            burn_in_end=date(2016, 12, 1),
            oof_start=date(2017, 1, 1),
            oof_end=date(2017, 12, 1),
            blind_start=date(2018, 1, 1),
            blind_end=date(2018, 12, 1),
            refit_stride_months=12,
        ),
        use_causal_discovery=False,
        ontology_path=str(ONTOLOGY_PATH),
        data_sources_path=str(DATA_SOURCES_PATH),
        output_dir=str(tmp_path / "mlflow_out"),
        mlflow_tracking_dir=str(tmp_path / "mlruns"),
    )
    res = run_rolling_hindcast(synthetic_cube_path, cfg, enable_mlflow=True)
    assert res.mlflow_run_id is not None and len(res.mlflow_run_id) > 0
    assert (tmp_path / "mlruns" / "mlflow.db").is_file()
