"""Leak-free expanding-window rolling-origin hindcast engine with Parquet & MLflow persistence."""

from __future__ import annotations

import argparse
import math
import sys
import tempfile
from collections.abc import Callable, Sequence
from datetime import date
from pathlib import Path
from typing import Any, Literal

import numpy as np
import pandas as pd
import xarray as xr
import yaml
from pydantic import BaseModel, ConfigDict, Field
from sklearn.ensemble import IsolationForest

import geoharvest_ai.experts  # noqa: F401  # ensure Phase 3 experts are registered
import geoharvest_ai.hindcast.baselines  # noqa: F401  # ensure E01/E02 baselines are registered
from geoharvest_ai.causal.pcmci_runner import (
    CausalDiscoveryArtifact,
    run_regime_causal_discovery,
)
from geoharvest_ai.contracts.schemas import (
    ExpertForecast,
    NeuronInput,
    SpatialUnit,
    TargetVariable,
)
from geoharvest_ai.data.cube import CORE_VARIABLES, open_cube_zarr_v3
from geoharvest_ai.data.synthetic import generate_synthetic_ladakh_cube
from geoharvest_ai.evaluation.metrics import compute_stratified_metrics
from geoharvest_ai.experts.base import (
    TARGET_TO_PHYSICAL,
    BaseExpert,
    month_to_season,
    resolve_source_availability,
)
from geoharvest_ai.experts.registry import create_expert
from geoharvest_ai.hindcast.splits import (
    HindcastSplitConfig,
    RollingOriginFold,
    SplitName,
    assert_no_temporal_leakage,
    generate_rolling_folds,
)
from geoharvest_ai.knowledge.ontology import PhysicalKnowledgeGraph
from geoharvest_ai.neurons.sensor_qc import (
    PHYSICAL_BOUNDS,
    SensorQCNeuron,
    _build_hard_bound_valid_mask,
)
from geoharvest_ai.ops.schemas import DataSourceConfig
from geoharvest_ai.ops.store import ObservatoryStore

SensorQCMode = Literal["per_fold", "per_month"]
_DEFAULT_Q10_Z: float = -1.2815515655446004
_DEFAULT_Q90_Z: float = 1.2815515655446004
_LAPSE_RATE_C_PER_KM: float = 6.5
_MIN_QC_HISTORY: int = 24


class HindcastRunConfig(BaseModel):
    """Configuration schema for an expanding-window rolling-origin hindcast run."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    target_variables: tuple[TargetVariable, ...] = ("snow_cover_anomaly", "lst_anomaly")
    lead_months: tuple[int, ...] = (1, 3)
    experts: tuple[str, ...] = (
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
    split: HindcastSplitConfig = Field(default_factory=HindcastSplitConfig)
    use_causal_discovery: bool = True
    gnn_epochs: int = Field(default=25, ge=1)
    sensor_qc_mode: SensorQCMode = "per_fold"
    rolling_error_window_months: int = Field(default=24, ge=1)
    seed: int = 42
    ontology_path: str = "configs/physical_ontology.yaml"
    data_sources_path: str = "configs/data_sources.yaml"
    output_dir: str = "artifacts/hindcasts"
    mlflow_tracking_dir: str = "mlruns"

    @classmethod
    def from_yaml(cls, path: Path | str) -> HindcastRunConfig:
        """Load and strictly validate a hindcast YAML config."""
        raw = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError(f"Expected YAML mapping in {path}, got {type(raw).__name__}")
        return cls.model_validate(raw)


class HindcastRunResult(BaseModel):
    """Artifact manifest & summary metadata returned by ``run_rolling_hindcast``."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    oof_path: Path
    blind_test_path: Path
    metrics_path: Path
    oof_rows: int
    blind_rows: int
    n_folds: int
    experts: tuple[str, ...]
    mlflow_run_id: str | None = None


class _FoldSensorQCEvaluator:
    """Fold-fitted leak-free coherence IsolationForest matching ``SensorQCNeuron`` semantics.

    Fits ``IsolationForest`` and the ``air_temp_c ~ solar_rad_wm2`` linear baseline strictly on
    timestamps ``<= fit_end_date`` (which is strictly ``< issuance_date`` for every issuance in
    the fold), then evaluates hard bounds, missingness, and coherence residuals freshly at each
    ``issuance_date`` strictly on ``time <= issuance_date``.
    """

    def __init__(
        self,
        ds_train: xr.Dataset,
        *,
        contamination: float = 0.02,
        random_state: int = 42,
    ) -> None:
        self._unit_ids = [str(u) for u in ds_train.coords["unit_id"].values]
        self._unit_to_idx = {uid: i for i, uid in enumerate(self._unit_ids)}
        self._subregions = [str(s) for s in ds_train.coords["subregion"].values]
        elev_low = ds_train.coords["elev_low_m"].to_numpy().astype(np.float64)
        elev_high = ds_train.coords["elev_high_m"].to_numpy().astype(np.float64)
        self._elev_mid_km = 0.5 * (elev_low + elev_high) / 1000.0

        self._subregion_groups: dict[str, list[int]] = {}
        for idx, sub in enumerate(self._subregions):
            self._subregion_groups.setdefault(sub, []).append(idx)

        air_temp = ds_train["air_temp_c"].to_numpy().astype(np.float64)
        lst = ds_train["lst_c"].to_numpy().astype(np.float64)
        solar = ds_train["solar_rad_wm2"].to_numpy().astype(np.float64)
        bound_valid = _build_hard_bound_valid_mask(ds_train)

        n_time, n_units = air_temp.shape
        feats = np.full((n_time, n_units, 3), np.nan, dtype=np.float64)
        feats[:, :, 0] = air_temp - lst

        lapse_adj = air_temp + _LAPSE_RATE_C_PER_KM * (self._elev_mid_km[None, :] - 3.5)
        for indices in self._subregion_groups.values():
            grp = lapse_adj[:, indices]
            has_fin = np.any(np.isfinite(grp), axis=1)
            med = np.full((n_time, 1), np.nan, dtype=np.float64)
            if bool(np.any(has_fin)):
                med[has_fin, 0] = np.nanmedian(grp[has_fin], axis=1)
            for pos, uidx in enumerate(indices):
                feats[:, uidx, 1] = grp[:, pos] - med[:, 0]

        self._solar_slope = np.zeros(n_units, dtype=np.float64)
        self._solar_intercept = np.zeros(n_units, dtype=np.float64)
        for j in range(n_units):
            x_h = solar[:, j]
            y_h = air_temp[:, j]
            m = bound_valid[:, j] & np.isfinite(x_h) & np.isfinite(y_h)
            if int(np.sum(m)) >= 2 and float(np.std(x_h[m])) > 1e-6:
                xm = x_h[m]
                ym = y_h[m]
                x_mu = float(np.mean(xm))
                y_mu = float(np.mean(ym))
                slope = float(np.sum((xm - x_mu) * (ym - y_mu)) / np.sum((xm - x_mu) ** 2))
                intercept = y_mu - slope * x_mu
            else:
                slope = 0.0
                intercept = float(np.nanmean(y_h)) if np.any(np.isfinite(y_h)) else 0.0
            self._solar_slope[j] = slope
            self._solar_intercept[j] = intercept
            feats[:, j, 2] = air_temp[:, j] - (slope * solar[:, j] + intercept)

        self._iforests: dict[int, IsolationForest] = {}
        for j in range(n_units):
            hist_f = feats[:, j, :]
            valid_rows = bound_valid[:, j] & np.all(np.isfinite(hist_f), axis=1)
            if int(np.sum(valid_rows)) >= _MIN_QC_HISTORY:
                clf = IsolationForest(
                    contamination=contamination,
                    random_state=random_state + j,
                )
                clf.fit(hist_f[valid_rows])
                self._iforests[j] = clf

    def evaluate_batch(
        self,
        ds_issuances: xr.Dataset,
    ) -> list[tuple[dict[str, float], set[str]]]:
        """Score a batch of issuance timestamps independently using strictly past-fitted QC models.

        Each timestamp ``k`` is evaluated solely from its own observation slice ``ds_issuances[k]``
        plus the fold parameters fitted strictly on ``time <= fold.fit_end_date``, guaranteeing
        zero cross-timestamp or future leakage while amortizing scikit-learn dispatch overhead.
        """
        n_t = ds_issuances.sizes["time"]
        n_u = len(self._unit_ids)

        air_mat = ds_issuances["air_temp_c"].to_numpy().astype(np.float64)
        lst_mat = ds_issuances["lst_c"].to_numpy().astype(np.float64)
        solar_mat = ds_issuances["solar_rad_wm2"].to_numpy().astype(np.float64)

        core_stack = np.stack(
            [ds_issuances[v].to_numpy().astype(np.float64) for v in CORE_VARIABLES],
            axis=0,
        )  # (V, T, U)
        missing_fracs = np.mean(~np.isfinite(core_stack), axis=0)  # (T, U)

        bound_faults = np.zeros((n_t, n_u), dtype=bool)
        for var_name, (low, high) in PHYSICAL_BOUNDS.items():
            if var_name not in ds_issuances.data_vars:
                continue
            arr = ds_issuances[var_name].to_numpy().astype(np.float64)
            fin = np.isfinite(arr)
            if low is not None:
                bound_faults |= fin & (arr < low)
            if high is not None:
                bound_faults |= fin & (arr > high)

        lapse_adj = air_mat + _LAPSE_RATE_C_PER_KM * (self._elev_mid_km[None, :] - 3.5)
        peer_dev = np.full((n_t, n_u), np.nan, dtype=np.float64)
        for indices in self._subregion_groups.values():
            grp = lapse_adj[:, indices]
            has_fin = np.any(np.isfinite(grp), axis=1)
            med = np.full((n_t, 1), np.nan, dtype=np.float64)
            if bool(np.any(has_fin)):
                med[has_fin, 0] = np.nanmedian(grp[has_fin], axis=1)
            for pos, uidx in enumerate(indices):
                peer_dev[:, uidx] = grp[:, pos] - med[:, 0]

        coherence_faults = np.zeros((n_t, n_u), dtype=bool)
        for j in range(n_u):
            clf = self._iforests.get(j)
            if clf is None:
                continue
            solar_resid = air_mat[:, j] - (
                self._solar_slope[j] * solar_mat[:, j] + self._solar_intercept[j]
            )
            feats_j = np.column_stack([air_mat[:, j] - lst_mat[:, j], peer_dev[:, j], solar_resid])
            eligible = (~bound_faults[:, j]) & np.all(np.isfinite(feats_j), axis=1)
            if bool(np.any(eligible)):
                dec_scores = clf.decision_function(feats_j[eligible])
                # dec_score < -0.05 strictly implies IsolationForest predict == -1 (< 0.0)
                coherence_faults[eligible, j] = dec_scores < -0.05

        results: list[tuple[dict[str, float], set[str]]] = []
        for t_idx in range(n_t):
            scores: dict[str, float] = {}
            flagged: set[str] = set()
            for j, uid in enumerate(self._unit_ids):
                mf = float(missing_fracs[t_idx, j])
                if bool(bound_faults[t_idx, j] or coherence_faults[t_idx, j]):
                    flagged.add(uid)
                    q = max(0.05, 0.25 * (1.0 - mf))
                else:
                    q = max(0.80, 1.0 - 0.20 * mf)
                scores[uid] = round(float(np.clip(q, 0.0, 1.0)), 4)
            results.append((scores, flagged))
        return results


def _load_data_sources(
    data_sources_path: Path | str | None,
    ontology_path: Path | str | None,
) -> list[DataSourceConfig]:
    if data_sources_path is None:
        return []
    path = Path(data_sources_path)
    if not path.is_file():
        return []
    with tempfile.TemporaryDirectory() as tmp_dir:
        store = ObservatoryStore(
            db_path=Path(tmp_dir) / "hindcast_sources.db",
            seed_path=path,
            ontology_path=ontology_path,
        )
        return store.list_sources()


def _extract_spatial_units(ds: xr.Dataset) -> list[SpatialUnit]:
    units: list[SpatialUnit] = []
    for idx in range(ds.sizes["unit_id"]):
        units.append(
            SpatialUnit(
                unit_id=str(ds.coords["unit_id"].values[idx]),
                basin=str(ds.coords["basin"].values[idx]),
                subregion=str(ds.coords["subregion"].values[idx]),
                elevation_band_m=(
                    int(ds.coords["elev_low_m"].values[idx]),
                    int(ds.coords["elev_high_m"].values[idx]),
                ),
                area_km2=float(ds.coords["area_km2"].values[idx]),
                centroid_lat=float(ds.coords["centroid_lat"].values[idx]),
                centroid_lon=float(ds.coords["centroid_lon"].values[idx]),
            )
        )
    return units


def _split_flag_counts(flags: Sequence[str]) -> tuple[int, int]:
    """Split ``physics_flags`` into ``(physical_violations, modality_advisories)``."""
    phys_viol = 0
    advisories = 0
    for fl in flags:
        low = fl.lower()
        if (
            fl.startswith("below_valid_range")
            or fl.startswith("above_valid_range")
            or "inconsisten" in low
        ):
            phys_viol += 1
        else:
            advisories += 1
    return phys_viol, advisories


def _is_expert_available(expert_name: str, fc: ExpertForecast) -> bool:
    if not math.isfinite(fc.point_pred):
        return False
    mods = set(fc.available_modalities)
    if expert_name == "satellite":
        return bool(mods & {"optical_ndsi", "sar_wet_snow", "thermal_lst"})
    if expert_name == "dynamical_seas5":
        return "dynamical_seas5" in mods
    return len(mods) > 0


def _instantiate_expert(name: str, *, gnn_epochs: int, seed: int) -> BaseExpert:
    if name in ("static_gnn", "physics_gnn"):
        return create_expert(name, epochs=gnn_epochs, seed=seed)
    return create_expert(name, seed=seed)


def _compute_fold_extreme_thresholds(
    ds_train: xr.Dataset,
    phys_var: str,
    unit_ids: list[str],
    clim_mean: dict[tuple[str, int], float],
    clim_std: dict[tuple[str, int], float],
) -> tuple[dict[str, float], dict[str, float]]:
    """Compute leak-free 10th/90th percentile anomaly thresholds strictly on ``ds_train``."""
    arr = ds_train[phys_var].sel(unit_id=unit_ids).to_numpy().astype(np.float64)
    months = pd.DatetimeIndex(ds_train.coords["time"].values).month.to_numpy(dtype=np.int32)
    q10_map: dict[str, float] = {}
    q90_map: dict[str, float] = {}

    for u_idx, uid in enumerate(unit_ids):
        anoms: list[float] = []
        for t_idx, m in enumerate(months):
            val = arr[t_idx, u_idx]
            if np.isfinite(val):
                mu = clim_mean[(uid, int(m))]
                sd = clim_std[(uid, int(m))]
                anoms.append((float(val) - mu) / (sd if sd > 1e-6 else 1.0))
        if len(anoms) >= 10:
            q10_map[uid] = float(np.percentile(anoms, 10))
            q90_map[uid] = float(np.percentile(anoms, 90))
        else:
            q10_map[uid] = _DEFAULT_Q10_Z
            q90_map[uid] = _DEFAULT_Q90_Z
    return q10_map, q90_map


def add_rolling_past_expert_errors(
    df: pd.DataFrame,
    expert_names: Sequence[str],
    *,
    window_months: int = 24,
) -> pd.DataFrame:
    """Append leak-free rolling historical expert MAE & RMSE strictly from verified past targets.

    For every row ``i`` at ``issuance_date = t_i``, ONLY past rows ``j`` in the same
    ``(target_variable, lead_months, unit_id)`` group with ``row[j].target_date <= t_i`` are
    eligible. Forecasts issued earlier whose ``target_date > t_i`` are strictly excluded.
    """
    if df.empty:
        return df.copy()
    if window_months < 1:
        raise ValueError(f"window_months must be >= 1, got {window_months}")

    out = df.copy()
    issue_ts_all = pd.to_datetime(out["issuance_date"])
    target_ts_all = pd.to_datetime(out["target_date"])

    n_rows = len(out)
    past_counts = np.zeros(n_rows, dtype=np.int64)
    mae_cols: dict[str, np.ndarray] = {
        exp: np.full(n_rows, np.nan, dtype=np.float64)
        for exp in expert_names
        if f"pred_{exp}" in out.columns
    }
    rmse_cols: dict[str, np.ndarray] = {
        exp: np.full(n_rows, np.nan, dtype=np.float64)
        for exp in expert_names
        if f"pred_{exp}" in out.columns
    }

    obs_all = out["obs_target_anomaly"].to_numpy(dtype=np.float64)
    pred_arrays = {exp: out[f"pred_{exp}"].to_numpy(dtype=np.float64) for exp in mae_cols}

    group_keys = [c for c in ("target_variable", "lead_months", "unit_id") if c in out.columns]
    if group_keys:
        groups = out.groupby(group_keys, sort=False).indices
        group_index_lists = list(groups.values())
    else:
        group_index_lists = [np.arange(n_rows, dtype=np.int64)]

    issue_ns_all = issue_ts_all.to_numpy(dtype="datetime64[ns]").astype(np.int64)
    target_ns_all = target_ts_all.to_numpy(dtype="datetime64[ns]").astype(np.int64)

    for raw_positions in group_index_lists:
        pos = np.asarray(raw_positions, dtype=np.int64)
        # Order group candidates strictly by target_date ascending
        order = np.argsort(target_ns_all[pos], kind="mergesort")
        sorted_pos = pos[order]
        sorted_targets = target_ns_all[sorted_pos]
        sorted_obs = obs_all[sorted_pos]
        sorted_preds = {exp: arr[sorted_pos] for exp, arr in pred_arrays.items()}

        # For each row in group, find strictly verified past rows: target_date <= issuance_date
        cutoffs = np.searchsorted(sorted_targets, issue_ns_all[pos], side="right")
        for row_idx, cutoff in zip(pos, cutoffs, strict=True):
            c_int = int(cutoff)
            if c_int <= 0:
                past_counts[row_idx] = 0
                continue
            start = max(0, c_int - window_months)
            obs_slice = sorted_obs[start:c_int]
            finite_obs = np.isfinite(obs_slice)
            past_counts[row_idx] = int(np.sum(finite_obs))
            if past_counts[row_idx] == 0:
                continue

            for exp, pred_sorted in sorted_preds.items():
                p_slice = pred_sorted[start:c_int]
                valid = finite_obs & np.isfinite(p_slice)
                if bool(np.any(valid)):
                    err = p_slice[valid] - obs_slice[valid]
                    mae_cols[exp][row_idx] = float(np.mean(np.abs(err)))
                    rmse_cols[exp][row_idx] = float(np.sqrt(np.mean(err * err)))

    out["past_verified_count"] = past_counts
    for exp in mae_cols:
        out[f"rolling_mae_{exp}"] = mae_cols[exp]
        out[f"rolling_rmse_{exp}"] = rmse_cols[exp]
    return out


def _log_to_mlflow(
    cfg: HindcastRunConfig,
    metrics_df: pd.DataFrame,
    oof_path: Path,
    blind_path: Path,
    metrics_path: Path,
) -> str:
    """Log parameters, metrics, and Parquet/CSV artifacts to a local SQLite MLflow store."""
    import mlflow

    mlruns_dir = Path(cfg.mlflow_tracking_dir)
    mlruns_dir.mkdir(parents=True, exist_ok=True)
    db_path = (mlruns_dir / "mlflow.db").resolve()
    artifact_dir = (mlruns_dir / "artifacts").resolve()
    artifact_dir.mkdir(parents=True, exist_ok=True)

    mlflow.set_tracking_uri(f"sqlite:///{db_path}")
    exp_name = "geoharvest_ai_hindcast"
    client = mlflow.tracking.MlflowClient()
    if client.get_experiment_by_name(exp_name) is None:
        client.create_experiment(exp_name, artifact_location=artifact_dir.as_uri())
    mlflow.set_experiment(exp_name)

    with mlflow.start_run(run_name=f"hindcast_seed{cfg.seed}") as run:
        mlflow.log_params(
            {
                "burn_in_end": cfg.split.burn_in_end.isoformat(),
                "oof_start": cfg.split.oof_start.isoformat(),
                "oof_end": cfg.split.oof_end.isoformat(),
                "blind_start": cfg.split.blind_start.isoformat(),
                "blind_end": cfg.split.blind_end.isoformat(),
                "refit_stride_months": cfg.split.refit_stride_months,
                "target_variables": ",".join(cfg.target_variables),
                "lead_months": ",".join(str(x) for x in cfg.lead_months),
                "experts": ",".join(cfg.experts),
                "use_causal_discovery": cfg.use_causal_discovery,
                "gnn_epochs": cfg.gnn_epochs,
                "seed": cfg.seed,
            }
        )
        if not metrics_df.empty:
            for _, row in metrics_df.iterrows():
                prefix = (
                    f"{row['split']}.{row['target_variable']}."
                    f"L{int(row['lead_months'])}.{row['expert']}"
                )
                for metric_key in ("rmse", "mae", "acc", "crps", "calibration_ratio"):
                    val = float(row[metric_key])
                    if math.isfinite(val):
                        mlflow.log_metric(f"{prefix}.{metric_key}", val)

        mlflow.log_artifact(str(oof_path))
        mlflow.log_artifact(str(blind_path))
        mlflow.log_artifact(str(metrics_path))
        return str(run.info.run_id)


def run_rolling_hindcast(
    cube_path: Path | str,
    config: HindcastRunConfig,
    *,
    enable_mlflow: bool = False,
    sources: Sequence[DataSourceConfig] | None = None,
    on_fold: Callable[[pd.DataFrame, dict[str, str]], None] | None = None,
    splits_to_run: Sequence[SplitName] = ("oof", "blind_test"),
) -> HindcastRunResult:
    """Execute the full leak-free expanding-window rolling-origin hindcast pipeline."""
    cube_path_obj = Path(cube_path)
    out_dir = Path(config.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    active_splits = set(splits_to_run)

    with open_cube_zarr_v3(cube_path_obj) as raw:
        if active_splits == {"oof"}:
            raw = raw.sel(time=slice("1981-01-01", config.split.oof_end.isoformat()))
        ds = raw.load()
    kg = PhysicalKnowledgeGraph.from_yaml(config.ontology_path)
    data_sources = (
        list(sources)
        if sources is not None
        else _load_data_sources(config.data_sources_path, config.ontology_path)
    )

    cube_times = pd.DatetimeIndex(ds.coords["time"].values)
    time_to_idx = {ts: idx for idx, ts in enumerate(cube_times)}
    unit_ids = [str(u) for u in ds.coords["unit_id"].values]
    unit_meta = BaseExpert._extract_unit_metadata(ds)
    spatial_units = _extract_spatial_units(ds)

    # Caches keyed strictly by temporal cutoff so fold-local artifacts are reused across
    # target_variables and lead_months without ever crossing future timestamps.
    causal_cache: dict[date, CausalDiscoveryArtifact | None] = {}
    fold_qc_cache: dict[date, _FoldSensorQCEvaluator] = {}
    fold_qc_batch_cache: dict[
        tuple[date, tuple[date, ...]],
        dict[date, tuple[dict[str, float], set[str]]],
    ] = {}
    per_month_qc_cache: dict[date, tuple[dict[str, float], set[str]]] = {}
    qc_neuron = SensorQCNeuron(random_state=config.seed)

    def _get_causal_for_cutoff(fit_end: date) -> CausalDiscoveryArtifact | None:
        if not config.use_causal_discovery:
            return None
        if fit_end not in causal_cache:
            causal_cache[fit_end] = run_regime_causal_discovery(
                ds,
                kg,
                train_end_date=fit_end,
                target_vars=("snow_cover_pct", "lst_c"),
                tau_max=3,
                pc_alpha=0.05,
                alpha_level=0.05,
            )
        return causal_cache[fit_end]

    def _get_qc_scores_for_fold(
        fold: RollingOriginFold,
        lead_months: int,
    ) -> dict[date, tuple[dict[str, float], set[str]]]:
        if config.sensor_qc_mode == "per_month":
            out_map: dict[date, tuple[dict[str, float], set[str]]] = {}
            for issue_dt in fold.issuance_dates:
                if issue_dt not in per_month_qc_cache:
                    tgt_dt = (pd.Timestamp(issue_dt) + pd.DateOffset(months=lead_months)).date()
                    qc_out = qc_neuron.run(
                        NeuronInput(
                            request_id=f"{fold.fold_id}_{issue_dt.isoformat()}",
                            spatial_units=spatial_units,
                            issuance_date=issue_dt,
                            target_date=tgt_dt,
                            lead_months=lead_months,
                            cube_path=str(cube_path_obj),
                        )
                    )
                    per_month_qc_cache[issue_dt] = (
                        dict(qc_out.quality_score_by_unit),
                        set(qc_out.flagged_units),
                    )
                out_map[issue_dt] = per_month_qc_cache[issue_dt]
            return out_map

        batch_key = (fold.fit_end_date, fold.issuance_dates)
        if batch_key not in fold_qc_batch_cache:
            if fold.fit_end_date not in fold_qc_cache:
                ds_qc_train = ds.sel(time=slice(None, pd.Timestamp(fold.fit_end_date)))
                fold_qc_cache[fold.fit_end_date] = _FoldSensorQCEvaluator(
                    ds_qc_train, random_state=config.seed
                )
            issue_timestamps = [pd.Timestamp(d) for d in fold.issuance_dates]
            ds_issuances = ds.sel(time=issue_timestamps)
            batch_res = fold_qc_cache[fold.fit_end_date].evaluate_batch(ds_issuances)
            fold_qc_batch_cache[batch_key] = dict(zip(fold.issuance_dates, batch_res, strict=True))
        return fold_qc_batch_cache[batch_key]

    records: list[dict[str, Any]] = []
    total_folds_executed = 0

    for lead_months in config.lead_months:
        folds = [
            f
            for f in generate_rolling_folds(cube_times, config.split, lead_months=lead_months)
            if f.split in active_splits
        ]
        for target_var in config.target_variables:
            phys_var = TARGET_TO_PHYSICAL[target_var]

            for fold in folds:
                fold_start = len(records)
                availability: list[tuple[bool, bool, bool]] = []
                total_folds_executed += 1
                fit_end_ts = pd.Timestamp(fold.fit_end_date)
                train_dates = cube_times[cube_times <= fit_end_ts]

                # Hard anti-leakage verification before fitting any component on this fold
                first_issue_ts = pd.Timestamp(fold.issuance_dates[0])
                first_target_ts = first_issue_ts + pd.DateOffset(months=lead_months)
                assert_no_temporal_leakage(
                    train_dates, first_issue_ts, first_target_ts, lead_months
                )

                ds_train_fold = ds.sel(time=slice(None, fit_end_ts))
                clim_mean, clim_std = BaseExpert._fit_monthly_climatology(
                    ds_train_fold, phys_var, unit_ids
                )
                q10_map, q90_map = _compute_fold_extreme_thresholds(
                    ds_train_fold, phys_var, unit_ids, clim_mean, clim_std
                )
                causal_art = _get_causal_for_cutoff(fold.fit_end_date)

                fitted_experts: dict[str, BaseExpert] = {}
                for exp_name in config.experts:
                    expert = _instantiate_expert(
                        exp_name, gnn_epochs=config.gnn_epochs, seed=config.seed
                    )
                    expert.fit(
                        ds_train_fold,
                        target_var=target_var,
                        lead_months=lead_months,
                        fit_end_date=fold.fit_end_date,
                        causal_artifact=causal_art,
                        kg=kg,
                        data_sources=data_sources,
                    )
                    fitted_experts[exp_name] = expert

                fold_qc_map = _get_qc_scores_for_fold(fold, lead_months)

                for issue_dt in fold.issuance_dates:
                    issue_ts = pd.Timestamp(issue_dt)
                    target_ts = issue_ts + pd.DateOffset(months=lead_months)
                    target_dt = target_ts.date()
                    assert_no_temporal_leakage(train_dates, issue_ts, target_ts, lead_months)

                    # STRICT ANTI-LEAKAGE: issuance-time features and expert predict() receive
                    # ONLY timestamps <= issue_dt (compact 6-month lookback window covers all
                    # expert lags 0..2 with identical outputs and avoids re-standardizing 40+ yrs).
                    issue_idx = time_to_idx[issue_ts]
                    target_idx = time_to_idx[target_ts]
                    ds_pred_window = ds.isel(time=slice(max(0, issue_idx - 5), issue_idx + 1))
                    issue_slice = ds.isel(time=issue_idx)

                    qc_scores, qc_flagged = fold_qc_map[issue_dt]
                    _, pre_launch_vars = resolve_source_availability(issue_dt, data_sources)

                    # Run all experts strictly at issuance_date
                    preds_by_expert: dict[str, dict[str, ExpertForecast]] = {}
                    for exp_name, expert in fitted_experts.items():
                        fcs = expert.predict(
                            ds_pred_window,
                            issuance_date=issue_dt,
                            lead_months=lead_months,
                            kg=kg,
                            data_sources=data_sources,
                        )
                        preds_by_expert[exp_name] = {fc.unit_id: fc for fc in fcs}

                    # Evaluation-only target slice (recorded strictly under obs_* columns)
                    target_slice = ds.isel(time=target_idx)
                    tgt_month = int(target_dt.month)
                    tgt_season = month_to_season(tgt_month)

                    cf_arr = issue_slice["cloud_fraction"].to_numpy().astype(np.float64)
                    ndsi_arr = issue_slice["ndsi"].to_numpy().astype(np.float64)
                    sar_arr = issue_slice["sar_wet_snow"].to_numpy().astype(np.float64)
                    lst_arr = issue_slice["lst_c"].to_numpy().astype(np.float64)
                    seas5_arr = issue_slice["seas5_snow_anom"].to_numpy().astype(np.float64)
                    wd_arr = issue_slice["wd_index"].to_numpy().astype(np.float64)
                    solar_arr = issue_slice["solar_rad_wm2"].to_numpy().astype(np.float64)
                    obs_raw_arr = target_slice[phys_var].to_numpy().astype(np.float64)

                    for u_pos, uid in enumerate(unit_ids):
                        umeta = unit_meta[uid]
                        cf_raw = float(cf_arr[u_pos])
                        cloud_frac = (
                            float(np.clip(cf_raw, 0.0, 1.0)) if math.isfinite(cf_raw) else 1.0
                        )
                        ndsi_raw = float(ndsi_arr[u_pos])
                        sar_raw = float(sar_arr[u_pos])
                        lst_raw = float(lst_arr[u_pos])
                        seas5_raw = float(seas5_arr[u_pos])
                        wd_raw = float(wd_arr[u_pos])
                        solar_raw = float(solar_arr[u_pos])

                        optical_avail = (
                            ("ndsi" not in pre_launch_vars)
                            and math.isfinite(ndsi_raw)
                            and cloud_frac <= 0.8
                        )
                        sar_avail = ("sar_wet_snow" not in pre_launch_vars) and math.isfinite(
                            sar_raw
                        )
                        lst_avail = ("lst_c" not in pre_launch_vars) and math.isfinite(lst_raw)
                        seas5_avail = ("seas5_snow_anom" not in pre_launch_vars) and math.isfinite(
                            seas5_raw
                        )
                        wd_avail = ("wd_index" not in pre_launch_vars) and math.isfinite(wd_raw)
                        solar_avail = ("solar_rad_wm2" not in pre_launch_vars) and math.isfinite(
                            solar_raw
                        )

                        missing_mod_count = sum(
                            1
                            for avail in (
                                optical_avail,
                                sar_avail,
                                lst_avail,
                                seas5_avail,
                                wd_avail,
                                solar_avail,
                            )
                            if not avail
                        )

                        obs_raw = float(obs_raw_arr[u_pos])
                        c_mu = clim_mean[(uid, tgt_month)]
                        c_sd = clim_std[(uid, tgt_month)]
                        obs_anom = (
                            (obs_raw - c_mu) / (c_sd if c_sd > 1e-6 else 1.0)
                            if math.isfinite(obs_raw)
                            else float("nan")
                        )

                        row: dict[str, Any] = {
                            "fold_id": fold.fold_id,
                            "split": fold.split,
                            "fit_end_date": pd.Timestamp(fold.fit_end_date),
                            "target_variable": target_var,
                            "issuance_date": issue_ts,
                            "target_date": target_ts,
                            "lead_months": int(lead_months),
                            "unit_id": uid,
                            "subregion": str(umeta["subregion"]),
                            "elev_mid_m": float(umeta["elev_mid_km"]) * 1000.0,
                            "season": tgt_season,
                            "target_month": tgt_month,
                            "cloud_fraction_at_issue": cloud_frac,
                            "optical_available_at_issue": bool(optical_avail),
                            "sar_available_at_issue": bool(sar_avail),
                            "missing_modality_count": int(missing_mod_count),
                            "sensor_qc_score_at_issue": float(qc_scores.get(uid, 1.0)),
                            "sensor_qc_flagged_at_issue": bool(uid in qc_flagged),
                        }

                        for exp_name in config.experts:
                            fc = preds_by_expert[exp_name][uid]
                            p_viol, adv_cnt = _split_flag_counts(fc.physics_flags)
                            row[f"pred_{exp_name}"] = float(fc.point_pred)
                            row[f"std_{exp_name}"] = float(fc.pred_std)
                            row[f"available_{exp_name}"] = _is_expert_available(exp_name, fc)
                            row[f"phys_viol_count_{exp_name}"] = int(p_viol)
                            row[f"advisory_count_{exp_name}"] = int(adv_cnt)

                        # Evaluation-only ground truth under strict obs_* prefix
                        row["obs_target_anomaly"] = float(obs_anom)
                        row["obs_raw_value"] = float(obs_raw)
                        row["obs_clim_mean"] = float(c_mu)
                        row["obs_clim_std"] = float(c_sd)
                        row["obs_q10_threshold"] = float(q10_map[uid])
                        row["obs_q90_threshold"] = float(q90_map[uid])
                        records.append(row)
                        if on_fold is not None:
                            availability.append((lst_avail, solar_avail, wd_avail))

                if on_fold is not None:
                    # Report only after forecasts are finalized. Observers receive copies.
                    methods = {}
                    for key, fitted in fitted_experts.items():
                        estimator = next(
                            (
                                getattr(fitted, attr)
                                for attr in ("_model", "_residual_model", "_mean_model")
                                if getattr(fitted, attr, None) is not None
                            ),
                            fitted,
                        )
                        methods[key] = type(estimator).__name__
                    if availability:
                        telemetry = pd.DataFrame(records[fold_start:])
                        telemetry[["lst_available", "solar_available", "wd_available"]] = (
                            availability
                        )
                        on_fold(telemetry, methods)

    full_df = pd.DataFrame(records)
    full_df = add_rolling_past_expert_errors(
        full_df,
        config.experts,
        window_months=config.rolling_error_window_months,
    )

    oof_df = full_df[full_df["split"] == "oof"].reset_index(drop=True)
    blind_df = full_df[full_df["split"] == "blind_test"].reset_index(drop=True)

    oof_path = out_dir / "oof_hindcasts.parquet"
    blind_path = out_dir / "blind_test_hindcasts.parquet"
    oof_df.to_parquet(oof_path, index=False)
    blind_df.to_parquet(blind_path, index=False)

    metrics_df = compute_stratified_metrics(
        full_df,
        config.experts,
        group_by=("split", "target_variable", "lead_months"),
    )
    metrics_path = out_dir / "metrics_e01_e04_and_experts.csv"
    metrics_df.to_csv(metrics_path, index=False)

    mlflow_run_id: str | None = None
    if enable_mlflow:
        mlflow_run_id = _log_to_mlflow(config, metrics_df, oof_path, blind_path, metrics_path)

    return HindcastRunResult(
        oof_path=oof_path,
        blind_test_path=blind_path,
        metrics_path=metrics_path,
        oof_rows=len(oof_df),
        blind_rows=len(blind_df),
        n_folds=total_folds_executed,
        experts=config.experts,
        mlflow_run_id=mlflow_run_id,
    )


def main(argv: list[str] | None = None) -> int:
    """CLI entry point: ``python -m geoharvest_ai.hindcast.runner``."""
    parser = argparse.ArgumentParser(
        description="GeoHarvest AI Phase 4 Expanding-Window Rolling-Origin Hindcast Runner"
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=Path("configs/hindcast_default.yaml"),
        help="Path to hindcast YAML configuration.",
    )
    parser.add_argument(
        "--cube-path",
        type=Path,
        default=None,
        help="Path to Zarr v3 cube (if omitted, generates synthetic Ladakh cube in output_dir).",
    )
    parser.add_argument(
        "--mlflow",
        action="store_true",
        help="Enable local MLflow SQLite tracking inside mlruns/.",
    )
    args = parser.parse_args(argv)

    cfg = HindcastRunConfig.from_yaml(args.config)
    if args.cube_path is None:
        cube_path = Path(cfg.output_dir) / "synthetic_ladakh_cube.zarr"
        generate_synthetic_ladakh_cube(
            cube_path, start="1981-01-01", end="2025-12-01", seed=cfg.seed
        )
    else:
        cube_path = args.cube_path

    result = run_rolling_hindcast(cube_path, cfg, enable_mlflow=args.mlflow)
    print(
        f"Hindcast complete: oof_rows={result.oof_rows} | blind_rows={result.blind_rows} | "
        f"folds={result.n_folds} | oof={result.oof_path} | blind={result.blind_test_path} | "
        f"metrics={result.metrics_path}"
    )
    if result.mlflow_run_id:
        print(f"MLflow run_id={result.mlflow_run_id}")
    return 0


if __name__ == "__main__":
    sys.exit(main())


__all__ = [
    "HindcastRunConfig",
    "HindcastRunResult",
    "SensorQCMode",
    "add_rolling_past_expert_errors",
    "run_rolling_hindcast",
]
