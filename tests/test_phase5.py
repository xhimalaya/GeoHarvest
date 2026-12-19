"""Phase 5 acceptance, anti-leakage, conformal calibration, feedback replay, and E01-E09 tests."""

from __future__ import annotations

import math
import re
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from pydantic import ValidationError

from geoharvest_ai.evaluation import (
    calibration_ratio,
    empirical_coverage,
    record_ablation_to_observatory,
    run_e01_e09_ablation,
)
from geoharvest_ai.experts.base import month_to_season
from geoharvest_ai.hindcast.runner import add_rolling_past_expert_errors
from geoharvest_ai.knowledge import PhysicalKnowledgeGraph
from geoharvest_ai.meta import (
    FIVE_PATHWAY_EXPERTS,
    SIX_PHYSICS_EXPERTS,
    AdaptiveSplitConformalCalibrator,
    EqualWeightCombiner,
    FFORMAContextualCombiner,
    HistoricalFeedbackReplayEngine,
    MetaForecastResult,
    PhysicsConstrainedDynamicCombiner,
    RegularizedStackingCombiner,
    apply_physical_guardrails,
    chronological_oof_split,
    extract_issuance_context_features,
    strip_evaluation_columns,
)
from geoharvest_ai.ops import ObservatoryStore

REPO_ROOT = Path(__file__).resolve().parents[1]
ONTOLOGY_PATH = REPO_ROOT / "configs" / "physical_ontology.yaml"
DATA_SOURCES_PATH = REPO_ROOT / "configs" / "data_sources.yaml"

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

_SUBREGIONS: tuple[str, ...] = ("Leh", "Nubra", "Zanskar", "Changthang")
_ELEV_MIDS: tuple[float, ...] = (3500.0, 4500.0, 5750.0)


def _build_synthetic_hindcast_tables(
    *,
    lead_months: int = 1,
    seed: int = 42,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Generate realistic Phase 4 schema OOF (48 mo) and blind-test (24 mo) DataFrames."""
    rng = np.random.default_rng(seed)
    all_dates = pd.date_range("2014-01-01", "2019-12-01", freq="MS")
    rows: list[dict[str, object]] = []

    for iss_ts in all_dates:
        tgt_ts = iss_ts + pd.DateOffset(months=lead_months)
        split = "oof" if iss_ts <= pd.Timestamp("2017-12-01") else "blind_test"
        tgt_month = int(tgt_ts.month)
        season = month_to_season(tgt_month)

        for sub in _SUBREGIONS:
            for elev_m in _ELEV_MIDS:
                low_m = int(elev_m - 500) if elev_m < 5000 else 5000
                high_m = int(elev_m + 500) if elev_m < 5000 else 6500
                uid = f"{sub}_{low_m}_{high_m}"

                y_true = float(rng.normal(0.0, 1.0))
                cloud_f = float(np.clip(rng.beta(2.0, 3.0), 0.0, 1.0))
                opt_avail = cloud_f <= 0.8
                sar_avail = True
                qc_score = 0.95 if rng.random() > 0.03 else 0.20

                # Regime-dependent expert noise levels (so FFORMA/E08 learn real regime shifts)
                winter_wet = sub in ("Zanskar", "Nubra") and season == "DJF"
                warm_dry = sub in ("Changthang", "Leh") and season in ("MAM", "JJA")

                noise_scale = {
                    "climatology": 0.95,
                    "thermodynamic": 0.45 if warm_dry else 0.85,
                    "atmospheric": 0.40 if winter_wet else 0.80,
                    "satellite": (0.50 if opt_avail else 1.20) if warm_dry else 0.85,
                    "dynamical_seas5": 0.75,
                    "physics_gnn": 0.38 if winter_wet else 0.52,
                    "static_gnn": 0.65,
                    "rf_baseline": 0.58,
                    "xgb_baseline": 0.55,
                }

                # Seasonal climatology mean/std matching synthetic Ladakh snow cover
                clim_mean = 75.0 if season == "DJF" else (5.0 if season in ("JJA", "SON") else 30.0)
                clim_std = 12.0 if season == "DJF" else 6.0

                row: dict[str, object] = {
                    "fold_id": f"{split}_L{lead_months}_001",
                    "split": split,
                    "fit_end_date": pd.Timestamp("2013-12-01")
                    if split == "oof"
                    else pd.Timestamp("2017-12-01"),
                    "target_variable": "snow_cover_anomaly",
                    "issuance_date": iss_ts,
                    "target_date": tgt_ts,
                    "lead_months": lead_months,
                    "unit_id": uid,
                    "subregion": sub,
                    "elev_mid_m": elev_m,
                    "season": season,
                    "target_month": tgt_month,
                    "cloud_fraction_at_issue": cloud_f,
                    "optical_available_at_issue": opt_avail,
                    "sar_available_at_issue": sar_avail,
                    "missing_modality_count": 0 if opt_avail else 1,
                    "sensor_qc_score_at_issue": qc_score,
                    "sensor_qc_flagged_at_issue": qc_score < 0.5,
                    "obs_target_anomaly": y_true,
                    "obs_raw_value": clim_mean + y_true * clim_std,
                    "obs_clim_mean": clim_mean,
                    "obs_clim_std": clim_std,
                    "obs_q10_threshold": -1.28155,
                    "obs_q90_threshold": 1.28155,
                }

                for exp in ALL_NINE_EXPERTS:
                    sig = noise_scale[exp]
                    pred_v = float(0.85 * y_true + rng.normal(0.0, sig))
                    # Deliberately slightly under-dispersed std so conformal calibration calibrates
                    std_v = float(max(0.15, sig * 0.72))
                    row[f"pred_{exp}"] = pred_v
                    row[f"std_{exp}"] = std_v
                    row[f"available_{exp}"] = True
                    row[f"phys_viol_count_{exp}"] = (
                        1 if (exp == "static_gnn" and rng.random() < 0.2) else 0
                    )
                    row[f"advisory_count_{exp}"] = (
                        1 if (exp == "satellite" and not opt_avail) else 0
                    )

                rows.append(row)

    full_df = pd.DataFrame(rows)
    full_df = add_rolling_past_expert_errors(full_df, ALL_NINE_EXPERTS, window_months=18)
    oof_df = full_df[full_df["split"] == "oof"].reset_index(drop=True)
    blind_df = full_df[full_df["split"] == "blind_test"].reset_index(drop=True)
    return oof_df, blind_df


@pytest.fixture(scope="module")
def kg() -> PhysicalKnowledgeGraph:
    return PhysicalKnowledgeGraph.from_yaml(ONTOLOGY_PATH)


@pytest.fixture(scope="module")
def synthetic_tables() -> tuple[pd.DataFrame, pd.DataFrame]:
    return _build_synthetic_hindcast_tables(lead_months=1, seed=42)


# ---------------------------------------------------------------------------
# 1. Strict Feature Allowlist, Schema Validation & Anti-Leakage Guard
# ---------------------------------------------------------------------------


def test_strict_feature_allowlist_and_blind_mutation_invariance(
    synthetic_tables: tuple[pd.DataFrame, pd.DataFrame],
) -> None:
    oof_df, blind_df = synthetic_tables

    # MetaForecastResult strict Pydantic validation
    valid_res = MetaForecastResult(
        experiment_id="E09",
        issuance_date=date(2021, 1, 1),
        target_date=date(2021, 2, 1),
        lead_months=1,
        unit_id="Zanskar_4000_5000",
        subregion="Zanskar",
        season="DJF",
        target_variable="snow_cover_anomaly",
        combined_pred=0.4,
        raw_combined_pred=0.4,
        ensemble_std=0.5,
        calibrated_std=0.6,
        lower_80=-0.3,
        upper_80=1.1,
        lower_90=-0.6,
        upper_90=1.4,
        expert_weights={"climatology": 0.4, "physics_gnn": 0.6},
    )
    assert MetaForecastResult.model_validate_json(valid_res.model_dump_json()) == valid_res

    with pytest.raises(ValidationError):
        MetaForecastResult(
            experiment_id="E09",
            issuance_date=date(2021, 1, 1),
            target_date=date(2021, 2, 1),
            lead_months=1,
            unit_id="Zanskar_4000_5000",
            subregion="Zanskar",
            season="DJF",
            target_variable="snow_cover_anomaly",
            combined_pred=0.4,
            raw_combined_pred=0.4,
            ensemble_std=0.5,
            calibrated_std=0.6,
            lower_80=-0.3,
            upper_80=1.1,
            lower_90=-0.6,
            upper_90=1.4,
            expert_weights={"climatology": 0.4, "physics_gnn": 0.4},  # sums to 0.8 != 1.0
        )

    # extract_issuance_context_features MUST reject any obs_* or target_date column
    with pytest.raises(ValueError, match="Anti-leakage violation"):
        extract_issuance_context_features(oof_df, FIVE_PATHWAY_EXPERTS)

    df_only_target_date = strip_evaluation_columns(oof_df).assign(
        target_date=oof_df["target_date"]
    )
    with pytest.raises(ValueError, match="Anti-leakage violation"):
        extract_issuance_context_features(df_only_target_date, FIVE_PATHWAY_EXPERTS)

    clean_ctx = extract_issuance_context_features(
        strip_evaluation_columns(oof_df), FIVE_PATHWAY_EXPERTS
    )
    assert not any(c.startswith("obs_") or c == "target_date" for c in clean_ctx.columns)
    assert "cloud_fraction_at_issue" in clean_ctx.columns
    assert "rolling_mae_climatology" in clean_ctx.columns

    # Fitting E05-E08 + AdaptiveSplitConformalCalibrator on OOF must be bit-for-bit invariant
    # when blind_test obs_target_anomaly is corrupted by +500.0
    blind_mut = blind_df.copy()
    blind_mut["obs_target_anomaly"] = blind_mut["obs_target_anomaly"] + 500.0
    blind_mut["obs_raw_value"] = blind_mut["obs_raw_value"] + 500.0

    fit_mask, cal_mask = chronological_oof_split(oof_df, val_fraction=0.25)
    oof_fit = oof_df.loc[fit_mask].reset_index(drop=True)
    oof_cal = oof_df.loc[cal_mask].reset_index(drop=True)

    combiners = [
        EqualWeightCombiner(FIVE_PATHWAY_EXPERTS, seed=42),
        RegularizedStackingCombiner(FIVE_PATHWAY_EXPERTS, seed=42),
        FFORMAContextualCombiner(FIVE_PATHWAY_EXPERTS, seed=42),
        PhysicsConstrainedDynamicCombiner(SIX_PHYSICS_EXPERTS, seed=42),
    ]
    for comb in combiners:
        comb.fit(oof_fit)
        cal = AdaptiveSplitConformalCalibrator().fit(comb.predict_weights_and_combined(oof_cal))
        p_clean = cal.calibrate(comb.predict_weights_and_combined(blind_df))
        p_mut = cal.calibrate(comb.predict_weights_and_combined(blind_mut))

        np.testing.assert_array_equal(
            p_clean["combined_pred"].to_numpy(), p_mut["combined_pred"].to_numpy()
        )
        np.testing.assert_array_equal(
            p_clean["calibrated_std"].to_numpy(), p_mut["calibrated_std"].to_numpy()
        )
        np.testing.assert_array_equal(
            p_clean["lower_90"].to_numpy(), p_mut["lower_90"].to_numpy()
        )


# ---------------------------------------------------------------------------
# 2. Simplex & Availability Masking Invariants (E05-E08)
# ---------------------------------------------------------------------------


def test_simplex_and_availability_masking_invariants(
    synthetic_tables: tuple[pd.DataFrame, pd.DataFrame],
) -> None:
    oof_df, blind_df = synthetic_tables
    blind_no_sat = blind_df.copy()
    blind_no_sat["available_satellite"] = False
    blind_no_sat.loc[0, "pred_satellite"] = np.nan

    for comb in (
        EqualWeightCombiner(FIVE_PATHWAY_EXPERTS, seed=42).fit(oof_df),
        RegularizedStackingCombiner(FIVE_PATHWAY_EXPERTS, seed=42).fit(oof_df),
        FFORMAContextualCombiner(FIVE_PATHWAY_EXPERTS, seed=42).fit(oof_df),
        PhysicsConstrainedDynamicCombiner(SIX_PHYSICS_EXPERTS, seed=42).fit(oof_df),
    ):
        res = comb.predict_weights_and_combined(blind_no_sat)
        w_cols = [f"weight_{e}" for e in comb.expert_names]
        w_mat = res[w_cols].to_numpy(dtype=np.float64)

        assert np.all(np.isfinite(w_mat))
        assert np.all(w_mat >= 0.0)
        np.testing.assert_allclose(np.sum(w_mat, axis=1), 1.0, atol=1e-9)
        # Satellite forced unavailable => weight_satellite MUST be 0.0 exactly on every row
        np.testing.assert_array_equal(res["weight_satellite"].to_numpy(), 0.0)
        assert np.all(np.isfinite(res["combined_pred"].to_numpy()))
        assert np.all(res["ensemble_std"].to_numpy() >= 1e-3)


# ---------------------------------------------------------------------------
# 3. Physics Gating (E08) & Post-Hoc Physical Guardrails
# ---------------------------------------------------------------------------


def test_e08_physics_gating_and_post_hoc_guardrail_clamping(
    synthetic_tables: tuple[pd.DataFrame, pd.DataFrame],
    kg: PhysicalKnowledgeGraph,
) -> None:
    oof_df, blind_df = synthetic_tables
    e08 = PhysicsConstrainedDynamicCombiner(SIX_PHYSICS_EXPERTS, seed=42).fit(oof_df)
    assert e08.best_lambda_phys_ >= 0.25

    clean_rows = blind_df.head(12).copy()
    clean_rows["phys_viol_count_physics_gnn"] = 0
    viol_rows = clean_rows.copy()
    viol_rows["phys_viol_count_physics_gnn"] = 3

    p_clean = e08.predict_weights_and_combined(clean_rows)
    p_viol = e08.predict_weights_and_combined(viol_rows)

    w_clean = p_clean["weight_physics_gnn"].to_numpy()
    w_viol = p_viol["weight_physics_gnn"].to_numpy()
    assert np.all(w_viol < w_clean), (
        f"E08 physics gating failed to reduce violating physics_gnn weight: {w_viol} vs {w_clean}"
    )

    # Guardrail clamping test: extreme snow_cover_pct < 0 and > 100
    guard_df = pd.DataFrame(
        [
            {
                "target_variable": "snow_cover_anomaly",
                "combined_pred": -3.0,  # 5.0 + (-3.0)*5.0 = -10.0% < 0%
                "lower_80": -4.0,
                "upper_80": -2.0,
                "lower_90": -4.5,
                "upper_90": -1.5,
                "obs_clim_mean": 5.0,
                "obs_clim_std": 5.0,
            },
            {
                "target_variable": "snow_cover_anomaly",
                "combined_pred": 3.0,  # 90.0 + 3.0*10.0 = 120.0% > 100%
                "lower_80": 2.0,
                "upper_80": 4.0,
                "lower_90": 1.5,
                "upper_90": 4.5,
                "obs_clim_mean": 90.0,
                "obs_clim_std": 10.0,
            },
        ]
    )
    clamped = apply_physical_guardrails(guard_df, kg, clamp_to_valid_range=True)
    assert list(clamped["guardrail_clamped"]) == [True, True]
    assert np.isclose(float(clamped.loc[0, "combined_pred"]), -1.0)  # 5 + (-1)*5 = 0.0%
    assert np.isclose(float(clamped.loc[1, "combined_pred"]), 1.0)  # 90 + 1*10 = 100.0%
    assert np.isclose(float(clamped.loc[0, "raw_combined_pred"]), -3.0)
    assert np.isclose(float(clamped.loc[1, "raw_combined_pred"]), 3.0)
    for i in range(len(clamped)):
        assert (
            float(clamped.loc[i, "lower_90"])
            <= float(clamped.loc[i, "lower_80"])
            <= float(clamped.loc[i, "combined_pred"])
            <= float(clamped.loc[i, "upper_80"])
            <= float(clamped.loc[i, "upper_90"])
        )


# ---------------------------------------------------------------------------
# 4. Conformal Coverage Validity under Heteroscedastic Noise
# ---------------------------------------------------------------------------


def test_conformal_calibrator_achieves_valid_coverage_and_improves_cal_ratio() -> None:
    rng = np.random.default_rng(77)
    n_cal, n_test = 400, 800
    sub_cal = rng.choice(["Leh", "Nubra", "Zanskar", "Changthang"], size=n_cal)
    sub_test = rng.choice(["Leh", "Nubra", "Zanskar", "Changthang"], size=n_test)

    # Under-dispersed raw ensemble_std (true residual scale = 1.8 * ensemble_std)
    std_cal = rng.uniform(0.3, 1.2, size=n_cal)
    std_test = rng.uniform(0.3, 1.2, size=n_test)
    pred_cal = rng.normal(0.0, 0.8, size=n_cal)
    pred_test = rng.normal(0.0, 0.8, size=n_test)
    y_cal = pred_cal + rng.normal(0.0, 1.8 * std_cal)
    y_test = pred_test + rng.normal(0.0, 1.8 * std_test)

    df_cal = pd.DataFrame(
        {
            "subregion": sub_cal,
            "obs_target_anomaly": y_cal,
            "combined_pred": pred_cal,
            "ensemble_std": std_cal,
        }
    )
    df_test = pd.DataFrame(
        {
            "subregion": sub_test,
            "obs_target_anomaly": y_test,
            "combined_pred": pred_test,
            "ensemble_std": std_test,
        }
    )

    cal = AdaptiveSplitConformalCalibrator(min_subgroup_samples=30).fit(df_cal)
    out = cal.calibrate(df_test)

    cov_80 = empirical_coverage(y_test, out["lower_80"], out["upper_80"])
    cov_90 = empirical_coverage(y_test, out["lower_90"], out["upper_90"])
    raw_cal_rat = calibration_ratio(y_test, pred_test, std_test)
    post_cal_rat = calibration_ratio(y_test, pred_test, out["calibrated_std"])

    assert 0.74 <= cov_80 <= 0.86, f"80% coverage out of bounds: {cov_80:.3f}"
    assert 0.84 <= cov_90 <= 0.96, f"90% coverage out of bounds: {cov_90:.3f}"
    assert abs(post_cal_rat - 1.0) < abs(raw_cal_rat - 1.0)


# ---------------------------------------------------------------------------
# 5. E09 Feedback Replay Anti-Leakage (lead=3) & Spatial Support Guard
# ---------------------------------------------------------------------------


def test_e09_feedback_replay_spatial_support_and_lead3_anti_leakage(
    kg: PhysicalKnowledgeGraph,
) -> None:
    oof_l3, blind_l3 = _build_synthetic_hindcast_tables(lead_months=3, seed=99)
    fit_mask, cal_mask = chronological_oof_split(oof_l3, val_fraction=0.25)
    e08 = PhysicsConstrainedDynamicCombiner(SIX_PHYSICS_EXPERTS, seed=42).fit(oof_l3.loc[fit_mask])
    cal = AdaptiveSplitConformalCalibrator().fit(
        e08.predict_weights_and_combined(oof_l3.loc[cal_mask])
    )
    engine = HistoricalFeedbackReplayEngine(base_combiner=e08, base_calibrator=cal, kg=kg)

    # Spatial Support Guard MUST reject unaggregated point_aws against elevation_band
    with pytest.raises(ValueError, match="Spatial Support Gate failed"):
        engine.run_replay(
            blind_l3,
            obs_support="point_aws",
            aggregated_to_target=False,
            strict_spatial_support=True,
        )

    # Non-strict mode skips feedback cleanly with explicit audit flag
    _, hist_rej = engine.run_replay(
        blind_l3,
        obs_support="point_aws",
        aggregated_to_target=False,
        strict_spatial_support=False,
    )
    assert not bool(hist_rej["spatial_support_verified"].any())
    assert int(hist_rej["cumulative_verified_count"].max()) == 0

    # Lead=3 anti-leakage mutation test: corrupt target_date = 2018-06-01 by +500.0
    # (which corresponds to issuance_date = 2018-03-01)
    blind_mut = blind_l3.copy()
    mask_june = pd.to_datetime(blind_mut["target_date"]) == pd.Timestamp("2018-06-01")
    assert bool(mask_june.any())
    blind_mut.loc[mask_june, "obs_target_anomaly"] = (
        blind_mut.loc[mask_june, "obs_target_anomaly"] + 500.0
    )

    e09_clean, hist_clean = engine.run_replay(
        blind_l3, obs_support="elevation_band", aggregated_to_target=True
    )
    e09_mut, _ = engine.run_replay(
        blind_mut, obs_support="elevation_band", aggregated_to_target=True
    )

    # Issuances strictly BEFORE 2018-06-01 (including 2018-04-01 & 2018-05-01) MUST be bit-identical
    pre_june = pd.to_datetime(e09_clean["issuance_date"]) < pd.Timestamp("2018-06-01")
    assert bool(pre_june.any())
    np.testing.assert_array_equal(
        e09_clean.loc[pre_june, "combined_pred"].to_numpy(),
        e09_mut.loc[pre_june, "combined_pred"].to_numpy(),
    )
    np.testing.assert_array_equal(
        e09_clean.loc[pre_june, "calibrated_std"].to_numpy(),
        e09_mut.loc[pre_june, "calibrated_std"].to_numpy(),
    )

    # At issuance_date == 2018-06-01 (when target 2018-06-01 arrives), replay DOES update!
    at_june = pd.to_datetime(e09_clean["issuance_date"]) == pd.Timestamp("2018-06-01")
    assert bool(at_june.any())
    assert not np.allclose(
        e09_clean.loc[at_june, "calibrated_std"].to_numpy(),
        e09_mut.loc[at_june, "calibrated_std"].to_numpy(),
    )
    assert int(hist_clean["cumulative_verified_count"].iloc[-1]) > 0


# ---------------------------------------------------------------------------
# 6. End-to-End E01-E09 Ablation Suite, Observatory Helper & Lab Script Guard
# ---------------------------------------------------------------------------


def test_end_to_end_e01_e09_ablation_suite_and_observatory_ingest(
    synthetic_tables: tuple[pd.DataFrame, pd.DataFrame],
    kg: PhysicalKnowledgeGraph,
    tmp_path: Path,
) -> None:
    oof_df, blind_df = synthetic_tables
    out_dir = tmp_path / "reports"

    res = run_e01_e09_ablation(
        oof_df,
        blind_df,
        kg=kg,
        output_dir=out_dir,
        obs_support="elevation_band",
        aggregated_to_target=True,
        seed=42,
    )
    assert res.ablation_csv_path.is_file()
    assert res.ablation_md_path.is_file()
    assert res.regime_weights_csv_path.is_file()
    assert res.e09_predictions_path.is_file()
    assert res.replay_history_path.is_file()
    assert res.n_experiments == 9

    abl_df = pd.read_csv(res.ablation_csv_path)
    expected_ids = {f"E0{i}" for i in range(1, 10)}
    assert set(abl_df["experiment_id"]) == expected_ids
    for col in ("rmse", "mae", "acc", "crps", "empirical_cov_90", "calibration_ratio"):
        assert abl_df[col].map(math.isfinite).all(), f"Non-finite value in {col}"

    md_text = res.ablation_md_path.read_text(encoding="utf-8")
    for eid in sorted(expected_ids):
        assert eid in md_text

    reg_df = pd.read_csv(res.regime_weights_csv_path)
    assert set(reg_df["experiment_id"]) == {"E07", "E08", "E09"}
    w_cols = [f"weight_{e}" for e in SIX_PHYSICS_EXPERTS]
    w_sums = reg_df[w_cols].sum(axis=1).to_numpy()
    np.testing.assert_allclose(w_sums, 1.0, atol=1e-4)

    # Verify optional Observatory ingestion helper (without coupling meta/ to SQLite)
    e09_df = pd.read_parquet(res.e09_predictions_path).head(6)
    obs_store = ObservatoryStore(
        db_path=tmp_path / "obs.db",
        seed_path=DATA_SOURCES_PATH,
        ontology_path=ONTOLOGY_PATH,
    )
    inserted = record_ablation_to_observatory(obs_store, e09_df, model_version="e09_phase5_v1")
    assert inserted == 6
    assert len(obs_store.list_predictions()) == 6

    # Lab verifier banned-dependency check
    lab_script = REPO_ROOT / "scripts" / "verify_phase05_lab.py"
    assert lab_script.is_file()
    banned = re.compile(r"\b(neo4j|pymilvus|milvus|kubernetes)\b", re.IGNORECASE)
    assert not banned.search(lab_script.read_text(encoding="utf-8"))
