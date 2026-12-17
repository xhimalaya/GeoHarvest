"""Regime-aware Tigramite PCMCI+ causal discovery engine with strict temporal anti-leakage."""

from __future__ import annotations

import math
from collections.abc import Sequence
from datetime import date
from pathlib import Path
from typing import Literal

import numpy as np
import pandas as pd
import xarray as xr
from pydantic import BaseModel, ConfigDict, Field, field_validator
from tigramite.data_processing import DataFrame as TigramiteDataFrame
from tigramite.independence_tests.parcorr import ParCorr
from tigramite.pcmci import PCMCI

from geoharvest_ai.data.cube import (
    ANOMALY_VAR_MAP,
    compute_standardized_anomalies,
    open_cube_zarr_v3,
)
from geoharvest_ai.data.synthetic import LADAKH_SUBREGIONS
from geoharvest_ai.knowledge.ontology import ExpectedSign, PhysicalKnowledgeGraph

SeasonName = Literal["DJF", "MAM", "JJA", "SON"]
EffectSign = Literal["positive", "negative"]

CAUSAL_CANDIDATE_VARS: tuple[str, ...] = (
    "snow_cover_pct",
    "lst_c",
    "air_temp_c",
    "precip_mm",
    "solar_rad_wm2",
    "wind_ms",
    "rh_pct",
    "soil_moisture",
    "wd_index",
    "nao_index",
    "enso_index",
)

SEASON_MONTHS: dict[SeasonName, tuple[int, int, int]] = {
    "DJF": (12, 1, 2),
    "MAM": (3, 4, 5),
    "JJA": (6, 7, 8),
    "SON": (9, 10, 11),
}

_SEASON_ORDER: tuple[SeasonName, ...] = ("DJF", "MAM", "JJA", "SON")
_TARGET_ALIAS_TO_PHYSICAL: dict[str, str] = {
    "snow_cover_anomaly": "snow_cover_pct",
    "lst_anomaly": "lst_c",
}


class CausalEdgeResult(BaseModel):
    """Single statistically significant lagged causal link discovered by PCMCI+."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    source: str = Field(min_length=1)
    target: str = Field(min_length=1)
    lag_months: int = Field(ge=1)
    effect_strength: float = Field(allow_inf_nan=False)
    p_value: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)
    sign: EffectSign
    expected_ontology_sign: ExpectedSign | None
    sign_consistent_with_ontology: bool

    @field_validator("effect_strength")
    @classmethod
    def _validate_effect_finite(cls, value: float) -> float:
        if not math.isfinite(value):
            raise ValueError(f"effect_strength must be finite, got {value!r}")
        return value


class RegimeCausalGraph(BaseModel):
    """Causal discovery output for a single ``(subregion, season)`` climate regime."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    subregion: str = Field(min_length=1)
    season: SeasonName
    n_active_samples: int = Field(ge=0)
    edges: list[CausalEdgeResult] = Field(default_factory=list)


class CausalDiscoveryArtifact(BaseModel):
    """Serializable, anti-leakage causal discovery artifact locked to ``train_end_date``."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    train_end_date: str = Field(min_length=1)
    tau_max: int = Field(ge=1)
    pc_alpha: float = Field(gt=0.0, lt=1.0)
    alpha_level: float = Field(gt=0.0, lt=1.0)
    variables: list[str] = Field(min_length=2)
    target_vars: list[str] = Field(min_length=1)
    regimes: list[RegimeCausalGraph] = Field(default_factory=list)


def _ordered_subregions(ds: xr.Dataset) -> list[str]:
    """Return unique subregions preserving canonical Ladakh order first."""
    found = {str(s) for s in ds.coords["subregion"].values}
    canonical = [s for s in LADAKH_SUBREGIONS if s in found]
    extras = sorted(found - set(canonical))
    return canonical + extras


def _prune_degenerate_assumptions(
    base_assumptions: dict[int, dict[tuple[int, int], str]],
    degenerate_cols: set[int],
) -> dict[int, dict[tuple[int, int], str]]:
    """Remove links involving constant or insufficient-sample columns for ParCorr safety."""
    if not degenerate_cols:
        return base_assumptions
    pruned: dict[int, dict[tuple[int, int], str]] = {}
    for j, links in base_assumptions.items():
        if j in degenerate_cols:
            pruned[j] = {}
        else:
            pruned[j] = {
                (i, lag): link_type
                for (i, lag), link_type in links.items()
                if i not in degenerate_cols
            }
    return pruned


def run_regime_causal_discovery(
    cube_or_path: Path | str | xr.Dataset,
    kg: PhysicalKnowledgeGraph,
    train_end_date: date | str,
    *,
    target_vars: Sequence[str] = ("snow_cover_pct", "lst_c"),
    candidate_vars: Sequence[str] = CAUSAL_CANDIDATE_VARS,
    tau_max: int = 3,
    pc_alpha: float = 0.05,
    alpha_level: float = 0.05,
    artifact_dir: Path | str | None = None,
) -> CausalDiscoveryArtifact:
    """Run ontology-constrained, seasonally masked Tigramite PCMCI+ strictly on ``t <= train_end``.

    Uses ``ParCorr(significance="analytic", mask_type="y")`` over the continuous monthly timeline
    where ``mask[t, j] = False`` marks active target-season rows and ``mask[t, j] = True`` masks
    out non-target seasons so lag-1..tau_max parents from preceding months remain intact.
    """
    if tau_max < 1:
        raise ValueError(f"tau_max must be >= 1, got {tau_max}")

    cutoff = pd.Timestamp(train_end_date)
    cutoff_iso = cutoff.date().isoformat()
    var_list = list(candidate_vars)
    target_list = [_TARGET_ALIAS_TO_PHYSICAL.get(t, t) for t in target_vars]

    missing_targets = [t for t in target_list if t not in var_list]
    if missing_targets:
        raise ValueError(f"target_vars {missing_targets} must be included in candidate_vars")

    # STRICT ANTI-LEAKAGE: slice to time <= train_end_date before computing anomalies or graphs
    if isinstance(cube_or_path, xr.Dataset):
        ds_train = cube_or_path.sel(time=slice(None, cutoff)).load()
    else:
        ds_opened = open_cube_zarr_v3(cube_or_path)
        try:
            ds_train = ds_opened.sel(time=slice(None, cutoff)).load()
        finally:
            ds_opened.close()

    if ds_train.sizes["time"] < tau_max + 6:
        raise ValueError(
            f"Insufficient training timestamps <= {cutoff_iso}: got {ds_train.sizes['time']}"
        )

    anom_ds = compute_standardized_anomalies(
        ds_train, fit_end_date=cutoff, variables=var_list
    )
    anom_var_names = [ANOMALY_VAR_MAP.get(v, f"{v}_anomaly") for v in var_list]
    months = pd.DatetimeIndex(anom_ds.coords["time"].values).month.to_numpy(dtype=np.int32)
    n_time = len(months)
    n_vars = len(var_list)

    base_link_assumptions = kg.export_tigramite_link_assumptions(
        var_list, tau_max=tau_max, include_contemporaneous=False
    )

    subregion_coord = [str(s) for s in anom_ds.coords["subregion"].values]
    unit_coord = [str(u) for u in anom_ds.coords["unit_id"].values]
    regimes: list[RegimeCausalGraph] = []

    for subregion in _ordered_subregions(anom_ds):
        sub_units = [u for u, s in zip(unit_coord, subregion_coord, strict=True) if s == subregion]
        cols: list[np.ndarray] = []
        for anom_var in anom_var_names:
            pooled = (
                anom_ds[anom_var]
                .sel(unit_id=sub_units)
                .mean(dim="unit_id", skipna=True)
                .to_numpy()
                .astype(np.float64)
            )
            cols.append(pooled)
        raw_matrix = np.column_stack(cols)
        finite_mask = np.isfinite(raw_matrix)
        clean_matrix = np.where(finite_mask, raw_matrix, 0.0)

        for season in _SEASON_ORDER:
            in_season = np.isin(months, SEASON_MONTHS[season])
            n_active = int(np.sum(in_season))

            # Tigramite convention (empirically verified on 5.2.x):
            # True = masked OUT (excluded), False = ACTIVE (included).
            season_mask = np.ones((n_time, n_vars), dtype=bool)
            season_mask[in_season, :] = False
            season_mask |= ~finite_mask

            # Identify degenerate (constant or too-sparse) columns defensively
            degenerate_cols: set[int] = set()
            for col_idx in range(n_vars):
                active_vals = clean_matrix[~season_mask[:, col_idx], col_idx]
                if len(active_vals) < tau_max + 4 or float(np.std(active_vals)) <= 1e-10:
                    degenerate_cols.add(col_idx)

            if n_active < tau_max + 4 or len(degenerate_cols) >= n_vars - 1:
                regimes.append(
                    RegimeCausalGraph(
                        subregion=subregion,
                        season=season,
                        n_active_samples=n_active,
                        edges=[],
                    )
                )
                continue

            season_assumptions = _prune_degenerate_assumptions(
                base_link_assumptions, degenerate_cols
            )
            tig_df = TigramiteDataFrame(
                clean_matrix,
                mask=season_mask,
                var_names=var_list,
            )
            parcorr = ParCorr(significance="analytic", mask_type="y")
            pcmci = PCMCI(dataframe=tig_df, cond_ind_test=parcorr, verbosity=0)
            results = pcmci.run_pcmciplus(
                tau_min=1,
                tau_max=tau_max,
                pc_alpha=pc_alpha,
                link_assumptions=season_assumptions,
            )

            graph_arr = results["graph"]
            val_matrix = results["val_matrix"]
            p_matrix = results["p_matrix"]

            discovered: list[CausalEdgeResult] = []
            for j, target in enumerate(var_list):
                for i, source in enumerate(var_list):
                    if i == j:
                        continue
                    for tau in range(1, tau_max + 1):
                        link_str = str(graph_arr[i, j, tau]).strip()
                        if not link_str:
                            continue
                        p_val = float(p_matrix[i, j, tau])
                        effect = float(val_matrix[i, j, tau])
                        if not (math.isfinite(p_val) and math.isfinite(effect)):
                            continue
                        if p_val > alpha_level:
                            continue

                        sign: EffectSign = "positive" if effect >= 0.0 else "negative"
                        onto_edge = kg.get_edge(source, target)
                        expected_sign = onto_edge.expected_sign if onto_edge is not None else None
                        consistent = (
                            expected_sign is None
                            or expected_sign == "ambiguous"
                            or expected_sign == sign
                        )
                        discovered.append(
                            CausalEdgeResult(
                                source=source,
                                target=target,
                                lag_months=tau,
                                effect_strength=effect,
                                p_value=max(0.0, min(1.0, p_val)),
                                sign=sign,
                                expected_ontology_sign=expected_sign,
                                sign_consistent_with_ontology=consistent,
                            )
                        )

            discovered.sort(
                key=lambda e: (e.target, -abs(e.effect_strength), e.source, e.lag_months)
            )
            regimes.append(
                RegimeCausalGraph(
                    subregion=subregion,
                    season=season,
                    n_active_samples=n_active,
                    edges=discovered,
                )
            )

    artifact = CausalDiscoveryArtifact(
        train_end_date=cutoff_iso,
        tau_max=tau_max,
        pc_alpha=pc_alpha,
        alpha_level=alpha_level,
        variables=var_list,
        target_vars=target_list,
        regimes=regimes,
    )

    if artifact_dir is not None:
        out_dir = Path(artifact_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        out_file = out_dir / f"{cutoff_iso}.json"
        out_file.write_text(artifact.model_dump_json(indent=2) + "\n", encoding="utf-8")

    return artifact


def summarize_driver_dominance(
    artifact: CausalDiscoveryArtifact,
    target_var: str,
) -> pd.DataFrame:
    """Rank significant causal drivers per ``(subregion, season)`` for ``target_var``."""
    phys_target = _TARGET_ALIAS_TO_PHYSICAL.get(target_var, target_var)
    columns = [
        "subregion",
        "season",
        "rank",
        "source",
        "lag_months",
        "effect_strength",
        "abs_effect",
        "p_value",
        "sign",
        "sign_consistent_with_ontology",
    ]
    rows: list[dict[str, object]] = []

    for regime in artifact.regimes:
        target_edges = [e for e in regime.edges if e.target == phys_target]
        target_edges.sort(
            key=lambda e: (-abs(e.effect_strength), e.p_value, e.source, e.lag_months)
        )
        for rank_idx, edge in enumerate(target_edges, start=1):
            rows.append(
                {
                    "subregion": regime.subregion,
                    "season": regime.season,
                    "rank": rank_idx,
                    "source": edge.source,
                    "lag_months": edge.lag_months,
                    "effect_strength": round(edge.effect_strength, 4),
                    "abs_effect": round(abs(edge.effect_strength), 4),
                    "p_value": round(edge.p_value, 6),
                    "sign": edge.sign,
                    "sign_consistent_with_ontology": edge.sign_consistent_with_ontology,
                }
            )

    if not rows:
        return pd.DataFrame(columns=columns)
    return pd.DataFrame(rows, columns=columns)


__all__ = [
    "CAUSAL_CANDIDATE_VARS",
    "CausalDiscoveryArtifact",
    "CausalEdgeResult",
    "EffectSign",
    "RegimeCausalGraph",
    "SEASON_MONTHS",
    "SeasonName",
    "run_regime_causal_discovery",
    "summarize_driver_dominance",
]
