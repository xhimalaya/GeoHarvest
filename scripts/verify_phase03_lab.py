#!/usr/bin/env python3
"""Standalone lab workstation verification script for GeoHarvest AI Phase 3.

Fits all 7 competing scientific and graph experts up to ``2015-12-01``, evaluates 24 months
of out-of-sample forecasts (``2016-01-01`` to ``2017-12-01``) on ``snow_cover_anomaly`` and
``lst_anomaly`` across ``lead_months=1`` and ``lead_months=3``, reports GPU/CUDA readiness,
uncertainty calibration ratios (``RMSE / mean_pred_std``), categorized physics-flag breakdowns,
cloud-occlusion uncertainty inflation, and strict anti-leakage invariance, and writes
``artifacts/phase03_audit/report.json``.
"""

from __future__ import annotations

import argparse
import json
import math
import platform
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import torch
import xarray as xr

from geoharvest_ai.causal import run_regime_causal_discovery
from geoharvest_ai.contracts.schemas import TargetVariable
from geoharvest_ai.data import (
    ANOMALY_VAR_MAP,
    CORE_VARIABLES,
    compute_standardized_anomalies,
    generate_synthetic_ladakh_cube,
    open_cube_zarr_v3,
    write_cube_zarr_v3,
)
from geoharvest_ai.experts import (
    PhysicsConstrainedGraphExpert,
    SatelliteRemoteSensingExpert,
    StaticGNNExpert,
    create_expert,
    select_torch_device,
)
from geoharvest_ai.experts.base import TARGET_TO_PHYSICAL
from geoharvest_ai.knowledge import PhysicalKnowledgeGraph
from geoharvest_ai.ops import ObservatoryStore

ALL_EXPERTS: tuple[str, ...] = (
    "climatology",
    "thermodynamic",
    "atmospheric",
    "satellite",
    "dynamical_seas5",
    "static_gnn",
    "physics_gnn",
)

FLAG_CATEGORIES: tuple[str, ...] = (
    "below_valid_range",
    "above_valid_range",
    "inconsistency",
    "optical_cloud_occluded",
    "source_pre_launch",
    "missing_modality",
    "other",
)


def _detect_gpu_cuda_readiness() -> dict[str, Any]:
    """Compare nvidia-smi GPU detection against PyTorch CUDA readiness."""
    torch_cuda = bool(torch.cuda.is_available())
    torch_device = str(select_torch_device(prefer_gpu=True))
    nvidia_gpus: list[str] = []

    nvidia_smi = shutil.which("nvidia-smi")
    if nvidia_smi is not None:
        try:
            proc = subprocess.run(
                [nvidia_smi, "--query-gpu=name,memory.total", "--format=csv,noheader"],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            if proc.returncode == 0:
                nvidia_gpus = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
        except (OSError, subprocess.SubprocessError):
            nvidia_gpus = []

    warning: str | None = None
    if nvidia_gpus and not torch_cuda:
        warning = (
            f"WARN: NVIDIA GPU detected ({'; '.join(nvidia_gpus)}) but PyTorch "
            f"({torch.__version__}) is CPU-only; install CUDA wheel to enable GPU acceleration"
        )

    return {
        "torch_version": torch.__version__,
        "torch_cuda_available": torch_cuda,
        "selected_torch_device": torch_device,
        "nvidia_smi_gpus": nvidia_gpus,
        "cuda_readiness_warning": warning,
    }


def _classify_flag(flag: str) -> str:
    """Map raw ExpertForecast.physics_flags entry to a canonical diagnostic bucket."""
    if flag.startswith("below_valid_range"):
        return "below_valid_range"
    if flag.startswith("above_valid_range"):
        return "above_valid_range"
    if "inconsisten" in flag.lower():
        return "inconsistency"
    if flag == "optical_cloud_occluded":
        return "optical_cloud_occluded"
    if flag.startswith("source_pre_launch"):
        return "source_pre_launch"
    if flag.startswith("missing_modality"):
        return "missing_modality"
    return "other"


def _evaluate_target_benchmark(
    ds: xr.Dataset,
    *,
    target_var: TargetVariable,
    fit_end_date: str,
    eval_start: str,
    eval_end: str,
    lead_months: int,
    kg: PhysicalKnowledgeGraph,
    causal_artifact: Any,
    data_sources: list[Any],
) -> list[dict[str, Any]]:
    """Fit and evaluate all 7 experts on ``eval_start..eval_end`` for ``lead_months``."""
    phys_var = TARGET_TO_PHYSICAL[target_var]
    anom_ds = compute_standardized_anomalies(
        ds, fit_end_date=fit_end_date, variables=(phys_var,)
    )
    anom_name = ANOMALY_VAR_MAP[phys_var]
    truth_da = anom_ds[anom_name]

    times = pd.DatetimeIndex(ds.coords["time"].values)
    ts_set = set(times)
    eval_target_dates = pd.date_range(start=eval_start, end=eval_end, freq="MS")

    rows: list[dict[str, Any]] = []
    for expert_name in ALL_EXPERTS:
        expert = create_expert(expert_name, seed=42)
        t_fit0 = time.perf_counter()
        expert.fit(
            ds,
            target_var=target_var,
            lead_months=lead_months,
            fit_end_date=fit_end_date,
            causal_artifact=causal_artifact,
            kg=kg,
            data_sources=data_sources,
        )
        fit_time_s = round(time.perf_counter() - t_fit0, 3)

        sq_errs: list[float] = []
        pred_stds: list[float] = []
        flag_breakdown: dict[str, int] = {cat: 0 for cat in FLAG_CATEGORIES}

        for target_ts in eval_target_dates:
            issue_ts = target_ts - pd.DateOffset(months=lead_months)
            if target_ts not in ts_set or issue_ts not in ts_set:
                continue
            fcs = expert.predict(
                ds,
                issuance_date=issue_ts.date(),
                lead_months=lead_months,
                kg=kg,
                data_sources=data_sources,
            )
            for fc in fcs:
                y_true = float(truth_da.sel(time=target_ts, unit_id=fc.unit_id).item())
                if math.isfinite(y_true):
                    sq_errs.append((fc.point_pred - y_true) ** 2)
                pred_stds.append(fc.pred_std)
                for fl in fc.physics_flags:
                    flag_breakdown[_classify_flag(fl)] += 1

        rmse = float(math.sqrt(float(np.mean(sq_errs)))) if sq_errs else float("nan")
        mean_std = float(np.mean(pred_stds)) if pred_stds else float("nan")
        cal_ratio = rmse / mean_std if (math.isfinite(rmse) and mean_std > 1e-8) else float("nan")

        phys_violations = (
            flag_breakdown["below_valid_range"]
            + flag_breakdown["above_valid_range"]
            + flag_breakdown["inconsistency"]
        )
        modality_advisories = (
            flag_breakdown["optical_cloud_occluded"]
            + flag_breakdown["source_pre_launch"]
            + flag_breakdown["missing_modality"]
        )

        device_used = "cpu"
        peak_vram_mb = 0.0
        physics_penalty: float | None = None
        if isinstance(expert, (StaticGNNExpert, PhysicsConstrainedGraphExpert)):
            diag = expert.last_training_diagnostics
            device_used = str(diag.get("device", "cpu"))
            peak_vram_mb = float(diag.get("peak_vram_mb", 0.0))
            if isinstance(expert, PhysicsConstrainedGraphExpert):
                physics_penalty = float(diag.get("final_physics_penalty", 0.0))

        rows.append(
            {
                "expert": expert_name,
                "target_variable": target_var,
                "lead_months": lead_months,
                "device": device_used,
                "fit_time_s": fit_time_s,
                "rmse": round(rmse, 4),
                "mean_pred_std": round(mean_std, 4),
                "calibration_ratio": round(cal_ratio, 4),
                "physics_violations_count": phys_violations,
                "modality_advisories_count": modality_advisories,
                "physics_flags_count": sum(flag_breakdown.values()),
                "flag_breakdown": flag_breakdown,
                "peak_vram_mb": peak_vram_mb,
                "final_physics_penalty": physics_penalty,
                "n_eval_points": len(sq_errs),
            }
        )
    return rows


def _check_cloud_uncertainty_inflation(
    ds: xr.Dataset,
    *,
    fit_end_date: str,
    kg: PhysicalKnowledgeGraph,
    data_sources: list[Any],
) -> dict[str, Any]:
    """Verify SatelliteRemoteSensingExpert inflates pred_std under heavy cloud occlusion."""
    sat = SatelliteRemoteSensingExpert(seed=42)
    sat.fit(
        ds,
        target_var="snow_cover_anomaly",
        lead_months=1,
        fit_end_date=fit_end_date,
        kg=kg,
    )

    issue_date = "2016-01-01"
    times = pd.DatetimeIndex(ds.coords["time"].values)
    t_idx = int(np.where(times == pd.Timestamp(issue_date))[0][0])

    ds_clear = ds.copy(deep=True)
    cf_c = ds_clear["cloud_fraction"].to_numpy().copy()
    ndsi_c = ds_clear["ndsi"].to_numpy().copy()
    sar_c = ds_clear["sar_wet_snow"].to_numpy().copy()
    cf_c[t_idx, :] = 0.10
    ndsi_c[t_idx, :] = 0.45
    sar_c[t_idx, :] = 0.30
    ds_clear["cloud_fraction"] = (("time", "unit_id"), cf_c)
    ds_clear["ndsi"] = (("time", "unit_id"), ndsi_c)
    ds_clear["sar_wet_snow"] = (("time", "unit_id"), sar_c)

    ds_cloudy = ds.copy(deep=True)
    cf_h = ds_cloudy["cloud_fraction"].to_numpy().copy()
    ndsi_h = ds_cloudy["ndsi"].to_numpy().copy()
    sar_h = ds_cloudy["sar_wet_snow"].to_numpy().copy()
    cf_h[t_idx, :] = 0.95
    ndsi_h[t_idx, :] = np.nan
    sar_h[t_idx, :] = 0.30
    ds_cloudy["cloud_fraction"] = (("time", "unit_id"), cf_h)
    ds_cloudy["ndsi"] = (("time", "unit_id"), ndsi_h)
    ds_cloudy["sar_wet_snow"] = (("time", "unit_id"), sar_h)

    clear_fcs = sat.predict(
        ds_clear, issuance_date=issue_date, lead_months=1, kg=kg, data_sources=data_sources
    )
    cloudy_fcs = sat.predict(
        ds_cloudy, issuance_date=issue_date, lead_months=1, kg=kg, data_sources=data_sources
    )

    mean_clear_std = float(np.mean([f.pred_std for f in clear_fcs]))
    mean_cloudy_std = float(np.mean([f.pred_std for f in cloudy_fcs]))
    all_inflated = all(
        cy.pred_std > cl.pred_std for cl, cy in zip(clear_fcs, cloudy_fcs, strict=True)
    )
    optical_dropped = all("optical_ndsi" not in cy.available_modalities for cy in cloudy_fcs)
    sar_retained = all("sar_wet_snow" in cy.available_modalities for cy in cloudy_fcs)
    passed = all_inflated and optical_dropped and sar_retained

    return {
        "mean_clear_pred_std": round(mean_clear_std, 4),
        "mean_cloudy_pred_std": round(mean_cloudy_std, 4),
        "inflation_ratio": round(mean_cloudy_std / max(mean_clear_std, 1e-6), 4),
        "optical_dropped_on_heavy_cloud": optical_dropped,
        "sar_retained_on_heavy_cloud": sar_retained,
        "passed": passed,
    }


def _check_anti_leakage_all_experts(
    ds: xr.Dataset,
    *,
    fit_end_date: str,
    kg: PhysicalKnowledgeGraph,
    causal_artifact: Any,
) -> dict[str, Any]:
    """Corrupt all timestamps > fit_end_date by +500 and verify max diff <= 1e-6 for all 7."""
    ds_mut = ds.copy(deep=True)
    future_mask = pd.DatetimeIndex(ds_mut.coords["time"].values) > pd.Timestamp(fit_end_date)
    for var_name in CORE_VARIABLES:
        arr = ds_mut[var_name].to_numpy().astype(np.float64).copy()
        finite_future = future_mask[:, None] & np.isfinite(arr)
        arr[finite_future] = arr[finite_future] + 500.0
        ds_mut[var_name] = (("time", "unit_id"), arr)

    per_expert_max_diff: dict[str, float] = {}
    for expert_name in ALL_EXPERTS:
        e_clean = create_expert(expert_name, seed=42)
        e_mut = create_expert(expert_name, seed=42)
        e_clean.fit(
            ds,
            target_var="snow_cover_anomaly",
            lead_months=1,
            fit_end_date=fit_end_date,
            causal_artifact=causal_artifact,
            kg=kg,
        )
        e_mut.fit(
            ds_mut,
            target_var="snow_cover_anomaly",
            lead_months=1,
            fit_end_date=fit_end_date,
            causal_artifact=causal_artifact,
            kg=kg,
        )
        fc_clean = e_clean.predict(ds, issuance_date=fit_end_date, lead_months=1, kg=kg)
        fc_mut = e_mut.predict(ds_mut, issuance_date=fit_end_date, lead_months=1, kg=kg)
        diffs = [
            max(abs(a.point_pred - b.point_pred), abs(a.pred_std - b.pred_std))
            for a, b in zip(fc_clean, fc_mut, strict=True)
        ]
        per_expert_max_diff[expert_name] = float(max(diffs)) if diffs else 0.0

    max_abs_diff = max(per_expert_max_diff.values()) if per_expert_max_diff else 0.0
    return {
        "fit_end_date": fit_end_date,
        "max_abs_diff": max_abs_diff,
        "per_expert_max_diff": per_expert_max_diff,
        "passed": max_abs_diff <= 1e-6,
    }


def _print_benchmark_table(title: str, rows: list[dict[str, Any]]) -> None:
    print(f"\n[{title}]")
    header = (
        f"  {'Expert':<17} {'Dev':<5} {'Fit(s)':>7} {'RMSE':>7} "
        f"{'Std':>7} {'CalRat':>7} {'PhysViol':>8} {'ModAdv':>7} {'PhysPen':>8}"
    )
    print(header)
    print("  " + "-" * (len(header) - 2))
    for r in rows:
        pen = (
            f"{r['final_physics_penalty']:.4f}"
            if r["final_physics_penalty"] is not None
            else "-"
        )
        print(
            f"  {r['expert']:<17} {r['device']:<5} {r['fit_time_s']:>7.3f} "
            f"{r['rmse']:>7.4f} {r['mean_pred_std']:>7.4f} "
            f"{r['calibration_ratio']:>7.2f} {r['physics_violations_count']:>8d} "
            f"{r['modality_advisories_count']:>7d} {pen:>8}"
        )


def _print_flag_breakdown_table(title: str, rows: list[dict[str, Any]]) -> None:
    print(f"\n[{title}]")
    header = (
        f"  {'Expert':<17} {'BelowRng':>9} {'AboveRng':>9} {'Inconsist':>10} "
        f"{'CloudOcc':>9} {'PreLnch':>8} {'MissMod':>8}"
    )
    print(header)
    print("  " + "-" * (len(header) - 2))
    for r in rows:
        fb = r["flag_breakdown"]
        print(
            f"  {r['expert']:<17} {fb['below_valid_range']:>9d} "
            f"{fb['above_valid_range']:>9d} {fb['inconsistency']:>10d} "
            f"{fb['optical_cloud_occluded']:>9d} {fb['source_pre_launch']:>8d} "
            f"{fb['missing_modality']:>8d}"
        )


def run_verification(
    cube_path: Path | None,
    ontology_path: Path,
    data_sources_path: Path,
    out_dir: Path,
    fit_end_date: str = "2015-12-01",
    leads: tuple[int, ...] = (1, 3),
) -> int:
    """Execute full Phase 3 multi-lead benchmark, flag breakdown, and anti-leakage verification."""
    t0 = time.perf_counter()
    out_dir.mkdir(parents=True, exist_ok=True)

    gpu_info = _detect_gpu_cuda_readiness()
    kg = PhysicalKnowledgeGraph.from_yaml(ontology_path)
    ops_db = out_dir / "phase03_audit_ops.db"
    if ops_db.exists():
        ops_db.unlink()
    data_sources = ObservatoryStore(
        db_path=ops_db, seed_path=data_sources_path, ontology_path=ontology_path
    ).list_sources()

    if cube_path is None:
        target_cube = out_dir / "ladakh_phase03_audit.zarr"
        ds_gen = generate_synthetic_ladakh_cube(target_cube, start="1981-01-01", end="2025-12-01")
        write_cube_zarr_v3(ds_gen, target_cube, chunks={"time": 120, "unit_id": 4})
        ds = ds_gen.load()
    else:
        ds = open_cube_zarr_v3(cube_path).load()

    causal_artifact = run_regime_causal_discovery(
        ds,
        kg,
        train_end_date=fit_end_date,
        target_vars=("snow_cover_pct", "lst_c"),
        tau_max=3,
        pc_alpha=0.05,
        alpha_level=0.05,
    )

    benchmarks: dict[str, list[dict[str, Any]]] = {}
    all_rows: list[dict[str, Any]] = []
    for lead in leads:
        for target_var in ("snow_cover_anomaly", "lst_anomaly"):
            key = f"{target_var}_lead{lead}"
            rows = _evaluate_target_benchmark(
                ds,
                target_var=target_var,
                fit_end_date=fit_end_date,
                eval_start="2016-01-01",
                eval_end="2017-12-01",
                lead_months=lead,
                kg=kg,
                causal_artifact=causal_artifact,
                data_sources=data_sources,
            )
            benchmarks[key] = rows
            all_rows.extend(rows)

    cloud_check = _check_cloud_uncertainty_inflation(
        ds, fit_end_date=fit_end_date, kg=kg, data_sources=data_sources
    )
    anti_leakage = _check_anti_leakage_all_experts(
        ds, fit_end_date=fit_end_date, kg=kg, causal_artifact=causal_artifact
    )

    all_finite_ok = all(
        math.isfinite(r["rmse"]) and math.isfinite(r["mean_pred_std"]) and r["mean_pred_std"] > 0
        for r in all_rows
    )
    overall_passed = all_finite_ok and bool(cloud_check["passed"]) and bool(anti_leakage["passed"])
    elapsed_s = round(time.perf_counter() - t0, 2)

    report: dict[str, Any] = {
        "overall_passed": overall_passed,
        "elapsed_seconds": elapsed_s,
        "environment": {
            "python_version": platform.python_version(),
            **gpu_info,
        },
        "evaluation_window": {
            "fit_end_date": fit_end_date,
            "eval_start": "2016-01-01",
            "eval_end": "2017-12-01",
            "leads": list(leads),
        },
        "benchmarks": benchmarks,
        "cloud_occlusion_check": cloud_check,
        "anti_leakage_check": anti_leakage,
    }

    report_path = out_dir / "report.json"
    report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    print("=" * 98)
    print("GeoHarvest AI — Phase 3 Lab Workstation Verification Report (7 Experts, Multi-Lead)")
    print("=" * 98)
    gpu_desc = ", ".join(gpu_info["nvidia_smi_gpus"]) if gpu_info["nvidia_smi_gpus"] else "none"
    print(
        f"Environment   : Python {platform.python_version()} | "
        f"PyTorch {gpu_info['torch_version']} | "
        f"cuda={gpu_info['torch_cuda_available']} | nvidia-smi=[{gpu_desc}] | elapsed={elapsed_s}s"
    )
    if gpu_info["cuda_readiness_warning"]:
        print(f"GPU Readiness : {gpu_info['cuda_readiness_warning']}")
    else:
        print(f"GPU Readiness : OK (selected_device={gpu_info['selected_torch_device']})")
    print(
        f"Split         : fit <= {fit_end_date} | OOS eval = 2016-01..2017-12 "
        f"(24 mo, leads={list(leads)}) | CalRat = OOS RMSE / mean_pred_std (ideal ~ 1.00)"
    )

    for lead in leads:
        _print_benchmark_table(
            f"OOS Benchmark: snow_cover_anomaly (lead={lead})",
            benchmarks[f"snow_cover_anomaly_lead{lead}"],
        )
        _print_benchmark_table(
            f"OOS Benchmark: lst_anomaly (lead={lead})",
            benchmarks[f"lst_anomaly_lead{lead}"],
        )

    _print_flag_breakdown_table(
        "Physics Flag Breakdown: snow_cover_anomaly (lead=1)",
        benchmarks["snow_cover_anomaly_lead1"],
    )
    _print_flag_breakdown_table(
        "Physics Flag Breakdown: lst_anomaly (lead=1)",
        benchmarks["lst_anomaly_lead1"],
    )

    print("\n[Scientific Guardrail Checks]")
    print(
        f"  Cloud Occlusion Uncertainty : clear_std={cloud_check['mean_clear_pred_std']:.4f} -> "
        f"cloudy_std={cloud_check['mean_cloudy_pred_std']:.4f} "
        f"(x{cloud_check['inflation_ratio']:.2f}) "
        f"[{'PASS' if cloud_check['passed'] else 'FAIL'}]"
    )
    print(
        f"  Anti-Leakage (All 7 Experts): max_abs_diff={anti_leakage['max_abs_diff']:.2e} "
        f"[{'PASS' if anti_leakage['passed'] else 'FAIL'}]"
    )

    print("\n" + "=" * 98)
    print(f"OVERALL PHASE 3 VERIFICATION STATUS: {'PASS' if overall_passed else 'FAIL'}")
    print("=" * 98)
    print(f"JSON summary written to: {report_path}")
    return 0 if overall_passed else 1


def main(argv: list[str] | None = None) -> int:
    """Parse CLI arguments and run Phase 3 lab verification."""
    parser = argparse.ArgumentParser(
        description="GeoHarvest AI Phase 3 Lab Workstation Diagnostic Harness"
    )
    parser.add_argument(
        "--cube-path",
        type=Path,
        default=None,
        help="Optional existing Zarr v3 cube path (if omitted, generates synthetic Ladakh cube).",
    )
    parser.add_argument(
        "--ontology-path",
        type=Path,
        default=Path("configs/physical_ontology.yaml"),
        help="Path to declarative physical ontology YAML.",
    )
    parser.add_argument(
        "--data-sources-path",
        type=Path,
        default=Path("configs/data_sources.yaml"),
        help="Path to Phase 2.5 Observatory data sources YAML.",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=Path("artifacts/phase03_audit"),
        help="Output directory for report.json (gitignored).",
    )
    parser.add_argument(
        "--fit-end-date",
        type=str,
        default="2015-12-01",
        help="Strict temporal cutoff date for expert fitting (ISO YYYY-MM-DD).",
    )
    args = parser.parse_args(argv)
    return run_verification(
        cube_path=args.cube_path,
        ontology_path=args.ontology_path,
        data_sources_path=args.data_sources_path,
        out_dir=args.out_dir,
        fit_end_date=args.fit_end_date,
    )


if __name__ == "__main__":
    sys.exit(main())
