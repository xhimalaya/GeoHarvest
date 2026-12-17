#!/usr/bin/env python3
"""Standalone lab workstation verification script for GeoHarvest AI Phase 0 + Phase 1.

Runs CPU-only diagnostics on the target workstation (Dell Precision 3680 — 64 GB RAM,
NVIDIA RTX A1000 8 GB VRAM) without requiring PyTorch or large external downloads.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import tracemalloc
from datetime import date
from pathlib import Path
from typing import Any

import dask
import dask.array as da
import numpy as np
import pandas as pd
import sklearn
import xarray as xr
import zarr
from zarr.core.metadata import ArrayV3Metadata

from geoharvest_ai.contracts import NeuronInput
from geoharvest_ai.data import (
    CORE_VARIABLES,
    LADAKH_SUBREGIONS,
    build_default_ladakh_spatial_units,
    compute_standardized_anomalies,
    generate_synthetic_ladakh_cube,
    open_cube_zarr_v3,
    write_cube_zarr_v3,
)
from geoharvest_ai.neurons import SensorQCNeuron


def _get_system_ram_gb() -> tuple[float | None, float | None]:
    """Return (total_ram_gb, available_ram_gb) using /proc/meminfo without extra deps."""
    meminfo = Path("/proc/meminfo")
    if not meminfo.is_file():
        return None, None
    values_kb: dict[str, int] = {}
    for line in meminfo.read_text(encoding="utf-8").splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[0].endswith(":"):
            try:
                values_kb[parts[0][:-1]] = int(parts[1])
            except ValueError:
                continue
    total_kb = values_kb.get("MemTotal")
    avail_kb = values_kb.get("MemAvailable")
    total_gb = round(total_kb / (1024 * 1024), 2) if total_kb is not None else None
    avail_gb = round(avail_kb / (1024 * 1024), 2) if avail_kb is not None else None
    return total_gb, avail_gb


def _probe_gpu_without_torch() -> list[dict[str, str]]:
    """Query GPU name and VRAM via nvidia-smi if available, without importing PyTorch."""
    smi = shutil.which("nvidia-smi")
    if smi is None:
        return []
    try:
        proc = subprocess.run(
            [smi, "--query-gpu=name,memory.total,memory.free", "--format=csv,noheader"],
            check=False,
            capture_output=True,
            text=True,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    if proc.returncode != 0 or not proc.stdout.strip():
        return []
    gpus: list[dict[str, str]] = []
    for line in proc.stdout.strip().splitlines():
        fields = [part.strip() for part in line.split(",")]
        if len(fields) >= 3:
            gpus.append(
                {
                    "name": fields[0],
                    "memory_total": fields[1],
                    "memory_free": fields[2],
                }
            )
    return gpus


def _directory_size_bytes(path: Path) -> int:
    """Recursively compute total byte size of a directory on disk."""
    return sum(p.stat().st_size for p in path.rglob("*") if p.is_file())


def _collect_environment_info() -> dict[str, Any]:
    """Gather Python, scientific library, CPU, RAM, and optional nvidia-smi GPU details."""
    total_ram_gb, avail_ram_gb = _get_system_ram_gb()
    return {
        "python_version": platform.python_version(),
        "platform": platform.platform(),
        "cpu_cores": os.cpu_count(),
        "ram_total_gb": total_ram_gb,
        "ram_available_gb": avail_ram_gb,
        "gpus": _probe_gpu_without_torch(),
        "packages": {
            "xarray": xr.__version__,
            "zarr": zarr.__version__,
            "dask": dask.__version__,
            "numpy": np.__version__,
            "pandas": pd.__version__,
            "scikit_learn": sklearn.__version__,
        },
    }


def _audit_zarr_and_dask(cube_path: Path) -> tuple[dict[str, Any], bool]:
    """Inspect Zarr v3 metadata, lazy Dask chunking, on-disk size, and open-time memory."""
    tracemalloc.start()
    try:
        ds = open_cube_zarr_v3(cube_path)
        try:
            _, peak_bytes = tracemalloc.get_traced_memory()
            all_lazy_dask = all(isinstance(ds[v].data, da.Array) for v in CORE_VARIABLES)
            snow_chunks = tuple(int(c[0]) for c in ds["snow_cover_pct"].chunks or ())
            shape = (int(ds.sizes["time"]), int(ds.sizes["unit_id"]))
            time_dtype = str(ds.coords["time"].dtype)
        finally:
            ds.close()
    finally:
        tracemalloc.stop()

    zarr_group = zarr.open(cube_path, mode="r")
    zarr_format: int | None = None
    dim_names: tuple[str, ...] | None = None
    if isinstance(zarr_group, zarr.Group):
        snow_arr = zarr_group["snow_cover_pct"]
        if isinstance(snow_arr, zarr.Array) and isinstance(snow_arr.metadata, ArrayV3Metadata):
            zarr_format = int(snow_arr.metadata.zarr_format)
            dim_names = (
                tuple(str(d) for d in snow_arr.metadata.dimension_names)
                if snow_arr.metadata.dimension_names is not None
                else None
            )

    disk_bytes = _directory_size_bytes(cube_path)
    passed = (
        zarr_format == 3
        and dim_names == ("time", "unit_id")
        and all_lazy_dask
        and time_dtype == "datetime64[ns]"
    )
    info = {
        "cube_path": str(cube_path),
        "zarr_format": zarr_format,
        "dimension_names": list(dim_names) if dim_names is not None else None,
        "shape": list(shape),
        "time_dtype": time_dtype,
        "first_chunk_shape": list(snow_chunks),
        "all_variables_lazy_dask": all_lazy_dask,
        "on_disk_kb": round(disk_bytes / 1024.0, 2),
        "open_peak_traced_kb": round(peak_bytes / 1024.0, 2),
        "passed": passed,
    }
    return info, passed


def _audit_physical_regimes(cube_path: Path) -> tuple[list[dict[str, Any]], bool]:
    """Compute elevation lapse rates and regional lagged-driver correlations."""
    ds = open_cube_zarr_v3(cube_path).load()
    months = pd.DatetimeIndex(ds.coords["time"].values).month
    djf = np.isin(months, [12, 1, 2])
    mam_jja = np.isin(months, [3, 4, 5, 6, 7, 8])

    rows: list[dict[str, Any]] = []
    all_ok = True

    for subregion in LADAKH_SUBREGIONS:
        t_low = float(ds["air_temp_c"].sel(unit_id=f"{subregion}_3000_4000").mean().item())
        t_mid = float(ds["air_temp_c"].sel(unit_id=f"{subregion}_4000_5000").mean().item())
        t_high = float(ds["air_temp_c"].sel(unit_id=f"{subregion}_5000_6500").mean().item())
        # Elevation midpoints: 3.5 km -> 5.75 km (delta = 2.25 km)
        lapse_c_per_km = (t_high - t_low) / 2.25
        monotonic = t_low > t_mid > t_high

        uid = f"{subregion}_4000_5000"
        snow = ds["snow_cover_pct"].sel(unit_id=uid).to_numpy()
        wd = ds["wd_index"].sel(unit_id=uid).to_numpy()
        precip = ds["precip_mm"].sel(unit_id=uid).to_numpy()
        temp = ds["air_temp_c"].sel(unit_id=uid).to_numpy()
        rad = ds["solar_rad_wm2"].sel(unit_id=uid).to_numpy()
        lst = ds["lst_c"].sel(unit_id=uid).to_numpy()

        r_djf_wd = float(np.corrcoef(wd[:-1][djf[1:]], snow[1:][djf[1:]])[0, 1])
        r_djf_precip = float(np.corrcoef(precip[:-1][djf[1:]], snow[1:][djf[1:]])[0, 1])
        r_warm_temp_lst = float(np.corrcoef(temp[mam_jja], lst[mam_jja])[0, 1])
        r_warm_rad_snow = float(np.corrcoef(rad[mam_jja], snow[mam_jja])[0, 1])

        lapse_ok = monotonic and (-8.5 <= lapse_c_per_km <= -4.5)
        regime_ok = True
        if subregion == "Zanskar":
            regime_ok = r_djf_wd > 0.20 and r_djf_precip > 0.20
        elif subregion == "Changthang":
            regime_ok = r_warm_temp_lst > 0.70 and r_warm_rad_snow < -0.50

        sub_passed = lapse_ok and regime_ok
        all_ok = all_ok and sub_passed
        rows.append(
            {
                "subregion": subregion,
                "mean_temp_3000_4000_c": round(t_low, 2),
                "mean_temp_4000_5000_c": round(t_mid, 2),
                "mean_temp_5000_6500_c": round(t_high, 2),
                "lapse_rate_c_per_km": round(lapse_c_per_km, 2),
                "djf_lag1_r_wd_snow": round(r_djf_wd, 3),
                "djf_lag1_r_precip_snow": round(r_djf_precip, 3),
                "mam_jja_r_temp_lst": round(r_warm_temp_lst, 3),
                "mam_jja_r_rad_snow": round(r_warm_rad_snow, 3),
                "passed": sub_passed,
            }
        )

    return rows, all_ok


def _audit_sensor_qc(cube_path: Path) -> tuple[list[dict[str, Any]], bool]:
    """Run SensorQCNeuron across injected fault dates, extreme snowfall, and cold-start."""
    units = build_default_ladakh_spatial_units()
    neuron = SensorQCNeuron()

    cases = [
        ("cold_start_1981_01", date(1981, 1, 1), set(), set()),
        (
            "hard_bounds_2017_03",
            date(2017, 3, 1),
            {"Nubra_3000_4000", "Changthang_4000_5000"},
            set(),
        ),
        (
            "incoherent_spike_2018_07",
            date(2018, 7, 1),
            {"Leh_3000_4000"},
            {"Leh_4000_5000", "Leh_5000_6500"},
        ),
        (
            "extreme_snowfall_2019_02",
            date(2019, 2, 1),
            set(),
            {"Zanskar_3000_4000", "Zanskar_4000_5000", "Zanskar_5000_6500"},
        ),
    ]

    results: list[dict[str, Any]] = []
    all_ok = True

    for label, issue_dt, must_flag, must_preserve in cases:
        out = neuron.run(
            NeuronInput(
                request_id=f"lab-{label}",
                spatial_units=units,
                issuance_date=issue_dt,
                target_date=issue_dt,
                lead_months=0,
                cube_path=str(cube_path),
            )
        )
        flagged_set = set(out.flagged_units)
        flags_ok = must_flag.issubset(flagged_set) and flagged_set.isdisjoint(must_preserve)
        quality_ok = all(out.quality_score_by_unit[u] >= 0.8 for u in must_preserve)
        passed = flags_ok and quality_ok
        all_ok = all_ok and passed

        results.append(
            {
                "case": label,
                "issuance_date": issue_dt.isoformat(),
                "resolved_cube_date": out.metadata.get("resolved_cube_date"),
                "flagged_units": out.flagged_units,
                "expected_flagged": sorted(must_flag),
                "min_preserved_quality": (
                    round(min(out.quality_score_by_unit[u] for u in must_preserve), 4)
                    if must_preserve
                    else None
                ),
                "passed": passed,
            }
        )

    return results, all_ok


def _audit_anti_leakage(cube_path: Path) -> tuple[dict[str, Any], bool]:
    """Run future-mutation invariance tests for climatology anomalies and SensorQCNeuron."""
    fit_end = "2015-12-01"
    ds = open_cube_zarr_v3(cube_path).load()

    # 1. Climatology anomaly mutation check
    base_anom = compute_standardized_anomalies(
        ds, fit_end_date=fit_end, variables=("snow_cover_pct", "lst_c")
    )
    ds_mut = ds.copy(deep=True)
    future_mask = pd.DatetimeIndex(ds_mut["time"].values) > pd.Timestamp(fit_end)
    for var_name in ("snow_cover_pct", "lst_c"):
        arr = ds_mut[var_name].to_numpy().copy()
        arr[future_mask, :] = arr[future_mask, :] + 500.0
        ds_mut[var_name] = (("time", "unit_id"), arr)
    mut_anom = compute_standardized_anomalies(
        ds_mut, fit_end_date=fit_end, variables=("snow_cover_pct", "lst_c")
    )

    past_slice = slice(None, pd.Timestamp(fit_end))
    clim_max_diff = max(
        float(
            np.max(
                np.abs(
                    base_anom[v].sel(time=past_slice).to_numpy()
                    - mut_anom[v].sel(time=past_slice).to_numpy()
                )
            )
        )
        for v in ("snow_cover_anomaly", "lst_anomaly")
    )

    # 2. Sensor QC future-mutation check
    issue_dt = date(2018, 7, 1)
    units = build_default_ladakh_spatial_units()
    neuron = SensorQCNeuron()
    base_qc = neuron.run(
        NeuronInput(
            request_id="lab-leakage-base",
            spatial_units=units,
            issuance_date=issue_dt,
            target_date=issue_dt,
            lead_months=0,
            cube_path=str(cube_path),
        )
    )

    ds_qc_mut = ds.copy(deep=True)
    qc_future = pd.DatetimeIndex(ds_qc_mut["time"].values) > pd.Timestamp(issue_dt)
    for var_name in CORE_VARIABLES:
        arr = ds_qc_mut[var_name].to_numpy().copy()
        arr[qc_future, :] = arr[qc_future, :] + 999.0
        ds_qc_mut[var_name] = (("time", "unit_id"), arr)

    with tempfile.TemporaryDirectory() as tmp_dir:
        mut_path = Path(tmp_dir) / "mutated.zarr"
        write_cube_zarr_v3(ds_qc_mut, mut_path, chunks={"time": 120, "unit_id": 4})
        mut_qc = neuron.run(
            NeuronInput(
                request_id="lab-leakage-mut",
                spatial_units=units,
                issuance_date=issue_dt,
                target_date=issue_dt,
                lead_months=0,
                cube_path=str(mut_path),
            )
        )

    qc_max_diff = max(
        abs(base_qc.quality_score_by_unit[u.unit_id] - mut_qc.quality_score_by_unit[u.unit_id])
        for u in units
    )
    qc_flags_match = base_qc.flagged_units == mut_qc.flagged_units

    passed = clim_max_diff == 0.0 and qc_max_diff == 0.0 and qc_flags_match
    info = {
        "climatology_fit_end_date": fit_end,
        "climatology_max_abs_diff": clim_max_diff,
        "sensor_qc_issuance_date": issue_dt.isoformat(),
        "sensor_qc_max_score_diff": qc_max_diff,
        "sensor_qc_flags_identical": qc_flags_match,
        "passed": passed,
    }
    return info, passed


def _print_report(report: dict[str, Any]) -> None:
    """Print a clean, readable terminal diagnostic summary."""
    env = report["environment"]
    zinfo = report["zarr_v3"]
    regimes = report["physical_regimes"]
    qc_rows = report["sensor_qc"]
    leak = report["anti_leakage"]

    print("=" * 84)
    print("GeoHarvest AI — Phase 0 + Phase 1 Lab Workstation Verification Report")
    print("=" * 84)

    print("\n[1] Environment & Hardware")
    print(f"  Python         : {env['python_version']} ({env['platform']})")
    pkgs = env["packages"]
    print(
        f"  Packages       : xarray={pkgs['xarray']} | zarr={pkgs['zarr']} | "
        f"dask={pkgs['dask']} | numpy={pkgs['numpy']} | pandas={pkgs['pandas']} | "
        f"sklearn={pkgs['scikit_learn']}"
    )
    print(
        f"  CPU / RAM      : {env['cpu_cores']} cores | "
        f"Total={env['ram_total_gb']} GB | Available={env['ram_available_gb']} GB"
    )
    if env["gpus"]:
        for idx, gpu in enumerate(env["gpus"]):
            print(
                f"  GPU [{idx}]        : {gpu['name']} "
                f"(Total: {gpu['memory_total']}, Free: {gpu['memory_free']})"
            )
    else:
        print("  GPU            : Not detected via nvidia-smi (CPU-only mode active)")

    print("\n[2] Zarr v3 & Lazy Dask Integrity")
    print(
        f"  Store          : {zinfo['cube_path']} ({zinfo['on_disk_kb']} KB on disk, "
        f"open peak traced={zinfo['open_peak_traced_kb']} KB)"
    )
    print(
        f"  Format / Dims  : zarr_format={zinfo['zarr_format']} | "
        f"dimension_names={zinfo['dimension_names']} | shape={zinfo['shape']}"
    )
    print(
        f"  Chunks / Dask  : chunk={zinfo['first_chunk_shape']} | "
        f"all_lazy_dask={zinfo['all_variables_lazy_dask']} | "
        f"status={'PASS' if zinfo['passed'] else 'FAIL'}"
    )

    print("\n[3] Physical Lapse-Rate & Regional Lagged-Driver Regimes (Pre-Phase 2 Gate)")
    header = (
        f"  {'Subregion':<11} {'T_low':>6} {'T_mid':>6} {'T_hi':>6} {'Lapse':>7} "
        f"{'DJF r(WD)':>10} {'DJF r(Pr)':>10} {'Warm r(T,L)':>12} {'Warm r(R,S)':>12} {'Status':>6}"
    )
    print(header)
    print("  " + "-" * (len(header) - 2))
    for row in regimes:
        status = "PASS" if row["passed"] else "FAIL"
        print(
            f"  {row['subregion']:<11} {row['mean_temp_3000_4000_c']:>6.2f} "
            f"{row['mean_temp_4000_5000_c']:>6.2f} {row['mean_temp_5000_6500_c']:>6.2f} "
            f"{row['lapse_rate_c_per_km']:>7.2f} {row['djf_lag1_r_wd_snow']:>+10.3f} "
            f"{row['djf_lag1_r_precip_snow']:>+10.3f} {row['mam_jja_r_temp_lst']:>+12.3f} "
            f"{row['mam_jja_r_rad_snow']:>+12.3f} {status:>6}"
        )

    print("\n[4] Upstream Sensor QC Audit")
    qc_header = f"  {'Case':<26} {'Date':<11} {'Flagged':<40} {'Status':>6}"
    print(qc_header)
    print("  " + "-" * (len(qc_header) - 2))
    for row in qc_rows:
        flagged_str = ", ".join(row["flagged_units"]) if row["flagged_units"] else "(none)"
        status = "PASS" if row["passed"] else "FAIL"
        print(f"  {row['case']:<26} {row['issuance_date']:<11} {flagged_str:<40} {status:>6}")

    print("\n[5] Strict Temporal Anti-Leakage Mutation Audit")
    print(
        f"  Climatology ({leak['climatology_fit_end_date']}) : "
        f"max_abs_diff = {leak['climatology_max_abs_diff']} "
        f"({'PASS' if leak['climatology_max_abs_diff'] == 0.0 else 'FAIL'})"
    )
    print(
        f"  Sensor QC   ({leak['sensor_qc_issuance_date']}) : "
        f"max_score_diff = {leak['sensor_qc_max_score_diff']} | "
        f"flags_identical = {leak['sensor_qc_flags_identical']} "
        f"({'PASS' if leak['passed'] else 'FAIL'})"
    )

    overall = "PASS" if report["overall_passed"] else "FAIL"
    print("\n" + "=" * 84)
    print(f"OVERALL LAB VERIFICATION STATUS: {overall}")
    print("=" * 84)


def run_verification(cube_path: Path | None, out_dir: Path) -> int:
    """Execute all Phase 0 + Phase 1 workstation diagnostics and save report.json."""
    out_dir.mkdir(parents=True, exist_ok=True)

    if cube_path is None:
        target_cube = out_dir / "ladakh_lab_audit.zarr"
        ds = generate_synthetic_ladakh_cube(target_cube, start="1981-01-01", end="2025-12-01")
        write_cube_zarr_v3(ds, target_cube, chunks={"time": 120, "unit_id": 4})
    else:
        target_cube = cube_path

    env_info = _collect_environment_info()
    zarr_info, zarr_ok = _audit_zarr_and_dask(target_cube)
    regime_rows, regimes_ok = _audit_physical_regimes(target_cube)
    qc_rows, qc_ok = _audit_sensor_qc(target_cube)
    leak_info, leak_ok = _audit_anti_leakage(target_cube)

    overall_passed = zarr_ok and regimes_ok and qc_ok and leak_ok
    report: dict[str, Any] = {
        "overall_passed": overall_passed,
        "environment": env_info,
        "zarr_v3": zarr_info,
        "physical_regimes": regime_rows,
        "sensor_qc": qc_rows,
        "anti_leakage": leak_info,
    }

    report_path = out_dir / "report.json"
    report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    _print_report(report)
    print(f"JSON summary written to: {report_path}")
    return 0 if overall_passed else 1


def main(argv: list[str] | None = None) -> int:
    """Parse CLI arguments and execute the lab workstation verification harness."""
    parser = argparse.ArgumentParser(
        description="GeoHarvest AI Phase 0 + Phase 1 Lab Workstation Diagnostic Harness"
    )
    parser.add_argument(
        "--cube-path",
        type=Path,
        default=None,
        help="Optional existing Zarr v3 cube path (if omitted, generates synthetic Ladakh cube).",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=Path("artifacts/phase01_audit"),
        help="Output directory for report.json and temporary synthetic cube (gitignored).",
    )
    args = parser.parse_args(argv)
    return run_verification(cube_path=args.cube_path, out_dir=args.out_dir)


if __name__ == "__main__":
    sys.exit(main())
