"""Pathway 1: Expanding-window climatology & damped AR(1) anomaly persistence expert."""

from __future__ import annotations

import math
from collections.abc import Sequence
from datetime import date

import numpy as np
import xarray as xr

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


@register_expert
class ClimatologyPersistenceExpert(BaseExpert):
    """Damped AR(1) seasonal anomaly persistence baseline fit strictly on ``t <= fit_end_date``."""

    name = "climatology"
    pathway_type = "climatology"
    required_variables = ("snow_cover_pct", "lst_c")

    def __init__(self, *, ridge_shrinkage: float = 1.0, seed: int = 42) -> None:
        super().__init__(seed=seed)
        self._ridge_shrinkage = float(ridge_shrinkage)
        self._unit_ar_params: dict[str, tuple[float, float]] = {}
        self._global_ar_params: tuple[float, float] = (0.0, 0.0)
        self._residual_std_by_sub_month: dict[tuple[str, int], float] = {}
        self._global_residual_std: float = 1.0

    @staticmethod
    def _fit_damped_ar1(x: np.ndarray, y: np.ndarray, ridge: float) -> tuple[float, float]:
        mask = np.isfinite(x) & np.isfinite(y)
        if int(np.sum(mask)) < 4:
            return 0.0, 0.0
        xm = x[mask]
        ym = y[mask]
        x_mean = float(np.mean(xm))
        y_mean = float(np.mean(ym))
        xc = xm - x_mean
        yc = ym - y_mean
        denom = float(np.sum(xc * xc)) + ridge
        phi = float(np.clip(np.sum(xc * yc) / max(denom, 1e-8), -0.95, 0.95))
        intercept = y_mean - phi * x_mean
        return intercept, phi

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
    ) -> ClimatologyPersistenceExpert:
        """Fit per-unit damped AR(1) anomaly persistence strictly on ``time <= fit_end_date``."""
        _ = (causal_artifact, kg, data_sources)
        prep = self._prepare_training_data(
            ds_train,
            target_var=target_var,
            lead_months=lead_months,
            fit_end_date=fit_end_date,
            feature_vars=(),
        )

        src_indices = np.asarray([p[0] for p in prep.supervised_pairs], dtype=np.int64)
        tgt_indices = np.asarray([p[1] for p in prep.supervised_pairs], dtype=np.int64)
        tgt_months = prep.times[tgt_indices].month.to_numpy(dtype=np.int32)

        all_x = prep.target_anom[src_indices, :].ravel()
        all_y = prep.target_anom[tgt_indices, :].ravel()
        self._global_ar_params = self._fit_damped_ar1(all_x, all_y, self._ridge_shrinkage)

        unit_params: dict[str, tuple[float, float]] = {}
        resid_buckets: dict[tuple[str, int], list[float]] = {}
        all_resids: list[float] = []

        for u_idx, uid in enumerate(prep.unit_ids):
            xu = prep.target_anom[src_indices, u_idx]
            yu = prep.target_anom[tgt_indices, u_idx]
            intercept, phi = self._fit_damped_ar1(xu, yu, self._ridge_shrinkage)
            unit_params[uid] = (intercept, phi)

            sub = str(prep.unit_meta[uid]["subregion"])
            preds = intercept + phi * np.where(np.isfinite(xu), xu, 0.0)
            for k in range(len(yu)):
                if np.isfinite(yu[k]):
                    r = float(yu[k] - preds[k])
                    all_resids.append(r)
                    resid_buckets.setdefault((sub, int(tgt_months[k])), []).append(r)

        self._unit_ar_params = unit_params
        global_std = float(np.std(all_resids, ddof=1)) if len(all_resids) > 1 else 1.0
        self._global_residual_std = max(MIN_PRED_STD, global_std)
        self._residual_std_by_sub_month = {
            key: max(MIN_PRED_STD, float(np.std(vals, ddof=1)))
            if len(vals) >= 4
            else self._global_residual_std
            for key, vals in resid_buckets.items()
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
        """Emit stateless damped-persistence forecasts strictly from ``time <= issuance_date``."""
        ds_hist, issue_idx, resolved_date, target_date, resolved_units = (
            self._slice_prediction_context(
                ds_context,
                issuance_date=issuance_date,
                lead_months=lead_months,
                unit_ids=unit_ids,
            )
        )
        _, pre_launch_vars = resolve_source_availability(resolved_date, data_sources)
        target_pre_launch = self._target_phys_var in pre_launch_vars

        target_anom_hist = self._standardize_variable_using_fitted_clim(
            ds_hist, self._target_phys_var, resolved_units
        )
        unit_meta_ctx = self._extract_unit_metadata(ds_hist)

        forecasts: list[ExpertForecast] = []
        for u_pos, uid in enumerate(resolved_units):
            intercept, phi = self._unit_ar_params.get(uid, self._global_ar_params)
            cur_anom = float(target_anom_hist[issue_idx, u_pos])
            sub = str(unit_meta_ctx[uid]["subregion"])
            base_std = self._residual_std_by_sub_month.get(
                (sub, target_date.month), self._global_residual_std
            )

            extra_flags: list[str] = []
            if target_pre_launch or not math.isfinite(cur_anom):
                pred = intercept
                pred_std = base_std * 1.15
                modalities = ["climatology_baseline"]
                if target_pre_launch:
                    extra_flags.append(f"source_pre_launch:{self._target_phys_var}")
            else:
                pred = intercept + phi * cur_anom
                pred_std = base_std
                modalities = ["climatology_baseline", "target_persistence"]

            forecasts.append(
                self._build_forecast(
                    issuance_date=resolved_date,
                    target_date=target_date,
                    lead_months=lead_months,
                    unit_id=uid,
                    point_pred=pred,
                    pred_std=pred_std,
                    available_modalities=modalities,
                    kg=kg,
                    extra_flags=extra_flags,
                )
            )
        return forecasts


__all__ = ["ClimatologyPersistenceExpert"]
