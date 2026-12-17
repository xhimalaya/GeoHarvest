#!/usr/bin/env python3
"""Standalone lab workstation verification script for GeoHarvest AI Phase 2.

Loads the symbolic physical ontology, runs regime-aware Tigramite PCMCI+ causal discovery on
the synthetic Ladakh cube (train_end_date="2015-12-01"), prints Leh/Nubra/Zanskar/Changthang
seasonal driver dominance, verifies zero forbidden edges and exact 0.0 anti-leakage diff, and
writes a gitignored JSON audit summary to artifacts/phase02_audit/report.json.
"""

from __future__ import annotations

import argparse
import json
import platform
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

import networkx as nx
import pandas as pd

from geoharvest_ai.causal import (
    CAUSAL_CANDIDATE_VARS,
    run_regime_causal_discovery,
    summarize_driver_dominance,
)
from geoharvest_ai.data import (
    generate_synthetic_ladakh_cube,
    open_cube_zarr_v3,
    write_cube_zarr_v3,
)
from geoharvest_ai.knowledge import PhysicalKnowledgeGraph, build_pathway_templates


def _format_top_drivers(df: pd.DataFrame, subregion: str, season: str, limit: int = 3) -> str:
    """Format top-k ranked causal drivers for a (subregion, season) cell."""
    sub = df[(df["subregion"] == subregion) & (df["season"] == season)].head(limit)
    if sub.empty:
        return "(none)"
    parts = [
        f"{row['source']}(lag={int(row['lag_months'])}, r={float(row['effect_strength']):+.2f})"
        for _, row in sub.iterrows()
    ]
    return ", ".join(parts)


def run_verification(
    cube_path: Path | None,
    ontology_path: Path,
    out_dir: Path,
    train_end_date: str = "2015-12-01",
) -> int:
    """Execute all Phase 2 ontology, PCMCI+, template, and anti-leakage diagnostics."""
    t0 = time.perf_counter()
    out_dir.mkdir(parents=True, exist_ok=True)

    kg = PhysicalKnowledgeGraph.from_yaml(ontology_path)
    if cube_path is None:
        target_cube = out_dir / "ladakh_phase02_audit.zarr"
        ds = generate_synthetic_ladakh_cube(target_cube, start="1981-01-01", end="2025-12-01")
        write_cube_zarr_v3(ds, target_cube, chunks={"time": 120, "unit_id": 4})
    else:
        target_cube = cube_path

    # 1. Run ontology-constrained regime PCMCI+
    causal_dir = out_dir / "causal_graphs"
    artifact = run_regime_causal_discovery(
        target_cube,
        kg,
        train_end_date=train_end_date,
        target_vars=("snow_cover_pct", "lst_c"),
        tau_max=3,
        pc_alpha=0.05,
        alpha_level=0.05,
        artifact_dir=causal_dir,
    )

    # 2. Verify zero forbidden reverse/exogenous edges anywhere in artifact
    forbidden_edges_found: list[dict[str, Any]] = []
    total_edges = 0
    consistent_edges = 0
    for regime in artifact.regimes:
        for edge in regime.edges:
            total_edges += 1
            if edge.sign_consistent_with_ontology:
                consistent_edges += 1
            if not kg.is_edge_physically_allowed(edge.source, edge.target):
                forbidden_edges_found.append(
                    {
                        "subregion": regime.subregion,
                        "season": regime.season,
                        "source": edge.source,
                        "target": edge.target,
                        "lag_months": edge.lag_months,
                    }
                )
    zero_forbidden_ok = len(forbidden_edges_found) == 0

    # 3. Verify key regional regimes (Zanskar DJF vs. Changthang MAM/JJA)
    regime_map = {(r.subregion, r.season): r for r in artifact.regimes}
    zanskar_djf_ok = any(
        e.target == "snow_cover_pct"
        and e.source in ("wd_index", "precip_mm")
        and e.sign == "positive"
        and e.effect_strength > 0.25
        for e in regime_map[("Zanskar", "DJF")].edges
    )
    changthang_warm_edges = (
        regime_map[("Changthang", "MAM")].edges + regime_map[("Changthang", "JJA")].edges
    )
    changthang_warm_ok = any(
        e.target in ("snow_cover_pct", "lst_c")
        and e.source in ("solar_rad_wm2", "air_temp_c")
        for e in changthang_warm_edges
    )

    # 4. Build validated expert graph templates
    templates = build_pathway_templates(kg, causal_artifact=artifact)
    templates_ok = set(templates.keys()) == {
        "climatology",
        "thermodynamic",
        "atmospheric",
        "satellite",
        "dynamical_seas5",
    }

    # 5. Strict anti-leakage future-mutation audit on PCMCI+
    ds_mut = open_cube_zarr_v3(target_cube).load()
    future_mask = pd.DatetimeIndex(ds_mut.coords["time"].values) > pd.Timestamp(train_end_date)
    for var_name in CAUSAL_CANDIDATE_VARS:
        arr = ds_mut[var_name].to_numpy().copy()
        arr[future_mask, :] = arr[future_mask, :] + 500.0
        ds_mut[var_name] = (("time", "unit_id"), arr)

    with tempfile.TemporaryDirectory() as tmp_dir:
        mut_cube_path = Path(tmp_dir) / "mutated.zarr"
        write_cube_zarr_v3(ds_mut, mut_cube_path, chunks={"time": 120, "unit_id": 4})
        mutated_artifact = run_regime_causal_discovery(
            mut_cube_path,
            kg,
            train_end_date=train_end_date,
            target_vars=("snow_cover_pct", "lst_c"),
            tau_max=3,
            pc_alpha=0.05,
            alpha_level=0.05,
        )

    base_json = artifact.model_dump_json()
    mut_json = mutated_artifact.model_dump_json()
    anti_leakage_identical = base_json == mut_json
    anti_leakage_diff = 0.0 if anti_leakage_identical else 1.0

    # 6. Driver dominance summaries
    snow_dom = summarize_driver_dominance(artifact, "snow_cover_pct")
    lst_dom = summarize_driver_dominance(artifact, "lst_c")

    elapsed_s = round(time.perf_counter() - t0, 2)
    overall_passed = (
        zero_forbidden_ok
        and zanskar_djf_ok
        and changthang_warm_ok
        and templates_ok
        and anti_leakage_identical
    )

    report: dict[str, Any] = {
        "overall_passed": overall_passed,
        "elapsed_seconds": elapsed_s,
        "environment": {
            "python_version": platform.python_version(),
            "networkx_version": nx.__version__,
        },
        "ontology": {
            "path": str(ontology_path),
            "n_nodes": len(kg.node_names),
            "n_edges": len(kg.config.edges),
            "n_equations": len(kg.config.equations),
        },
        "causal_discovery": {
            "train_end_date": train_end_date,
            "n_regimes": len(artifact.regimes),
            "total_significant_edges": total_edges,
            "ontology_sign_consistent_edges": consistent_edges,
            "forbidden_edges_found": forbidden_edges_found,
            "zanskar_djf_wd_precip_ok": zanskar_djf_ok,
            "changthang_warm_thermal_rad_ok": changthang_warm_ok,
            "top_snow_drivers": snow_dom[snow_dom["rank"] <= 3].to_dict(orient="records")
            if not snow_dom.empty
            else [],
            "top_lst_drivers": lst_dom[lst_dom["rank"] <= 3].to_dict(orient="records")
            if not lst_dom.empty
            else [],
        },
        "templates": {
            "pathways": sorted(templates.keys()),
            "passed": templates_ok,
        },
        "anti_leakage": {
            "train_end_date": train_end_date,
            "artifact_json_identical": anti_leakage_identical,
            "max_abs_diff": anti_leakage_diff,
            "passed": anti_leakage_identical,
        },
    }

    report_path = out_dir / "report.json"
    report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    # Structured console output
    print("=" * 96)
    print("GeoHarvest AI — Phase 2 Lab Workstation Verification Report (Ontology + PCMCI+)")
    print("=" * 96)
    print(
        f"Ontology      : {ontology_path} ({len(kg.node_names)} nodes, "
        f"{len(kg.config.edges)} edges, {len(kg.config.equations)} equations)"
    )
    print(
        f"PCMCI+ Run    : train_end_date={train_end_date} | regimes={len(artifact.regimes)} | "
        f"edges={total_edges} (sign-consistent={consistent_edges}) | elapsed={elapsed_s}s"
    )
    print(
        f"Constraints   : forbidden_edges={len(forbidden_edges_found)} "
        f"({'PASS' if zero_forbidden_ok else 'FAIL'}) | "
        f"anti_leakage_diff={anti_leakage_diff} "
        f"({'PASS' if anti_leakage_identical else 'FAIL'})"
    )

    print("\n[Top Seasonal Causal Drivers -> snow_cover_pct]")
    for subregion in ("Leh", "Nubra", "Zanskar", "Changthang"):
        print(f"  {subregion}:")
        for season in ("DJF", "MAM", "JJA", "SON"):
            print(f"    {season}: {_format_top_drivers(snow_dom, subregion, season)}")

    print("\n[Top Seasonal Causal Drivers -> lst_c]")
    for subregion in ("Leh", "Nubra", "Zanskar", "Changthang"):
        print(f"  {subregion}:")
        for season in ("DJF", "MAM", "JJA", "SON"):
            print(f"    {season}: {_format_top_drivers(lst_dom, subregion, season)}")

    print("\n" + "=" * 96)
    print(f"OVERALL PHASE 2 VERIFICATION STATUS: {'PASS' if overall_passed else 'FAIL'}")
    print("=" * 96)
    print(f"JSON summary written to: {report_path}")
    return 0 if overall_passed else 1


def main(argv: list[str] | None = None) -> int:
    """Parse CLI arguments and run Phase 2 lab verification."""
    parser = argparse.ArgumentParser(
        description="GeoHarvest AI Phase 2 Lab Workstation Diagnostic Harness"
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
        "--out-dir",
        type=Path,
        default=Path("artifacts/phase02_audit"),
        help="Output directory for report.json and causal graph JSON (gitignored).",
    )
    parser.add_argument(
        "--train-end-date",
        type=str,
        default="2015-12-01",
        help="Strict temporal cutoff date for causal discovery (ISO YYYY-MM-DD).",
    )
    args = parser.parse_args(argv)
    return run_verification(
        cube_path=args.cube_path,
        ontology_path=args.ontology_path,
        out_dir=args.out_dir,
        train_end_date=args.train_end_date,
    )


if __name__ == "__main__":
    sys.exit(main())
