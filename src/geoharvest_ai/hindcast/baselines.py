"""Tabular ablation benchmark experts E01 (Random Forest) and E02 (XGBoost)."""

from __future__ import annotations

import math
from collections.abc import Sequence
from datetime import date

import numpy as np
import xarray as xr
from sklearn.ensemble import RandomForestRegressor
from xgboost import XGBRegressor

from geoharvest_ai.causal.pcmci_runner import CausalDiscoveryArtifact
from geoharvest_ai.contracts.schemas import ExpertForecast, TargetVariable
from geoharvest_ai.experts.base import (
    MIN_PRED_STD,
    BaseExpert,
    resolve_source_availability,
)
from geoharvest_ai.experts.registry import register_expert
from geoharvest_ai.knowledge.ontology import PhysicalKnowledgeGraph
from geoharvest_ai.ops.schemas import DataSourceConfig

_BASELINE_VARS: tuple[str, ...] = (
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
_LAGS: tuple[int, ...] = (0, 1, 2)


class _PooledTabularBaselineExpert(BaseExpert):
    """Shared anti-leakage lagged multi-variable tabular feature builder for E01 & E02."""

    required_variables = _BASELINE_VARS

    def _build_feature_row(
        self,
        feat_anoms: dict[str, np.ndarray],
        t_idx: int,
        u_idx: int,
        subregion: str,
        elev_mid_km: float,
        target_month: int,
    ) -> list[float]:
        sin_m, cos_m = self._month_sin_cos(target_month)
        row: list[float] = [elev_mid_km, sin_m, cos_m]
        row.extend(self._subregion_onehot(subregion))
        for var_name in _BASELINE_VARS:
            arr = feat_anoms[var_name]
            for lag in _LAGS:
                row.append(self._lag_value(arr, t_idx, u_idx, lag))
        return row

    def _assemble_training_matrix(
        self,
        ds_train: xr.Dataset,
        *,
        target_var: TargetVariable,
        lead_months: int,
        fit_end_date: date | str,
    ) -> tuple[np.ndarray, np.ndarray, list[tuple[str, int]]]:
        prep = self._prepare_training_data(
            ds_train,
            target_var=target_var,
            lead_months=lead_months,
            fit_end_date=fit_end_date,
            feature_vars=_BASELINE_VARS,
        )
        x_rows: list[list[float]] = []
        y_vals: list[float] = []
        sub_months: list[tuple[str, int]] = []

        for t_src, t_tgt in prep.supervised_pairs:
            tgt_month = int(prep.times[t_tgt].month)
            for u_idx, uid in enumerate(prep.unit_ids):
                y_val = float(prep.target_anom[t_tgt, u_idx])
                if not math.isfinite(y_val):
                    continue
                umeta = prep.unit_meta[uid]
                x_rows.append(
                    self._build_feature_row(
                        prep.feature_anoms,
                        t_src,
                        u_idx,
                        str(umeta["subregion"]),
                        float(umeta["elev_mid_km"]),
                        tgt_month,
                    )
                )
                y_vals.append(y_val)
                sub_months.append((str(umeta["subregion"]), tgt_month))

        return (
            np.asarray(x_rows, dtype=np.float64),
            np.asarray(y_vals, dtype=np.float64),
            sub_months,
        )

    def _prepare_predict_matrix(
        self,
        ds_hist: xr.Dataset,
        issue_idx: int,
        resolved_date: date,
        target_date: date,
        resolved_units: list[str],
        data_sources: Sequence[DataSourceConfig] | None,
    ) -> tuple[np.ndarray, list[str], list[list[str]], list[list[str]]]:
        _, pre_launch_vars = resolve_source_availability(resolved_date, data_sources)
        feat_anoms = {
            v: (
                np.zeros((ds_hist.sizes["time"], len(resolved_units)), dtype=np.float64)
                if v in pre_launch_vars
                else self._standardize_variable_using_fitted_clim(ds_hist, v, resolved_units)
            )
            for v in _BASELINE_VARS
        }
        unit_meta_ctx = self._extract_unit_metadata(ds_hist)
        base_flags = [f"source_pre_launch:{v}" for v in _BASELINE_VARS if v in pre_launch_vars]

        x_rows: list[list[float]] = []
        subregions: list[str] = []
        per_unit_modalities: list[list[str]] = []
        per_unit_flags: list[list[str]] = []

        for u_pos, uid in enumerate(resolved_units):
            umeta = unit_meta_ctx[uid]
            sub = str(umeta["subregion"])
            subregions.append(sub)
            x_rows.append(
                self._build_feature_row(
                    feat_anoms,
                    issue_idx,
                    u_pos,
                    sub,
                    float(umeta["elev_mid_km"]),
                    target_date.month,
                )
            )
            modalities = ["terrain_dem"]
            flags = list(base_flags)
            if any(
                (v not in pre_launch_vars)
                and math.isfinite(float(feat_anoms[v][issue_idx, u_pos]))
                for v in ("air_temp_c", "precip_mm", "solar_rad_wm2", "wind_ms", "rh_pct")
            ):
                modalities.append("era5_multimodal")
            if any(
                (v not in pre_launch_vars)
                and math.isfinite(float(feat_anoms[v][issue_idx, u_pos]))
                for v in ("wd_index", "nao_index", "enso_index")
            ):
                modalities.append("synoptic_teleconnections")
            per_unit_modalities.append(modalities)
            per_unit_flags.append(flags)

        return (
            np.asarray(x_rows, dtype=np.float64),
            subregions,
            per_unit_modalities,
            per_unit_flags,
        )


@register_expert
class RandomForestBaselineExpert(_PooledTabularBaselineExpert):
    """Experiment E01: Pooled lagged-feature Random Forest baseline."""

    name = "rf_baseline"
    pathway_type = "baseline_rf"

    def __init__(
        self,
        *,
        n_estimators: int = 80,
        max_depth: int = 8,
        min_samples_leaf: int = 5,
        n_jobs: int = -1,
        seed: int = 42,
    ) -> None:
        super().__init__(seed=seed)
        self._n_estimators = int(n_estimators)
        self._max_depth = int(max_depth)
        self._min_samples_leaf = int(min_samples_leaf)
        self._n_jobs = int(n_jobs)
        self._model: RandomForestRegressor | None = None
        self._resid_floor: float = MIN_PRED_STD
        self._spread_scale: float = 1.0

    def fit(
        self,
        ds_train: xr.Dataset,
        *,
        target_var: TargetVariable,
        lead_months: int,
        fit_end_date: date | str,
        causal_artifact: CausalDiscoveryArtifact | None = None,
        kg: PhysicalKnowledgeGraph | None = None,
        data_sources: Sequence[DataSourceConfig] | None = None,
    ) -> RandomForestBaselineExpert:
        """Fit E01 Random Forest strictly on timestamps ``<= fit_end_date``."""
        _ = (causal_artifact, kg, data_sources)
        x_mat, y_vec, _ = self._assemble_training_matrix(
            ds_train,
            target_var=target_var,
            lead_months=lead_months,
            fit_end_date=fit_end_date,
        )
        model = RandomForestRegressor(
            n_estimators=self._n_estimators,
            max_depth=self._max_depth,
            min_samples_leaf=self._min_samples_leaf,
            random_state=self._seed,
            n_jobs=self._n_jobs,
        )
        model.fit(x_mat, y_vec)
        self._model = model

        x_f32 = np.ascontiguousarray(x_mat, dtype=np.float32)
        tree_preds = np.asarray(
            [est.tree_.predict(x_f32).ravel() for est in model.estimators_],
            dtype=np.float64,
        )
        mean_pred = np.mean(tree_preds, axis=0)
        tree_std = np.std(tree_preds, axis=0)
        resids = y_vec - mean_pred
        global_resid_std = float(np.std(resids, ddof=1)) if len(resids) > 1 else 0.75
        mean_tree_std = float(np.mean(tree_std)) if len(tree_std) > 0 else 0.5

        self._resid_floor = max(MIN_PRED_STD, 0.35 * global_resid_std)
        raw_scale = global_resid_std / max(mean_tree_std, 1e-3)
        self._spread_scale = float(np.clip(raw_scale, 0.5, 2.5))
        self._is_fitted = True
        return self

    def predict(
        self,
        ds_context: xr.Dataset,
        *,
        issuance_date: date | str,
        lead_months: int,
        unit_ids: Sequence[str] | None = None,
        kg: PhysicalKnowledgeGraph | None = None,
        data_sources: Sequence[DataSourceConfig] | None = None,
    ) -> list[ExpertForecast]:
        """Emit stateless E01 Random Forest forecasts strictly from ``time <= issuance_date``."""
        ds_hist, issue_idx, resolved_date, target_date, resolved_units = (
            self._slice_prediction_context(
                ds_context,
                issuance_date=issuance_date,
                lead_months=lead_months,
                unit_ids=unit_ids,
            )
        )
        assert self._model is not None

        x_mat, _, per_unit_modalities, per_unit_flags = self._prepare_predict_matrix(
            ds_hist, issue_idx, resolved_date, target_date, resolved_units, data_sources
        )
        x_f32 = np.ascontiguousarray(x_mat, dtype=np.float32)
        tree_preds = np.asarray(
            [est.tree_.predict(x_f32).ravel() for est in self._model.estimators_],
            dtype=np.float64,
        )
        preds = np.mean(tree_preds, axis=0)
        tree_stds = np.std(tree_preds, axis=0)

        forecasts: list[ExpertForecast] = []
        for u_pos, uid in enumerate(resolved_units):
            calibrated_std = max(
                MIN_PRED_STD,
                self._resid_floor,
                self._spread_scale * float(tree_stds[u_pos]),
            )
            forecasts.append(
                self._build_forecast(
                    issuance_date=resolved_date,
                    target_date=target_date,
                    lead_months=lead_months,
                    unit_id=uid,
                    point_pred=float(preds[u_pos]),
                    pred_std=calibrated_std,
                    available_modalities=per_unit_modalities[u_pos],
                    kg=kg,
                    extra_flags=per_unit_flags[u_pos],
                )
            )
        return forecasts


@register_expert
class XGBoostBaselineExpert(_PooledTabularBaselineExpert):
    """Experiment E02: Pooled lagged-feature XGBoost baseline."""

    name = "xgb_baseline"
    pathway_type = "baseline_xgb"

    def __init__(
        self,
        *,
        n_estimators: int = 80,
        max_depth: int = 4,
        learning_rate: float = 0.06,
        subsample: float = 0.85,
        colsample_bytree: float = 0.85,
        reg_lambda: float = 2.0,
        n_jobs: int = 4,
        seed: int = 42,
    ) -> None:
        super().__init__(seed=seed)
        self._n_estimators = int(n_estimators)
        self._max_depth = int(max_depth)
        self._learning_rate = float(learning_rate)
        self._subsample = float(subsample)
        self._colsample_bytree = float(colsample_bytree)
        self._reg_lambda = float(reg_lambda)
        self._n_jobs = int(n_jobs)
        self._model: XGBRegressor | None = None
        self._std_by_sub_month: dict[tuple[str, int], float] = {}
        self._global_std: float = 0.75

    def fit(
        self,
        ds_train: xr.Dataset,
        *,
        target_var: TargetVariable,
        lead_months: int,
        fit_end_date: date | str,
        causal_artifact: CausalDiscoveryArtifact | None = None,
        kg: PhysicalKnowledgeGraph | None = None,
        data_sources: Sequence[DataSourceConfig] | None = None,
    ) -> XGBoostBaselineExpert:
        """Fit E02 XGBoost strictly on timestamps ``<= fit_end_date``."""
        _ = (causal_artifact, kg, data_sources)
        x_mat, y_vec, sub_months = self._assemble_training_matrix(
            ds_train,
            target_var=target_var,
            lead_months=lead_months,
            fit_end_date=fit_end_date,
        )
        model = XGBRegressor(
            n_estimators=self._n_estimators,
            max_depth=self._max_depth,
            learning_rate=self._learning_rate,
            subsample=self._subsample,
            colsample_bytree=self._colsample_bytree,
            reg_lambda=self._reg_lambda,
            random_state=self._seed,
            n_jobs=self._n_jobs,
            verbosity=0,
        )
        model.fit(x_mat, y_vec)
        self._model = model

        preds = np.asarray(model.predict(x_mat), dtype=np.float64)
        resids = y_vec - preds
        global_std = float(np.std(resids, ddof=1)) if len(resids) > 1 else 0.75
        self._global_std = max(MIN_PRED_STD, global_std)

        buckets: dict[tuple[str, int], list[float]] = {}
        for key, err in zip(sub_months, resids, strict=True):
            buckets.setdefault(key, []).append(float(err))
        self._std_by_sub_month = {
            key: max(MIN_PRED_STD, float(np.std(vals, ddof=1)))
            if len(vals) >= 4
            else self._global_std
            for key, vals in buckets.items()
        }
        self._is_fitted = True
        return self

    def predict(
        self,
        ds_context: xr.Dataset,
        *,
        issuance_date: date | str,
        lead_months: int,
        unit_ids: Sequence[str] | None = None,
        kg: PhysicalKnowledgeGraph | None = None,
        data_sources: Sequence[DataSourceConfig] | None = None,
    ) -> list[ExpertForecast]:
        """Emit stateless E02 XGBoost forecasts strictly from ``time <= issuance_date``."""
        ds_hist, issue_idx, resolved_date, target_date, resolved_units = (
            self._slice_prediction_context(
                ds_context,
                issuance_date=issuance_date,
                lead_months=lead_months,
                unit_ids=unit_ids,
            )
        )
        assert self._model is not None

        x_mat, subregions, per_unit_modalities, per_unit_flags = self._prepare_predict_matrix(
            ds_hist, issue_idx, resolved_date, target_date, resolved_units, data_sources
        )
        preds = np.asarray(self._model.predict(x_mat), dtype=np.float64)

        forecasts: list[ExpertForecast] = []
        for u_pos, uid in enumerate(resolved_units):
            sub = subregions[u_pos]
            pred_std = self._std_by_sub_month.get((sub, target_date.month), self._global_std)
            forecasts.append(
                self._build_forecast(
                    issuance_date=resolved_date,
                    target_date=target_date,
                    lead_months=lead_months,
                    unit_id=uid,
                    point_pred=float(preds[u_pos]),
                    pred_std=pred_std,
                    available_modalities=per_unit_modalities[u_pos],
                    kg=kg,
                    extra_flags=per_unit_flags[u_pos],
                )
            )
        return forecasts


__all__ = [
    "RandomForestBaselineExpert",
    "XGBoostBaselineExpert",
]
