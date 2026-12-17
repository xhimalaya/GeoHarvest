"""Pathway 2: Hybrid analytical thermodynamic prior + regularized residual ML expert."""

from __future__ import annotations

import math
from collections.abc import Sequence
from datetime import date
from typing import Literal

import numpy as np
import xarray as xr
from lightgbm import LGBMRegressor
from sklearn.linear_model import Ridge

from geoharvest_ai.causal.pcmci_runner import CausalDiscoveryArtifact
from geoharvest_ai.contracts.schemas import ExpertForecast, TargetVariable
from geoharvest_ai.experts.base import (
    MIN_PRED_STD,
    BaseExpert,
    month_to_season,
    resolve_source_availability,
)
from geoharvest_ai.experts.registry import register_expert
from geoharvest_ai.knowledge.ontology import PhysicalKnowledgeGraph
from geoharvest_ai.ops.schemas import DataSourceConfig

_THERMO_VARS: tuple[str, ...] = ("air_temp_c", "lst_c", "solar_rad_wm2", "soil_moisture")
_LAGS: tuple[int, ...] = (0, 1, 2)


@register_expert
class ThermodynamicExpert(BaseExpert):
    """Hybrid analytical degree-day/radiative energy-balance prior + residual ML pathway."""

    name = "thermodynamic"
    pathway_type = "thermodynamic"
    required_variables = _THERMO_VARS

    def __init__(
        self,
        *,
        residual_backend: Literal["lightgbm", "ridge"] = "lightgbm",
        seed: int = 42,
    ) -> None:
        super().__init__(seed=seed)
        self._residual_backend = residual_backend
        self._residual_model: LGBMRegressor | Ridge | None = None
        self._std_by_band_season: dict[tuple[str, str], float] = {}
        self._global_std: float = 0.75

    def _analytical_prior(
        self,
        temp_anom: float,
        lst_anom: float,
        solar_anom: float,
        soil_anom: float,
        elev_mid_km: float,
        target_month: int,
    ) -> float:
        """Compute deterministic degree-day / radiative energy-balance anomaly prior."""
        warm_season_boost = 1.25 if target_month in (4, 5, 6, 7, 8) else 0.75
        elev_factor = max(0.6, 1.15 - 0.12 * (elev_mid_km - 3.5))
        if self._target_var == "snow_cover_anomaly":
            return warm_season_boost * elev_factor * (
                -0.30 * temp_anom - 0.28 * solar_anom - 0.12 * lst_anom + 0.08 * soil_anom
            )
        return 0.45 * temp_anom + 0.25 * solar_anom + 0.15 * lst_anom - 0.12 * soil_anom

    def _build_feature_row(
        self,
        feat_anoms: dict[str, np.ndarray],
        t_idx: int,
        u_idx: int,
        subregion: str,
        elev_mid_km: float,
        target_month: int,
        prior_val: float,
    ) -> list[float]:
        row: list[float] = [prior_val, elev_mid_km]
        sin_m, cos_m = self._month_sin_cos(target_month)
        row.extend([sin_m, cos_m])
        row.extend(self._subregion_onehot(subregion))
        for var_name in _THERMO_VARS:
            arr = feat_anoms[var_name]
            for lag in _LAGS:
                row.append(self._lag_value(arr, t_idx, u_idx, lag))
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
    ) -> ThermodynamicExpert:
        """Fit residual ML model on ``target_anomaly - analytical_prior`` for ``t <= fit_end``."""
        _ = (causal_artifact, kg, data_sources)
        prep = self._prepare_training_data(
            ds_train,
            target_var=target_var,
            lead_months=lead_months,
            fit_end_date=fit_end_date,
            feature_vars=_THERMO_VARS,
        )

        x_rows: list[list[float]] = []
        y_resids: list[float] = []
        priors: list[float] = []
        meta_keys: list[tuple[str, str]] = []

        for t_src, t_tgt in prep.supervised_pairs:
            tgt_month = int(prep.times[t_tgt].month)
            tgt_season = month_to_season(tgt_month)
            for u_idx, uid in enumerate(prep.unit_ids):
                y_val = float(prep.target_anom[t_tgt, u_idx])
                if not math.isfinite(y_val):
                    continue
                umeta = prep.unit_meta[uid]
                sub = str(umeta["subregion"])
                elev_km = float(umeta["elev_mid_km"])
                band = str(umeta["elev_band"])

                t_a = self._lag_value(prep.feature_anoms["air_temp_c"], t_src, u_idx, 0)
                l_a = self._lag_value(prep.feature_anoms["lst_c"], t_src, u_idx, 0)
                s_a = self._lag_value(prep.feature_anoms["solar_rad_wm2"], t_src, u_idx, 0)
                m_a = self._lag_value(prep.feature_anoms["soil_moisture"], t_src, u_idx, 0)
                prior = self._analytical_prior(t_a, l_a, s_a, m_a, elev_km, tgt_month)

                x_rows.append(
                    self._build_feature_row(
                        prep.feature_anoms, t_src, u_idx, sub, elev_km, tgt_month, prior
                    )
                )
                priors.append(prior)
                y_resids.append(y_val - prior)
                meta_keys.append((band, tgt_season))

        x_mat = np.asarray(x_rows, dtype=np.float64)
        y_vec = np.asarray(y_resids, dtype=np.float64)

        if self._residual_backend == "lightgbm" and len(y_vec) >= 40:
            model: LGBMRegressor | Ridge = LGBMRegressor(
                max_depth=3,
                num_leaves=7,
                n_estimators=60,
                learning_rate=0.06,
                min_child_samples=10,
                subsample_for_bin=2000,
                random_state=self._seed,
                n_jobs=1,
                verbose=-1,
            )
            model.fit(x_mat, y_vec)
        else:
            model = Ridge(alpha=5.0)
            model.fit(x_mat, y_vec)

        self._residual_model = model
        fitted_resid_pred = np.asarray(model.predict(x_mat), dtype=np.float64)
        errors = y_vec - fitted_resid_pred

        global_std = float(np.std(errors, ddof=1)) if len(errors) > 1 else 0.75
        self._global_std = max(MIN_PRED_STD, global_std)
        buckets: dict[tuple[str, str], list[float]] = {}
        for key, err in zip(meta_keys, errors, strict=True):
            buckets.setdefault(key, []).append(float(err))
        self._std_by_band_season = {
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
        """Emit stateless hybrid thermodynamic forecasts strictly from ``time <= issuance_date``."""
        ds_hist, issue_idx, resolved_date, target_date, resolved_units = (
            self._slice_prediction_context(
                ds_context,
                issuance_date=issuance_date,
                lead_months=lead_months,
                unit_ids=unit_ids,
            )
        )
        assert self._residual_model is not None

        _, pre_launch_vars = resolve_source_availability(resolved_date, data_sources)
        feat_anoms = {
            v: (
                np.zeros((ds_hist.sizes["time"], len(resolved_units)), dtype=np.float64)
                if v in pre_launch_vars
                else self._standardize_variable_using_fitted_clim(ds_hist, v, resolved_units)
            )
            for v in _THERMO_VARS
        }
        unit_meta_ctx = self._extract_unit_metadata(ds_hist)
        tgt_season = month_to_season(target_date.month)

        x_rows: list[list[float]] = []
        priors: list[float] = []
        raw_contexts: list[dict[str, float]] = []
        per_unit_modalities: list[list[str]] = []
        per_unit_flags: list[list[str]] = []
        per_unit_missing_count: list[int] = []

        for u_pos, uid in enumerate(resolved_units):
            umeta = unit_meta_ctx[uid]
            sub = str(umeta["subregion"])
            elev_km = float(umeta["elev_mid_km"])

            raw_t = float(feat_anoms["air_temp_c"][issue_idx, u_pos])
            raw_l = float(feat_anoms["lst_c"][issue_idx, u_pos])
            raw_s = float(feat_anoms["solar_rad_wm2"][issue_idx, u_pos])
            raw_m = float(feat_anoms["soil_moisture"][issue_idx, u_pos])

            t_avail = ("air_temp_c" not in pre_launch_vars) and math.isfinite(raw_t)
            l_avail = ("lst_c" not in pre_launch_vars) and math.isfinite(raw_l)
            s_avail = ("solar_rad_wm2" not in pre_launch_vars) and math.isfinite(raw_s)
            m_avail = ("soil_moisture" not in pre_launch_vars) and math.isfinite(raw_m)

            t_a = raw_t if t_avail else 0.0
            l_a = raw_l if l_avail else 0.0
            s_a = raw_s if s_avail else 0.0
            m_a = raw_m if m_avail else 0.0

            prior = self._analytical_prior(t_a, l_a, s_a, m_a, elev_km, target_date.month)
            priors.append(prior)
            x_rows.append(
                self._build_feature_row(
                    feat_anoms, issue_idx, u_pos, sub, elev_km, target_date.month, prior
                )
            )
            air_raw = float(ds_hist["air_temp_c"].isel(time=issue_idx).sel(unit_id=uid).item())
            precip_raw = float(ds_hist["precip_mm"].isel(time=issue_idx).sel(unit_id=uid).item())
            ctx: dict[str, float] = {}
            if math.isfinite(air_raw):
                ctx["air_temp_c"] = air_raw
            if math.isfinite(precip_raw):
                ctx["precip_mm"] = precip_raw
            raw_contexts.append(ctx)

            modalities: list[str] = ["terrain_dem"]
            extra_flags: list[str] = []
            missing_cnt = 0
            if t_avail or m_avail:
                modalities.append("era5_thermodynamics")
            else:
                missing_cnt += 1
            if s_avail:
                modalities.append("radiative_energy_balance")
            else:
                missing_cnt += 1
                if "solar_rad_wm2" in pre_launch_vars:
                    extra_flags.append("source_pre_launch:solar_rad_wm2")
                else:
                    extra_flags.append("missing_modality:radiative_energy_balance")
            if l_avail:
                modalities.append("thermal_lst")
            else:
                missing_cnt += 1
                if "lst_c" in pre_launch_vars:
                    extra_flags.append("source_pre_launch:lst_c")
                else:
                    extra_flags.append("missing_modality:thermal_lst")

            per_unit_modalities.append(modalities)
            per_unit_flags.append(extra_flags)
            per_unit_missing_count.append(missing_cnt)

        resid_preds = np.asarray(
            self._residual_model.predict(np.asarray(x_rows, dtype=np.float64)), dtype=np.float64
        )

        forecasts: list[ExpertForecast] = []
        for u_pos, uid in enumerate(resolved_units):
            band = str(unit_meta_ctx[uid]["elev_band"])
            base_std = self._std_by_band_season.get((band, tgt_season), self._global_std)
            if per_unit_missing_count[u_pos] > 0:
                base_std *= 1.0 + 0.1 * per_unit_missing_count[u_pos]

            forecasts.append(
                self._build_forecast(
                    issuance_date=resolved_date,
                    target_date=target_date,
                    lead_months=lead_months,
                    unit_id=uid,
                    point_pred=priors[u_pos] + float(resid_preds[u_pos]),
                    pred_std=base_std,
                    available_modalities=per_unit_modalities[u_pos],
                    kg=kg,
                    extra_flags=per_unit_flags[u_pos],
                    physics_context=raw_contexts[u_pos],
                )
            )
        return forecasts


__all__ = ["ThermodynamicExpert"]
