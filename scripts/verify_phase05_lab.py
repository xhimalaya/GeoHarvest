#!/usr/bin/env python3
"""Standalone lab workstation verification script for GeoHarvest AI Phase 5.

Loads Phase 4 OOF and blind-test Parquet hindcasts (reusing ``artifacts/phase04_audit`` if
present or generating a fast synthetic hindcast automatically if absent), executes the full
``E01-E09`` ablation suite, prints the complete Markdown benchmark table and the learned
``E08``/``E09`` Leh/Nubra/Zanskar/Changthang seasonal regime-weights table, verifies strict
anti-leakage and spatial-support guards, and writes ``artifacts/phase05_audit/report.json``.
"""

from __future__ import annotations

import argparse
import json
import math
import platform
import sys
import time
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from geoharvest_ai.data import generate_synthetic_ladakh_cube
from geoharvest_ai.evaluation import run_e01_e09_ablation
from geoharvest_ai.hindcast import (
    HindcastRunConfig,
    HindcastSplitConfig,
    run_rolling_hindcast,
)
from geoharvest_ai.knowledge import PhysicalKnowledgeGraph
from geoharvest_ai.meta import (
    SIX_PHYSICS_EXPERTS,
    AdaptiveSplitConformalCalibrator,
    HistoricalFeedbackReplayEngine,
    PhysicsConstrainedDynamicCombiner,
    chronological_oof_split,
)
from geoharvest_ai.ops.telemetry import LabTrace

DEFAULT_PHASE4_OOF = Path("artifacts/phase04_audit/hindcasts_fast/oof_hindcasts.parquet")
DEFAULT_PHASE4_BLIND = Path("artifacts/phase04_audit/hindcasts_fast/blind_test_hindcasts.parquet")


def _ensure_hindcast_parquets(
    oof_path: Path | None,
    blind_path: Path | None,
    out_dir: Path,
) -> tuple[Path, Path]:
    if oof_path is not None and blind_path is not None:
        return oof_path, blind_path
    if DEFAULT_PHASE4_OOF.is_file() and DEFAULT_PHASE4_BLIND.is_file():
        return DEFAULT_PHASE4_OOF, DEFAULT_PHASE4_BLIND

    # Fallback: generate a compact rolling hindcast automatically
    cube_path = out_dir / "ladakh_phase05_fallback.zarr"
    generate_synthetic_ladakh_cube(cube_path, start="2005-01-01", end="2020-12-01", seed=42)
    cfg = HindcastRunConfig(
        target_variables=("snow_cover_anomaly", "lst_anomaly"),
        lead_months=(1,),
        split=HindcastSplitConfig(
            burn_in_end=date(2014, 12, 1),
            oof_start=date(2015, 1, 1),
            oof_end=date(2017, 12, 1),
            blind_start=date(2018, 1, 1),
            blind_end=date(2019, 12, 1),
            refit_stride_months=18,
        ),
        use_causal_discovery=False,
        gnn_epochs=8,
        output_dir=str(out_dir / "hindcasts_fallback"),
    )
    res = run_rolling_hindcast(cube_path, cfg, enable_mlflow=False)
    return res.oof_path, res.blind_test_path


def _print_regime_weights_table(
    regime_df: pd.DataFrame,
    *,
    experiment_id: str,
    target_variable: str,
    lead_months: int,
) -> None:
    sub = regime_df[
        (regime_df["experiment_id"] == experiment_id)
        & (regime_df["target_variable"] == target_variable)
        & (regime_df["lead_months"] == lead_months)
    ]
    if sub.empty:
        return

    print(
        f"\n[Regime Weights — {experiment_id} | target={target_variable} | lead={lead_months}m]"
    )
    header = (
        f"  {'Subregion':<12} {'Season':<7} {'Clim':>6} {'Thermo':>7} "
        f"{'Atmo':>7} {'Sat':>7} {'SEAS5':>7} {'PhysGNN':>8}"
    )
    print(header)
    print("  " + "-" * (len(header) - 2))
    for subregion in ("Leh", "Nubra", "Zanskar", "Changthang"):
        for season in ("DJF", "MAM", "JJA", "SON"):
            match = sub[(sub["subregion"] == subregion) & (sub["season"] == season)]
            if match.empty:
                continue
            r = match.iloc[0]
            print(
                f"  {subregion:<12} {season:<7} "
                f"{float(r['weight_climatology']):>6.3f} "
                f"{float(r['weight_thermodynamic']):>7.3f} "
                f"{float(r['weight_atmospheric']):>7.3f} "
                f"{float(r['weight_satellite']):>7.3f} "
                f"{float(r['weight_dynamical_seas5']):>7.3f} "
                f"{float(r['weight_physics_gnn']):>8.3f}"
            )


def _audit_e09_guards(
    oof_df: pd.DataFrame,
    blind_df: pd.DataFrame,
    kg: PhysicalKnowledgeGraph,
) -> dict[str, Any]:
    """Run spatial-support rejection and future-target anti-leakage audits on E09."""
    target_var = str(blind_df["target_variable"].iloc[0])
    lead_m = int(blind_df["lead_months"].iloc[0])
    oof_s = oof_df[
        (oof_df["target_variable"] == target_var) & (oof_df["lead_months"] == lead_m)
    ].reset_index(drop=True)
    blind_s = blind_df[
        (blind_df["target_variable"] == target_var) & (blind_df["lead_months"] == lead_m)
    ].reset_index(drop=True)

    fit_mask, cal_mask = chronological_oof_split(oof_s, val_fraction=0.25)
    e08 = PhysicsConstrainedDynamicCombiner(SIX_PHYSICS_EXPERTS, seed=42).fit(oof_s.loc[fit_mask])
    cal = AdaptiveSplitConformalCalibrator().fit(
        e08.predict_weights_and_combined(oof_s.loc[cal_mask])
    )
    engine = HistoricalFeedbackReplayEngine(base_combiner=e08, base_calibrator=cal, kg=kg)

    # 1. Spatial support guard rejection test
    spatial_guard_ok = False
    try:
        engine.run_replay(
            blind_s,
            obs_support="point_aws",
            aggregated_to_target=False,
            strict_spatial_support=True,
        )
    except ValueError:
        spatial_guard_ok = True

    # 2. Future target corruption invariance test on mid-blind target timestamp
    unique_targets = sorted(pd.to_datetime(blind_s["target_date"]).unique())
    mid_target = pd.Timestamp(unique_targets[len(unique_targets) // 2])
    blind_mut = blind_s.copy()
    mask_fut = pd.to_datetime(blind_mut["target_date"]) >= mid_target
    blind_mut.loc[mask_fut, "obs_target_anomaly"] = (
        blind_mut.loc[mask_fut, "obs_target_anomaly"] + 500.0
    )

    e09_clean, _ = engine.run_replay(
        blind_s, obs_support="elevation_band", aggregated_to_target=True
    )
    e09_mut, _ = engine.run_replay(
        blind_mut, obs_support="elevation_band", aggregated_to_target=True
    )

    pre_mask = pd.to_datetime(e09_clean["issuance_date"]) < mid_target
    max_diff = float(
        np.max(
            np.abs(
                e09_clean.loc[pre_mask, "combined_pred"].to_numpy()
                - e09_mut.loc[pre_mask, "combined_pred"].to_numpy()
            )
        )
    )
    anti_leakage_ok = max_diff <= 1e-12

    return {
        "spatial_support_guard_rejects_point_aws": spatial_guard_ok,
        "e09_replay_future_mutation_max_abs_diff": max_diff,
        "e09_replay_anti_leakage_passed": anti_leakage_ok,
        "passed": spatial_guard_ok and anti_leakage_ok,
    }


def run_verification(
    *,
    oof_path: Path | None,
    blind_path: Path | None,
    ontology_path: Path,
    out_dir: Path,
) -> int:
    """Execute full Phase 5 E01-E09 ablation and audit verification."""
    t0 = time.perf_counter()
    out_dir.mkdir(parents=True, exist_ok=True)

    resolved_oof, resolved_blind = _ensure_hindcast_parquets(oof_path, blind_path, out_dir)
    oof_df = pd.read_parquet(resolved_oof)
    blind_df = pd.read_parquet(resolved_blind)
    kg = PhysicalKnowledgeGraph.from_yaml(ontology_path)

    reports_dir = out_dir / "reports"
    abl_res = run_e01_e09_ablation(
        oof_df,
        blind_df,
        kg=kg,
        output_dir=reports_dir,
        on_score=LabTrace(out_dir).score,
        obs_support="elevation_band",
        aggregated_to_target=True,
        seed=42,
    )

    ablation_df = pd.read_csv(abl_res.ablation_csv_path)
    regime_df = pd.read_csv(abl_res.regime_weights_csv_path)
    md_table = abl_res.ablation_md_path.read_text(encoding="utf-8")

    guards = _audit_e09_guards(oof_df, blind_df, kg)
    all_nine_present = abl_res.n_experiments == 9
    all_finite = bool(
        ablation_df["rmse"].map(math.isfinite).all()
        and ablation_df["crps"].map(math.isfinite).all()
        and ablation_df["empirical_cov_90"].map(math.isfinite).all()
    )
    overall_passed = all_nine_present and all_finite and bool(guards["passed"])
    elapsed_s = round(time.perf_counter() - t0, 2)

    report: dict[str, Any] = {
        "overall_passed": overall_passed,
        "elapsed_seconds": elapsed_s,
        "environment": {"python_version": platform.python_version()},
        "inputs": {
            "oof_path": str(resolved_oof),
            "blind_path": str(resolved_blind),
            "oof_rows": len(oof_df),
            "blind_rows": len(blind_df),
        },
        "artifacts": {
            "ablation_csv": str(abl_res.ablation_csv_path),
            "ablation_md": str(abl_res.ablation_md_path),
            "regime_weights_csv": str(abl_res.regime_weights_csv_path),
            "e09_predictions": str(abl_res.e09_predictions_path),
            "replay_history": str(abl_res.replay_history_path),
        },
        "guards": guards,
        "ablation_summary": ablation_df.to_dict(orient="records"),
    }

    report_path = out_dir / "report.json"
    report_path.write_text(json.dumps(report, indent=2, default=str) + "\n", encoding="utf-8")

    print("=" * 98)
    print("GeoHarvest AI — Phase 5 Lab Workstation Verification Report (E01-E09 Ablation Suite)")
    print("=" * 98)
    print(
        f"Inputs        : oof={resolved_oof} ({len(oof_df)} rows) | "
        f"blind={resolved_blind} ({len(blind_df)} rows) | elapsed={elapsed_s}s"
    )
    print()
    print(md_table)

    for (tv, lm) in sorted(
        {(str(r["target_variable"]), int(r["lead_months"])) for _, r in ablation_df.iterrows()}
    ):
        _print_regime_weights_table(
            regime_df, experiment_id="E08", target_variable=tv, lead_months=lm
        )
        _print_regime_weights_table(
            regime_df, experiment_id="E09", target_variable=tv, lead_months=lm
        )

    print("\n[Scientific Guardrail & Anti-Leakage Audit]")
    print(
        f"  Spatial Support Gate (point_aws rejected): "
        f"[{'PASS' if guards['spatial_support_guard_rejects_point_aws'] else 'FAIL'}]\n"
        f"  E09 Replay Future-Mutation Invariance    : "
        f"max_abs_diff={guards['e09_replay_future_mutation_max_abs_diff']:.2e} "
        f"[{'PASS' if guards['e09_replay_anti_leakage_passed'] else 'FAIL'}]"
    )
    print("\n" + "=" * 98)
    print(f"OVERALL PHASE 5 VERIFICATION STATUS: {'PASS' if overall_passed else 'FAIL'}")
    print("=" * 98)
    print(f"JSON summary written to: {report_path}")
    return 0 if overall_passed else 1


def main(argv: list[str] | None = None) -> int:
    """Parse CLI arguments and run Phase 5 lab verification."""
    parser = argparse.ArgumentParser(
        description="GeoHarvest AI Phase 5 E01-E09 Ablation & Regime-Weight Diagnostic Harness"
    )
    parser.add_argument("--oof", type=Path, default=None, help="Path to Phase 4 OOF Parquet.")
    parser.add_argument("--blind", type=Path, default=None, help="Path to Phase 4 Blind Parquet.")
    parser.add_argument(
        "--ontology",
        type=Path,
        default=Path("configs/physical_ontology.yaml"),
        help="Path to declarative physical ontology YAML.",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=Path("artifacts/phase05_audit"),
        help="Output directory for report.json and E01-E09 reports (gitignored).",
    )
    args = parser.parse_args(argv)
    return run_verification(
        oof_path=args.oof,
        blind_path=args.blind,
        ontology_path=args.ontology,
        out_dir=args.out_dir,
    )


if __name__ == "__main__":
    sys.exit(main())
