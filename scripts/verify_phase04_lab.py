#!/usr/bin/env python3
"""Standalone lab workstation verification script for GeoHarvest AI Phase 4.

Runs an expanding-window rolling-origin hindcast across E01-E04 baselines and the 5 competing
scientific pathways (9 experts total), prints the climate-grade benchmark table (RMSE, ACC,
CRPS, Extreme Low/High-10% BSS, CalRat, Skill vs. Clim, Skill vs. SEAS5), verifies strict
anti-leakage future-mutation invariance, and writes ``artifacts/phase04_audit/report.json``.

Modes:
  - Default (``--fast``): compact 6-year multi-fold rolling benchmark (~25-35s on CPU)
  - ``--full``: full canonical 1981-2000 burn-in / 2001-2020 OOF / 2021-2025 blind test
"""

from __future__ import annotations

import argparse
import json
import math
import platform
import sys
import tempfile
import time
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from geoharvest_ai.data import (
    CORE_VARIABLES,
    generate_synthetic_ladakh_cube,
    open_cube_zarr_v3,
    write_cube_zarr_v3,
)
from geoharvest_ai.evaluation import compute_stratified_metrics
from geoharvest_ai.hindcast import (
    HindcastRunConfig,
    HindcastSplitConfig,
    run_rolling_hindcast,
)
from geoharvest_ai.ops.telemetry import LabTrace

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

EXPERIMENT_TAGS: dict[str, str] = {
    "rf_baseline": "E01",
    "xgb_baseline": "E02",
    "static_gnn": "E03",
    "physics_gnn": "E04",
    "climatology": "P1",
    "thermodynamic": "P2",
    "atmospheric": "P3",
    "satellite": "P4",
    "dynamical_seas5": "P5",
}


def _print_metrics_table(title: str, df: pd.DataFrame) -> None:
    print(f"\n[{title}]")
    header = (
        f"  {'Tag':<4} {'Expert':<16} {'RMSE':>6} {'ACC':>6} {'CRPS':>6} "
        f"{'LowBSS':>7} {'HiBSS':>7} {'CalRat':>7} {'vsClim':>7} {'vsS5':>7}"
    )
    print(header)
    print("  " + "-" * (len(header) - 2))
    for _, row in df.iterrows():
        exp = str(row["expert"])
        tag = EXPERIMENT_TAGS.get(exp, "-")
        print(
            f"  {tag:<4} {exp:<16} {float(row['rmse']):>6.3f} {float(row['acc']):>6.3f} "
            f"{float(row['crps']):>6.3f} {float(row['extreme_low10_bss']):>+7.3f} "
            f"{float(row['extreme_high10_bss']):>+7.3f} "
            f"{float(row['calibration_ratio']):>7.2f} "
            f"{float(row['rmse_skill_vs_clim']) * 100.0:>+6.1f}% "
            f"{float(row['rmse_skill_vs_seas5']) * 100.0:>+6.1f}%"
        )


def _verify_future_mutation_invariance(
    cube_path: Path,
    cfg: HindcastRunConfig,
    oof_clean: pd.DataFrame,
) -> tuple[bool, float]:
    """Mutate all cube timestamps > oof_end by +500.0 and assert OOF invariance."""
    ds = open_cube_zarr_v3(cube_path).load()
    cutoff = pd.Timestamp(cfg.split.oof_end)
    future_mask = pd.DatetimeIndex(ds.coords["time"].values) > cutoff
    for var_name in CORE_VARIABLES:
        arr = ds[var_name].to_numpy().astype(np.float64).copy()
        fin_fut = future_mask[:, None] & np.isfinite(arr)
        arr[fin_fut] = arr[fin_fut] + 500.0
        ds[var_name] = (("time", "unit_id"), arr)

    with tempfile.TemporaryDirectory() as tmp_dir:
        tmp_path = Path(tmp_dir)
        mut_cube = tmp_path / "mutated.zarr"
        write_cube_zarr_v3(ds, mut_cube, chunks={"time": 120, "unit_id": 4})
        mut_cfg = cfg.model_copy(
            update={
                "output_dir": str(tmp_path / "mut_out"),
                "target_variables": (cfg.target_variables[0],),
                "lead_months": (cfg.lead_months[0],),
            }
        )
        res_mut = run_rolling_hindcast(
            mut_cube, mut_cfg, enable_mlflow=False, splits_to_run=("oof",)
        )
        oof_mut = pd.read_parquet(res_mut.oof_path)

    sub_clean = oof_clean[
        (oof_clean["target_variable"] == cfg.target_variables[0])
        & (oof_clean["lead_months"] == cfg.lead_months[0])
    ].reset_index(drop=True)

    max_diff = 0.0
    for exp in cfg.experts:
        p_diff = float(
            np.max(np.abs(sub_clean[f"pred_{exp}"].to_numpy() - oof_mut[f"pred_{exp}"].to_numpy()))
        )
        s_diff = float(
            np.max(np.abs(sub_clean[f"std_{exp}"].to_numpy() - oof_mut[f"std_{exp}"].to_numpy()))
        )
        max_diff = max(max_diff, p_diff, s_diff)
    obs_diff = float(
        np.max(
            np.abs(
                sub_clean["obs_target_anomaly"].to_numpy()
                - oof_mut["obs_target_anomaly"].to_numpy()
            )
        )
    )
    max_diff = max(max_diff, obs_diff)
    return max_diff <= 1e-6, max_diff


def run_verification(
    *,
    cube_path: Path | None,
    out_dir: Path,
    full_mode: bool = False,
    enable_mlflow: bool = False,
) -> int:
    """Run Phase 4 rolling-origin hindcast audit and write JSON summary."""
    t0 = time.perf_counter()
    out_dir.mkdir(parents=True, exist_ok=True)

    if cube_path is None:
        target_cube = out_dir / "ladakh_phase04_audit.zarr"
        ds_gen = generate_synthetic_ladakh_cube(target_cube, start="1981-01-01", end="2025-12-01")
        write_cube_zarr_v3(ds_gen, target_cube, chunks={"time": 120, "unit_id": 4})
    else:
        target_cube = cube_path

    if full_mode:
        base_cfg = HindcastRunConfig.from_yaml("configs/hindcast_default.yaml")
        cfg = base_cfg.model_copy(update={"output_dir": str(out_dir / "hindcasts_full")})
    else:
        cfg = HindcastRunConfig(
            target_variables=("snow_cover_anomaly", "lst_anomaly"),
            lead_months=(1,),
            experts=ALL_NINE_EXPERTS,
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
            sensor_qc_mode="per_fold",
            output_dir=str(out_dir / "hindcasts_fast"),
        )

    result = run_rolling_hindcast(
        target_cube, cfg, enable_mlflow=enable_mlflow, on_fold=LabTrace(out_dir).fold
    )
    oof_df = pd.read_parquet(result.oof_path)
    blind_df = pd.read_parquet(result.blind_test_path)
    combined_df = pd.concat([oof_df, blind_df], ignore_index=True)

    metrics_df = compute_stratified_metrics(
        combined_df,
        cfg.experts,
        group_by=("split", "target_variable", "lead_months"),
    )
    subregion_df = compute_stratified_metrics(
        oof_df,
        cfg.experts,
        group_by=("target_variable", "lead_months", "subregion"),
    )

    # Anti-leakage checks
    split_isolated = (
        pd.to_datetime(oof_df["target_date"]).max() <= pd.Timestamp(cfg.split.oof_end)
        and pd.to_datetime(blind_df["issuance_date"]).min() >= pd.Timestamp(cfg.split.blind_start)
    )
    mutation_ok, max_abs_diff = _verify_future_mutation_invariance(target_cube, cfg, oof_df)
    all_finite_ok = bool(
        metrics_df["rmse"].map(math.isfinite).all()
        and metrics_df["crps"].map(math.isfinite).all()
    )

    overall_passed = split_isolated and mutation_ok and all_finite_ok
    elapsed_s = round(time.perf_counter() - t0, 2)

    report: dict[str, Any] = {
        "overall_passed": overall_passed,
        "mode": "full" if full_mode else "fast",
        "elapsed_seconds": elapsed_s,
        "environment": {
            "python_version": platform.python_version(),
        },
        "hindcast_summary": {
            "oof_rows": result.oof_rows,
            "blind_rows": result.blind_rows,
            "n_folds": result.n_folds,
            "experts": list(result.experts),
            "oof_path": str(result.oof_path),
            "blind_test_path": str(result.blind_test_path),
            "metrics_path": str(result.metrics_path),
            "mlflow_run_id": result.mlflow_run_id,
        },
        "anti_leakage": {
            "oof_blind_split_isolated": split_isolated,
            "future_mutation_invariance": mutation_ok,
            "max_abs_diff": max_abs_diff,
            "passed": split_isolated and mutation_ok,
        },
        "metrics": metrics_df.to_dict(orient="records"),
        "subregion_oof_sample_count": len(subregion_df),
    }

    report_path = out_dir / "report.json"
    report_path.write_text(json.dumps(report, indent=2, default=str) + "\n", encoding="utf-8")

    print("=" * 98)
    print(
        f"GeoHarvest AI — Phase 4 Rolling-Origin Hindcast Verification "
        f"({'FULL 1981-2025' if full_mode else 'FAST 6-YEAR PRESET'})"
    )
    print("=" * 98)
    print(
        f"Split         : burn_in <= {cfg.split.burn_in_end} | "
        f"OOF = {cfg.split.oof_start}..{cfg.split.oof_end} ({result.oof_rows} rows) | "
        f"Blind = {cfg.split.blind_start}..{cfg.split.blind_end} ({result.blind_rows} rows)"
    )
    print(
        f"Execution     : folds={result.n_folds} | experts={len(cfg.experts)} | "
        f"elapsed={elapsed_s}s | mlflow_run={result.mlflow_run_id or 'disabled'}"
    )

    for split_name in ("oof", "blind_test"):
        for target_var in cfg.target_variables:
            for lead in cfg.lead_months:
                sub = metrics_df[
                    (metrics_df["split"] == split_name)
                    & (metrics_df["target_variable"] == target_var)
                    & (metrics_df["lead_months"] == lead)
                ]
                if not sub.empty:
                    _print_metrics_table(
                        f"{split_name.upper()} Benchmark: {target_var} (lead={lead})", sub
                    )

    print("\n[Anti-Leakage Audit]")
    print(
        f"  OOF vs Blind Split Isolation : [{'PASS' if split_isolated else 'FAIL'}]\n"
        f"  Future Mutation Invariance   : max_abs_diff={max_abs_diff:.2e} "
        f"[{'PASS' if mutation_ok else 'FAIL'}]"
    )
    print("\n" + "=" * 98)
    print(f"OVERALL PHASE 4 VERIFICATION STATUS: {'PASS' if overall_passed else 'FAIL'}")
    print("=" * 98)
    print(f"JSON summary written to: {report_path}")
    return 0 if overall_passed else 1


def main(argv: list[str] | None = None) -> int:
    """Parse CLI arguments and run Phase 4 lab verification."""
    parser = argparse.ArgumentParser(
        description="GeoHarvest AI Phase 4 Rolling-Origin Hindcast Diagnostic Harness"
    )
    parser.add_argument(
        "--cube-path",
        type=Path,
        default=None,
        help="Optional existing Zarr v3 cube path (generates synthetic Ladakh cube if omitted).",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=Path("artifacts/phase04_audit"),
        help="Output directory for Parquet/CSV/report.json (gitignored).",
    )
    mode_group = parser.add_mutually_exclusive_group()
    mode_group.add_argument(
        "--fast",
        action="store_true",
        default=True,
        help="Run fast 6-year rolling preset (default, ~30s on CPU).",
    )
    mode_group.add_argument(
        "--full",
        action="store_true",
        help="Run full canonical 1981-2025 rolling hindcast from configs/hindcast_default.yaml.",
    )
    parser.add_argument(
        "--mlflow",
        action="store_true",
        help="Log run parameters, metrics, and artifacts to local SQLite MLflow in mlruns/.",
    )
    args = parser.parse_args(argv)
    return run_verification(
        cube_path=args.cube_path,
        out_dir=args.out_dir,
        full_mode=bool(args.full),
        enable_mlflow=bool(args.mlflow),
    )


if __name__ == "__main__":
    sys.exit(main())
