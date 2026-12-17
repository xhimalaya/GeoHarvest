"""Pathway 5: EMOS-style ECMWF SEAS5 dynamical seasonal bias-correction and downscaling expert."""

from __future__ import annotations

import math
from collections.abc import Sequence
from datetime import date

import numpy as np
import xarray as xr
from sklearn.linear_model import Ridge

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
class DynamicalSEAS5Expert(BaseExpert):
    """EMOS statistical downscaling and bias correction over ECMWF SEAS5 seasonal anomalies."""

    name = "dynamical_seas5"
    pathway_type = "dynamical_seas5"
    required_variables = ("seas5_snow_anom", "snow_cover_pct", "lst_c")

    def __init__(self, *, ridge_alpha: float = 1.0, seed: int = 42) -> None:
        super().__init__(seed=seed)
        self._ridge_alpha = float(ridge_alpha)
        self._mean_model: Ridge | None = None
        self._spread_base_var: float = 0.5
        self._spread_slope_var: float = 0.05

    def _build_feature_row(
        self,
        seas5_val: float,
        antecedent_target: float,
        elev_mid_km: float,
        subregion: str,
        target_month: int,
    ) -> list[float]:
        sin_m, cos_m = self._month_sin_cos(target_month)
        s5 = seas5_val if math.isfinite(seas5_val) else 0.0
        ant = antecedent_target if math.isfinite(antecedent_target) else 0.0
        elev_c = elev_mid_km - 4.5
        row = [s5, s5 * elev_c, ant, elev_c, sin_m, cos_m]
        row.extend(self._subregion_onehot(subregion))
        return row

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
    ) -> DynamicalSEAS5Expert:
        """Fit EMOS mean downscaling & spread calibration strictly on ``t <= fit_end_date``."""
        _ = (causal_artifact, kg, data_sources)
        prep = self._prepare_training_data(
            ds_train,
            target_var=target_var,
            lead_months=lead_months,
            fit_end_date=fit_end_date,
            feature_vars=("seas5_snow_anom",),
        )

        seas5_raw = prep.ds_train["seas5_snow_anom"].sel(unit_id=prep.unit_ids).to_numpy()
        x_rows: list[list[float]] = []
        y_vals: list[float] = []
        seas5_mag_sq: list[float] = []

        for t_src, t_tgt in prep.supervised_pairs:
            tgt_month = int(prep.times[t_tgt].month)
            for u_idx, uid in enumerate(prep.unit_ids):
                y_val = float(prep.target_anom[t_tgt, u_idx])
                if not math.isfinite(y_val):
                    continue
                umeta = prep.unit_meta[uid]
                s5_val = float(seas5_raw[t_src, u_idx])
                ant_val = float(prep.target_anom[t_src, u_idx])
                x_rows.append(
                    self._build_feature_row(
                        s5_val,
                        ant_val,
                        float(umeta["elev_mid_km"]),
                        str(umeta["subregion"]),
                        tgt_month,
                    )
                )
                y_vals.append(y_val)
                seas5_mag_sq.append(s5_val * s5_val if math.isfinite(s5_val) else 0.0)

        x_mat = np.asarray(x_rows, dtype=np.float64)
        y_vec = np.asarray(y_vals, dtype=np.float64)
        s5_sq = np.asarray(seas5_mag_sq, dtype=np.float64)

        model = Ridge(alpha=self._ridge_alpha)
        model.fit(x_mat, y_vec)
        self._mean_model = model

        resids = y_vec - np.asarray(model.predict(x_mat), dtype=np.float64)
        sq_resids = resids * resids

        # EMOS non-negative variance calibration: var(s5) = c + d * s5^2
        base_var = float(np.mean(sq_resids)) if len(sq_resids) > 0 else 0.5
        if len(s5_sq) >= 8 and float(np.std(s5_sq)) > 1e-6:
            x_c = s5_sq - float(np.mean(s5_sq))
            y_c = sq_resids - base_var
            slope = max(0.0, float(np.sum(x_c * y_c) / max(float(np.sum(x_c * x_c)), 1e-8)))
            intercept = max(MIN_PRED_STD**2, base_var - slope * float(np.mean(s5_sq)))
            self._spread_base_var = intercept
            self._spread_slope_var = min(slope, 0.5)
        else:
            self._spread_base_var = max(MIN_PRED_STD**2, base_var)
            self._spread_slope_var = 0.0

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
        """Emit stateless EMOS-calibrated SEAS5 forecasts strictly at ``time <= issuance_date``."""
        ds_hist, issue_idx, resolved_date, target_date, resolved_units = (
            self._slice_prediction_context(
                ds_context,
                issuance_date=issuance_date,
                lead_months=lead_months,
                unit_ids=unit_ids,
            )
        )
        assert self._mean_model is not None

        _, pre_launch_vars = resolve_source_availability(resolved_date, data_sources)
        seas5_pre_launch = "seas5_snow_anom" in pre_launch_vars

        seas5_arr = (
            ds_hist["seas5_snow_anom"].sel(unit_id=resolved_units).to_numpy().astype(np.float64)
        )
        target_anom_arr = self._standardize_variable_using_fitted_clim(
            ds_hist, self._target_phys_var, resolved_units
        )
        unit_meta_ctx = self._extract_unit_metadata(ds_hist)

        x_rows: list[list[float]] = []
        s5_vals: list[float] = []
        s5_available: list[bool] = []
        for u_pos, uid in enumerate(resolved_units):
            umeta = unit_meta_ctx[uid]
            raw_s5 = float(seas5_arr[issue_idx, u_pos])
            is_avail = (not seas5_pre_launch) and math.isfinite(raw_s5)
            s5 = raw_s5 if is_avail else 0.0
            ant = float(target_anom_arr[issue_idx, u_pos])
            s5_vals.append(s5)
            s5_available.append(is_avail)
            x_rows.append(
                self._build_feature_row(
                    s5,
                    ant,
                    float(umeta["elev_mid_km"]),
                    str(umeta["subregion"]),
                    target_date.month,
                )
            )

        preds = np.asarray(
            self._mean_model.predict(np.asarray(x_rows, dtype=np.float64)), dtype=np.float64
        )

        forecasts: list[ExpertForecast] = []
        for u_pos, uid in enumerate(resolved_units):
            s5_cur = s5_vals[u_pos]
            pred_var = self._spread_base_var + self._spread_slope_var * (s5_cur * s5_cur)
            pred_std = max(MIN_PRED_STD, math.sqrt(max(MIN_PRED_STD**2, pred_var)))

            flags: list[str] = []
            modalities = ["terrain_dem"]
            if seas5_pre_launch:
                flags.append("source_pre_launch:seas5_snow_anom")
                modalities.append("climatology_prior")
                pred_std *= 1.25
            elif not s5_available[u_pos]:
                flags.append("missing_modality:dynamical_seas5")
                modalities.append("climatology_prior")
                pred_std *= 1.25
            else:
                modalities.append("dynamical_seas5")

            forecasts.append(
                self._build_forecast(
                    issuance_date=resolved_date,
                    target_date=target_date,
                    lead_months=lead_months,
                    unit_id=uid,
                    point_pred=float(preds[u_pos]),
                    pred_std=pred_std,
                    available_modalities=modalities,
                    kg=kg,
                    extra_flags=flags,
                )
            )
        return forecasts


__all__ = ["DynamicalSEAS5Expert"]
