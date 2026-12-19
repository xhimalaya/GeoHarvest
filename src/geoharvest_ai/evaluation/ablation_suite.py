"""Full E01-E09 ablation benchmark suite, regime-weight audit, and Observatory ingestion helper."""

from __future__ import annotations

import argparse
import math
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from pydantic import BaseModel, ConfigDict

from geoharvest_ai.contracts.schemas import SpatialSupportType
from geoharvest_ai.evaluation.metrics import (
    anomaly_correlation_coeff,
    calibration_ratio,
    empirical_coverage,
    extreme_brier_skill_score,
    gaussian_crps,
    mae,
    rmse,
    skill_score_vs_baseline,
)
from geoharvest_ai.knowledge.ontology import PhysicalKnowledgeGraph
from geoharvest_ai.meta.calibration import (
    Z_90,
    AdaptiveSplitConformalCalibrator,
)
from geoharvest_ai.meta.combiners import (
    EqualWeightCombiner,
    FFORMAContextualCombiner,
    PhysicsConstrainedDynamicCombiner,
    RegularizedStackingCombiner,
    chronological_oof_split,
)
from geoharvest_ai.meta.feedback_replay import HistoricalFeedbackReplayEngine
from geoharvest_ai.meta.schemas import FIVE_PATHWAY_EXPERTS, SIX_PHYSICS_EXPERTS

_DEFAULT_Q10_Z: float = -1.2815515655446004
_DEFAULT_Q90_Z: float = 1.2815515655446004

SINGLE_MODEL_EXPERIMENTS: tuple[tuple[str, str, str], ...] = (
    ("E01", "Random Forest", "rf_baseline"),
    ("E02", "XGBoost", "xgb_baseline"),
    ("E03", "Static GNN", "static_gnn"),
    ("E04", "Physics-Constrained GNN", "physics_gnn"),
)

META_EXPERIMENT_LABELS: dict[str, str] = {
    "E05": "Equal-Weight Ensemble (5 Pathways)",
    "E06": "Regularized Stacking (5 Pathways)",
    "E07": "Context-Aware FFORMA (5 Pathways)",
    "E08": "Physics-Constrained Dynamic Graph Ensemble",
    "E09": "Full Architecture (E08 + Replay + Conformal + Guardrails)",
}


class AblationSuiteResult(BaseModel):
    """Manifest returned by ``run_e01_e09_ablation``."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    ablation_csv_path: Path
    ablation_md_path: Path
    regime_weights_csv_path: Path
    e09_predictions_path: Path
    replay_history_path: Path
    n_experiments: int
    ablation_rows: int
    regime_weight_rows: int


def _score_experiment_row(
    *,
    experiment_id: str,
    model_label: str,
    target_variable: str,
    lead_months: int,
    y_true: np.ndarray,
    y_pred: np.ndarray,
    raw_std: np.ndarray,
    cal_std: np.ndarray,
    lower_80: np.ndarray,
    upper_80: np.ndarray,
    lower_90: np.ndarray,
    upper_90: np.ndarray,
    q10_thr: float | np.ndarray,
    q90_thr: float | np.ndarray,
    clim_rmse: float,
    clim_crps: float,
    seas5_rmse: float,
    seas5_crps: float,
    guardrail_clamps: int,
) -> dict[str, Any]:
    exp_rmse = rmse(y_true, y_pred)
    exp_mae = mae(y_true, y_pred)
    exp_acc = anomaly_correlation_coeff(y_true, y_pred)
    exp_crps = gaussian_crps(y_true, y_pred, cal_std)
    low_bss = extreme_brier_skill_score(
        y_true, y_pred, cal_std, q10_thr, tail="low", base_rate=0.10
    )
    high_bss = extreme_brier_skill_score(
        y_true, y_pred, cal_std, q90_thr, tail="high", base_rate=0.10
    )
    cov_80 = empirical_coverage(y_true, lower_80, upper_80)
    cov_90 = empirical_coverage(y_true, lower_90, upper_90)
    raw_cov_90 = empirical_coverage(y_true, y_pred - Z_90 * raw_std, y_pred + Z_90 * raw_std)
    mean_width_90 = float(np.nanmean(upper_90 - lower_90))
    cal_rat = calibration_ratio(y_true, y_pred, cal_std)
    raw_cal_rat = calibration_ratio(y_true, y_pred, raw_std)

    return {
        "experiment_id": experiment_id,
        "model": model_label,
        "target_variable": target_variable,
        "lead_months": int(lead_months),
        "n_samples": int(np.sum(np.isfinite(y_true) & np.isfinite(y_pred))),
        "rmse": round(exp_rmse, 4),
        "mae": round(exp_mae, 4),
        "acc": round(exp_acc, 4),
        "crps": round(exp_crps, 4),
        "extreme_low10_bss": round(low_bss, 4),
        "extreme_high10_bss": round(high_bss, 4),
        "empirical_cov_80": round(cov_80, 4),
        "empirical_cov_90": round(cov_90, 4),
        "raw_gaussian_cov_90": round(raw_cov_90, 4),
        "mean_width_90": round(mean_width_90, 4),
        "calibration_ratio": round(cal_rat, 4),
        "raw_calibration_ratio": round(raw_cal_rat, 4),
        "skill_vs_clim_pct": round(skill_score_vs_baseline(exp_rmse, clim_rmse) * 100.0, 2),
        "crps_skill_vs_clim_pct": round(skill_score_vs_baseline(exp_crps, clim_crps) * 100.0, 2),
        "skill_vs_seas5_pct": round(skill_score_vs_baseline(exp_rmse, seas5_rmse) * 100.0, 2),
        "crps_skill_vs_seas5_pct": round(skill_score_vs_baseline(exp_crps, seas5_crps) * 100.0, 2),
        "guardrail_clamps": int(guardrail_clamps),
    }


def _summarize_regime_weights(
    df_preds: pd.DataFrame,
    *,
    experiment_id: str,
    target_variable: str,
    lead_months: int,
) -> list[dict[str, Any]]:
    """Aggregate mean learned weights by ``(subregion, season)`` across the 6 canonical experts."""
    rows: list[dict[str, Any]] = []
    if df_preds.empty:
        return rows

    for (subregion, season), grp in df_preds.groupby(["subregion", "season"], sort=True):
        row: dict[str, Any] = {
            "experiment_id": experiment_id,
            "target_variable": target_variable,
            "lead_months": int(lead_months),
            "subregion": str(subregion),
            "season": str(season),
            "n_rows": int(len(grp)),
        }
        w_vals: dict[str, float] = {}
        for exp in SIX_PHYSICS_EXPERTS:
            col = f"weight_{exp}"
            w_vals[exp] = float(grp[col].mean()) if col in grp.columns else 0.0
        total = sum(w_vals.values())
        if total > 1e-12:
            for exp in SIX_PHYSICS_EXPERTS:
                row[f"weight_{exp}"] = round(w_vals[exp] / total, 6)
        else:
            for exp in SIX_PHYSICS_EXPERTS:
                row[f"weight_{exp}"] = 0.0
        rows.append(row)
    return rows


def format_ablation_markdown(ablation_df: pd.DataFrame) -> str:
    """Format the full E01-E09 ablation benchmark DataFrame as clean GitHub-flavored Markdown."""
    if ablation_df.empty:
        return "# GeoHarvest AI — E01-E09 Ablation Benchmark\n\n*(No rows)*\n"

    lines: list[str] = [
        "# GeoHarvest AI — E01–E09 Blind-Test Ablation Benchmark",
        "",
    ]
    for (target_var, lead_m), grp in ablation_df.groupby(
        ["target_variable", "lead_months"], sort=True
    ):
        lines.append(f"## Target: `{target_var}` (Lead = {int(lead_m)} month(s))")
        lines.append("")
        lines.append(
            "| Exp | Model | RMSE | MAE | ACC | CRPS | LowBSS | HiBSS | "
            "Cov80 | Cov90 | Width90 | CalRat | vs Clim | vs SEAS5 | Clamps |"
        )
        lines.append(
            "| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | "
            "---: | ---: | ---: | ---: | ---: | ---: | ---: |"
        )
        for _, r in grp.iterrows():
            lines.append(
                f"| **{r['experiment_id']}** | {r['model']} | "
                f"{float(r['rmse']):.3f} | {float(r['mae']):.3f} | {float(r['acc']):.3f} | "
                f"{float(r['crps']):.3f} | {float(r['extreme_low10_bss']):+.3f} | "
                f"{float(r['extreme_high10_bss']):+.3f} | "
                f"{float(r['empirical_cov_80']) * 100.0:.1f}% | "
                f"{float(r['empirical_cov_90']) * 100.0:.1f}% | "
                f"{float(r['mean_width_90']):.2f} | {float(r['calibration_ratio']):.2f} | "
                f"{float(r['skill_vs_clim_pct']):+.1f}% | "
                f"{float(r['skill_vs_seas5_pct']):+.1f}% | {int(r['guardrail_clamps'])} |"
            )
        lines.append("")
    return "\n".join(lines)


def run_e01_e09_ablation(
    oof_df: pd.DataFrame,
    blind_df: pd.DataFrame,
    *,
    kg: PhysicalKnowledgeGraph,
    output_dir: Path | str = "artifacts/reports",
    obs_support: SpatialSupportType = "elevation_band",
    aggregated_to_target: bool = True,
    seed: int = 42,
    on_score: Callable[[dict[str, Any]], None] | None = None,
) -> AblationSuiteResult:
    """Execute full apples-to-apples E01-E09 ablation on blind test strictly trained on OOF."""
    out_path = Path(output_dir)
    out_path.mkdir(parents=True, exist_ok=True)

    ablation_rows: list[dict[str, Any]] = []

    def record_score(row: dict[str, Any]) -> None:
        ablation_rows.append(row)
        if on_score is not None:
            on_score(row.copy())

    regime_rows: list[dict[str, Any]] = []
    e09_frames: list[pd.DataFrame] = []
    replay_frames: list[pd.DataFrame] = []

    target_leads = sorted(
        {
            (str(tv), int(lm))
            for tv, lm in zip(blind_df["target_variable"], blind_df["lead_months"], strict=True)
        }
    )

    for target_var, lead_m in target_leads:
        oof_slice = oof_df[
            (oof_df["target_variable"] == target_var) & (oof_df["lead_months"] == lead_m)
        ].reset_index(drop=True)
        blind_slice = blind_df[
            (blind_df["target_variable"] == target_var) & (blind_df["lead_months"] == lead_m)
        ].reset_index(drop=True)
        if oof_slice.empty or blind_slice.empty:
            continue

        # Strict chronological split of OOF into fit (75%) and out-of-sample conformal cal (25%)
        first_issue = pd.to_datetime(blind_slice["issuance_date"]).min()
        if (
            pd.to_datetime(oof_slice["issuance_date"]).max() >= first_issue
            or pd.to_datetime(oof_slice["target_date"]).max() > first_issue
        ):
            raise ValueError("Overlapping OOF and blind evaluation windows")
        fit_mask, cal_mask = chronological_oof_split(oof_slice, val_fraction=0.25)
        oof_fit = oof_slice.loc[fit_mask].reset_index(drop=True)
        oof_cal = oof_slice.loc[cal_mask].reset_index(drop=True)

        y_blind = pd.to_numeric(blind_slice["obs_target_anomaly"], errors="coerce").to_numpy(
            dtype=np.float64
        )
        q10_thr: float | np.ndarray = (
            pd.to_numeric(blind_slice["obs_q10_threshold"], errors="coerce").to_numpy(
                dtype=np.float64
            )
            if "obs_q10_threshold" in blind_slice.columns
            else _DEFAULT_Q10_Z
        )
        q90_thr: float | np.ndarray = (
            pd.to_numeric(blind_slice["obs_q90_threshold"], errors="coerce").to_numpy(
                dtype=np.float64
            )
            if "obs_q90_threshold" in blind_slice.columns
            else _DEFAULT_Q90_Z
        )

        # Reference baselines on exact same blind_slice rows
        clim_rmse = rmse(y_blind, blind_slice["pred_climatology"].to_numpy(dtype=np.float64))
        clim_crps = gaussian_crps(
            y_blind,
            blind_slice["pred_climatology"].to_numpy(dtype=np.float64),
            blind_slice["std_climatology"].to_numpy(dtype=np.float64),
        )
        seas5_rmse = rmse(y_blind, blind_slice["pred_dynamical_seas5"].to_numpy(dtype=np.float64))
        seas5_crps = gaussian_crps(
            y_blind,
            blind_slice["pred_dynamical_seas5"].to_numpy(dtype=np.float64),
            blind_slice["std_dynamical_seas5"].to_numpy(dtype=np.float64),
        )

        # ------------------------------------------------------------------
        # E01 - E04: Single-model benchmarks (calibrated on oof_cal for fair intervals)
        # ------------------------------------------------------------------
        for exp_id, label, col_key in SINGLE_MODEL_EXPERIMENTS:
            pred_col = f"pred_{col_key}"
            std_col = f"std_{col_key}"
            if pred_col not in blind_slice.columns or std_col not in blind_slice.columns:
                continue

            cal_single = AdaptiveSplitConformalCalibrator().fit(
                oof_cal, pred_col=pred_col, std_col=std_col
            )
            cal_blind = cal_single.calibrate(blind_slice, pred_col=pred_col, std_col=std_col)

            record_score(
                _score_experiment_row(
                    experiment_id=exp_id,
                    model_label=label,
                    target_variable=target_var,
                    lead_months=lead_m,
                    y_true=y_blind,
                    y_pred=cal_blind[pred_col].to_numpy(dtype=np.float64),
                    raw_std=cal_blind[std_col].to_numpy(dtype=np.float64),
                    cal_std=cal_blind["calibrated_std"].to_numpy(dtype=np.float64),
                    lower_80=cal_blind["lower_80"].to_numpy(dtype=np.float64),
                    upper_80=cal_blind["upper_80"].to_numpy(dtype=np.float64),
                    lower_90=cal_blind["lower_90"].to_numpy(dtype=np.float64),
                    upper_90=cal_blind["upper_90"].to_numpy(dtype=np.float64),
                    q10_thr=q10_thr,
                    q90_thr=q90_thr,
                    clim_rmse=clim_rmse,
                    clim_crps=clim_crps,
                    seas5_rmse=seas5_rmse,
                    seas5_crps=seas5_crps,
                    guardrail_clamps=0,
                )
            )

        # ------------------------------------------------------------------
        # E05 - E08: Meta-combiners trained on oof_fit, conformal-calibrated on oof_cal
        # ------------------------------------------------------------------
        e05 = EqualWeightCombiner(FIVE_PATHWAY_EXPERTS, seed=seed).fit(oof_fit)
        e06 = RegularizedStackingCombiner(FIVE_PATHWAY_EXPERTS, seed=seed).fit(oof_fit)
        e07 = FFORMAContextualCombiner(FIVE_PATHWAY_EXPERTS, seed=seed).fit(oof_fit)
        e08 = PhysicsConstrainedDynamicCombiner(SIX_PHYSICS_EXPERTS, seed=seed).fit(oof_fit)

        e08_calibrator: AdaptiveSplitConformalCalibrator | None = None

        for combiner in (e05, e06, e07, e08):
            cal_preds_oof = combiner.predict_weights_and_combined(oof_cal)
            calibrator = AdaptiveSplitConformalCalibrator().fit(cal_preds_oof)
            if combiner.experiment_id == "E08":
                e08_calibrator = calibrator

            blind_preds_raw = combiner.predict_weights_and_combined(blind_slice)
            blind_preds_cal = calibrator.calibrate(blind_preds_raw)

            record_score(
                _score_experiment_row(
                    experiment_id=combiner.experiment_id,
                    model_label=META_EXPERIMENT_LABELS[combiner.experiment_id],
                    target_variable=target_var,
                    lead_months=lead_m,
                    y_true=y_blind,
                    y_pred=blind_preds_cal["combined_pred"].to_numpy(dtype=np.float64),
                    raw_std=blind_preds_cal["ensemble_std"].to_numpy(dtype=np.float64),
                    cal_std=blind_preds_cal["calibrated_std"].to_numpy(dtype=np.float64),
                    lower_80=blind_preds_cal["lower_80"].to_numpy(dtype=np.float64),
                    upper_80=blind_preds_cal["upper_80"].to_numpy(dtype=np.float64),
                    lower_90=blind_preds_cal["lower_90"].to_numpy(dtype=np.float64),
                    upper_90=blind_preds_cal["upper_90"].to_numpy(dtype=np.float64),
                    q10_thr=q10_thr,
                    q90_thr=q90_thr,
                    clim_rmse=clim_rmse,
                    clim_crps=clim_crps,
                    seas5_rmse=seas5_rmse,
                    seas5_crps=seas5_crps,
                    guardrail_clamps=0,
                )
            )
            if combiner.experiment_id in ("E07", "E08"):
                regime_rows.extend(
                    _summarize_regime_weights(
                        blind_preds_cal,
                        experiment_id=combiner.experiment_id,
                        target_variable=target_var,
                        lead_months=lead_m,
                    )
                )

        # ------------------------------------------------------------------
        # E09: Full Architecture (E08 + Historical Feedback Replay + Conformal + Guardrails)
        # ------------------------------------------------------------------
        assert e08_calibrator is not None
        replay_engine = HistoricalFeedbackReplayEngine(
            base_combiner=e08,
            base_calibrator=e08_calibrator,
            kg=kg,
        )
        e09_blind, replay_hist = replay_engine.run_replay(
            blind_slice,
            obs_support=obs_support,
            aggregated_to_target=aggregated_to_target,
            strict_spatial_support=True,
            clamp_to_valid_range=True,
        )
        e09_frames.append(e09_blind)
        if not replay_hist.empty:
            replay_hist = replay_hist.copy()
            replay_hist["target_variable"] = target_var
            replay_hist["lead_months"] = lead_m
            replay_frames.append(replay_hist)

        record_score(
            _score_experiment_row(
                experiment_id="E09",
                model_label=META_EXPERIMENT_LABELS["E09"],
                target_variable=target_var,
                lead_months=lead_m,
                y_true=y_blind,
                y_pred=e09_blind["combined_pred"].to_numpy(dtype=np.float64),
                raw_std=e09_blind["ensemble_std"].to_numpy(dtype=np.float64),
                cal_std=e09_blind["calibrated_std"].to_numpy(dtype=np.float64),
                lower_80=e09_blind["lower_80"].to_numpy(dtype=np.float64),
                upper_80=e09_blind["upper_80"].to_numpy(dtype=np.float64),
                lower_90=e09_blind["lower_90"].to_numpy(dtype=np.float64),
                upper_90=e09_blind["upper_90"].to_numpy(dtype=np.float64),
                q10_thr=q10_thr,
                q90_thr=q90_thr,
                clim_rmse=clim_rmse,
                clim_crps=clim_crps,
                seas5_rmse=seas5_rmse,
                seas5_crps=seas5_crps,
                guardrail_clamps=int(e09_blind["guardrail_clamped"].sum()),
            )
        )
        regime_rows.extend(
            _summarize_regime_weights(
                e09_blind,
                experiment_id="E09",
                target_variable=target_var,
                lead_months=lead_m,
            )
        )

    ablation_df = pd.DataFrame(ablation_rows)
    regime_df = pd.DataFrame(regime_rows)
    e09_all_df = pd.concat(e09_frames, ignore_index=True) if e09_frames else pd.DataFrame()
    replay_all_df = pd.concat(replay_frames, ignore_index=True) if replay_frames else pd.DataFrame()

    ablation_csv_path = out_path / "ablation_e01_e09.csv"
    ablation_md_path = out_path / "ablation_e01_e09.md"
    regime_weights_csv_path = out_path / "regime_weights_summary.csv"
    e09_predictions_path = out_path / "e09_blind_predictions.parquet"
    replay_history_path = out_path / "e09_replay_history.csv"

    ablation_df.to_csv(ablation_csv_path, index=False)
    ablation_md_path.write_text(format_ablation_markdown(ablation_df), encoding="utf-8")
    regime_df.to_csv(regime_weights_csv_path, index=False)
    e09_all_df.to_parquet(e09_predictions_path, index=False)
    replay_all_df.to_csv(replay_history_path, index=False)

    n_unique_exps = int(ablation_df["experiment_id"].nunique()) if not ablation_df.empty else 0
    return AblationSuiteResult(
        ablation_csv_path=ablation_csv_path,
        ablation_md_path=ablation_md_path,
        regime_weights_csv_path=regime_weights_csv_path,
        e09_predictions_path=e09_predictions_path,
        replay_history_path=replay_history_path,
        n_experiments=n_unique_exps,
        ablation_rows=len(ablation_df),
        regime_weight_rows=len(regime_df),
    )


def record_ablation_to_observatory(
    store: Any,
    blind_e09_df: pd.DataFrame,
    model_version: str,
) -> int:
    """Optionally ingest E09 blind-test predictions into an ``ObservatoryStore`` (lazy import)."""
    from geoharvest_ai.ops.schemas import PredictionCreate

    inserted = 0
    for _, row in blind_e09_df.iterrows():
        weights = {
            exp: float(row[f"weight_{exp}"])
            for exp in SIX_PHYSICS_EXPERTS
            if f"weight_{exp}" in row.index and math.isfinite(float(row[f"weight_{exp}"]))
        }
        expert_preds = {
            exp: float(row[f"pred_{exp}"])
            for exp in SIX_PHYSICS_EXPERTS
            if f"pred_{exp}" in row.index and math.isfinite(float(row[f"pred_{exp}"]))
        }
        payload = PredictionCreate(
            model_version=model_version,
            issuance_date=pd.Timestamp(row["issuance_date"]).date(),
            target_date=pd.Timestamp(row["target_date"]).date(),
            lead_months=int(row["lead_months"]),
            unit_id=str(row["unit_id"]),
            subregion=str(row["subregion"]),
            target_variable=str(row["target_variable"]),
            combined_pred=float(row["combined_pred"]),
            lower_bound=float(row["lower_90"]),
            upper_bound=float(row["upper_90"]),
            expert_weights=weights,
            expert_predictions=expert_preds,
        )
        store.record_prediction(payload)
        inserted += 1
    return inserted


def main(argv: list[str] | None = None) -> int:
    """CLI entry point: ``python -m geoharvest_ai.evaluation.ablation_suite``."""
    parser = argparse.ArgumentParser(
        description="GeoHarvest AI Phase 5 Full E01-E09 Ablation Benchmark Runner"
    )
    parser.add_argument(
        "--oof",
        type=Path,
        default=Path("artifacts/hindcasts/oof_hindcasts.parquet"),
        help="Path to Phase 4 OOF hindcasts Parquet.",
    )
    parser.add_argument(
        "--blind",
        type=Path,
        default=Path("artifacts/hindcasts/blind_test_hindcasts.parquet"),
        help="Path to Phase 4 blind-test hindcasts Parquet.",
    )
    parser.add_argument(
        "--ontology",
        type=Path,
        default=Path("configs/physical_ontology.yaml"),
        help="Path to declarative physical ontology YAML.",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=Path("artifacts/reports"),
        help="Output directory for ablation CSV/MD and regime weights CSV.",
    )
    args = parser.parse_args(argv)

    oof_df = pd.read_parquet(args.oof)
    blind_df = pd.read_parquet(args.blind)
    kg = PhysicalKnowledgeGraph.from_yaml(args.ontology)
    res = run_e01_e09_ablation(oof_df, blind_df, kg=kg, output_dir=args.out)
    print(
        f"E01-E09 Ablation complete: experiments={res.n_experiments} | "
        f"ablation_rows={res.ablation_rows} | regime_rows={res.regime_weight_rows}\n"
        f"  CSV : {res.ablation_csv_path}\n"
        f"  MD  : {res.ablation_md_path}\n"
        f"  Wts : {res.regime_weights_csv_path}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())


__all__ = [
    "AblationSuiteResult",
    "META_EXPERIMENT_LABELS",
    "SINGLE_MODEL_EXPERIMENTS",
    "format_ablation_markdown",
    "record_ablation_to_observatory",
    "run_e01_e09_ablation",
]
