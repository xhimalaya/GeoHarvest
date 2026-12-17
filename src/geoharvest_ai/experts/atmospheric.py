"""Pathway 3: Synoptic Western Disturbance & teleconnection atmospheric expert."""

from __future__ import annotations

import math
from collections.abc import Sequence
from datetime import date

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
from geoharvest_ai.knowledge.templates import build_pathway_templates
from geoharvest_ai.ops.schemas import DataSourceConfig

_ATMO_VARS: tuple[str, ...] = (
    "wd_index",
    "nao_index",
    "enso_index",
    "precip_mm",
    "rh_pct",
    "wind_ms",
)
_LAGS: tuple[int, ...] = (0, 1, 2)


@register_expert
class AtmosphericExpert(BaseExpert):
    """Synoptic Western Disturbance, teleconnection, and moisture-flux pathway expert.

    Enriches features with Phase 2 PCMCI+ regime causal driver salience when a
    ``CausalDiscoveryArtifact`` is provided, falling back to ontology template lags otherwise.
    """

    name = "atmospheric"
    pathway_type = "atmospheric"
    required_variables = _ATMO_VARS

    def __init__(self, *, seed: int = 42) -> None:
        super().__init__(seed=seed)
        self._model: LGBMRegressor | Ridge | None = None
        # Maps (subregion, season) -> {(var_name, lag_offset): signed_salience}
        self._causal_salience: dict[tuple[str, str], dict[tuple[str, int], float]] = {}
        self._default_salience: dict[tuple[str, int], float] = {}
        self._std_by_sub_season: dict[tuple[str, str], float] = {}
        self._global_std: float = 0.75

    def _extract_salience_maps(
        self,
        causal_artifact: CausalDiscoveryArtifact | None,
        kg: PhysicalKnowledgeGraph | None,
    ) -> None:
        """Build causal salience weights from Phase 2 PCMCI+ artifact or ontology templates."""
        default_sal: dict[tuple[str, int], float] = {}
        if kg is not None:
            atmo_tmpl = build_pathway_templates(kg)["atmospheric"]
            for var_name in _ATMO_VARS:
                lags = atmo_tmpl.default_lags_months.get(var_name, [1])
                edge = kg.get_edge(var_name, self._target_phys_var)
                sign_mult = -1.0 if (edge is not None and edge.expected_sign == "negative") else 1.0
                for lag_m in lags:
                    lag_off = max(0, min(2, lag_m - 1))
                    default_sal[(var_name, lag_off)] = sign_mult * 0.5
        else:
            default_sal[("wd_index", 0)] = 0.75
            default_sal[("wd_index", 1)] = 0.40
            default_sal[("precip_mm", 0)] = 0.65

        regime_sal: dict[tuple[str, str], dict[tuple[str, int], float]] = {}
        if causal_artifact is not None:
            for regime in causal_artifact.regimes:
                sal_map: dict[tuple[str, int], float] = {}
                for c_edge in regime.edges:
                    if c_edge.target == self._target_phys_var and c_edge.source in _ATMO_VARS:
                        lag_off = max(0, min(2, c_edge.lag_months - 1))
                        prev = sal_map.get((c_edge.source, lag_off), 0.0)
                        if abs(c_edge.effect_strength) > abs(prev):
                            sal_map[(c_edge.source, lag_off)] = float(c_edge.effect_strength)
                if sal_map:
                    regime_sal[(regime.subregion, regime.season)] = sal_map

        self._default_salience = default_sal
        self._causal_salience = regime_sal

    def _causal_composite(
        self,
        feat_anoms: dict[str, np.ndarray],
        t_idx: int,
        u_idx: int,
        subregion: str,
        target_season: str,
    ) -> float:
        sal_map = self._causal_salience.get((subregion, target_season), self._default_salience)
        if not sal_map:
            return 0.0
        weighted_sum = 0.0
        denom = 0.0
        for (var_name, lag_off), weight in sal_map.items():
            val = self._lag_value(feat_anoms[var_name], t_idx, u_idx, lag_off)
            weighted_sum += weight * val
            denom += abs(weight)
        return weighted_sum / denom if denom > 1e-8 else 0.0

    def _build_feature_row(
        self,
        feat_anoms: dict[str, np.ndarray],
        t_idx: int,
        u_idx: int,
        subregion: str,
        elev_mid_km: float,
        target_month: int,
    ) -> list[float]:
        target_season = month_to_season(target_month)
        sal_map = self._causal_salience.get((subregion, target_season), self._default_salience)
        composite = self._causal_composite(feat_anoms, t_idx, u_idx, subregion, target_season)

        sin_m, cos_m = self._month_sin_cos(target_month)
        row: list[float] = [composite, elev_mid_km, sin_m, cos_m]
        row.extend(self._subregion_onehot(subregion))

        for var_name in _ATMO_VARS:
            arr = feat_anoms[var_name]
            for lag in _LAGS:
                raw_val = self._lag_value(arr, t_idx, u_idx, lag)
                sal_boost = 1.0 + abs(sal_map.get((var_name, lag), 0.0))
                row.append(raw_val * sal_boost)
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
    ) -> AtmosphericExpert:
        """Fit synoptic/teleconnection model strictly on ``time <= fit_end_date``."""
        _ = data_sources
        prep = self._prepare_training_data(
            ds_train,
            target_var=target_var,
            lead_months=lead_months,
            fit_end_date=fit_end_date,
            feature_vars=_ATMO_VARS,
        )
        self._extract_salience_maps(causal_artifact, kg)

        x_rows: list[list[float]] = []
        y_vals: list[float] = []
        keys: list[tuple[str, str]] = []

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
                x_rows.append(
                    self._build_feature_row(
                        prep.feature_anoms, t_src, u_idx, sub, elev_km, tgt_month
                    )
                )
                y_vals.append(y_val)
                keys.append((sub, tgt_season))

        x_mat = np.asarray(x_rows, dtype=np.float64)
        y_vec = np.asarray(y_vals, dtype=np.float64)

        if len(y_vec) >= 40:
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

        self._model = model
        preds = np.asarray(model.predict(x_mat), dtype=np.float64)
        resids = y_vec - preds

        global_std = float(np.std(resids, ddof=1)) if len(resids) > 1 else 0.75
        self._global_std = max(MIN_PRED_STD, global_std)
        buckets: dict[tuple[str, str], list[float]] = {}
        for key, err in zip(keys, resids, strict=True):
            buckets.setdefault(key, []).append(float(err))
        self._std_by_sub_season = {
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
        """Emit stateless atmospheric pathway forecasts strictly from ``time <= issuance_date``."""
        ds_hist, issue_idx, resolved_date, target_date, resolved_units = (
            self._slice_prediction_context(
                ds_context,
                issuance_date=issuance_date,
                lead_months=lead_months,
                unit_ids=unit_ids,
            )
        )
        assert self._model is not None

        _, pre_launch_vars = resolve_source_availability(resolved_date, data_sources)
        feat_anoms = {
            v: (
                np.zeros((ds_hist.sizes["time"], len(resolved_units)), dtype=np.float64)
                if v in pre_launch_vars
                else self._standardize_variable_using_fitted_clim(ds_hist, v, resolved_units)
            )
            for v in _ATMO_VARS
        }
        unit_meta_ctx = self._extract_unit_metadata(ds_hist)
        tgt_season = month_to_season(target_date.month)

        x_rows: list[list[float]] = []
        raw_contexts: list[dict[str, float]] = []
        per_unit_modalities: list[list[str]] = []
        per_unit_flags: list[list[str]] = []
        pre_launch_flags = [f"source_pre_launch:{v}" for v in _ATMO_VARS if v in pre_launch_vars]

        for u_pos, uid in enumerate(resolved_units):
            umeta = unit_meta_ctx[uid]
            x_rows.append(
                self._build_feature_row(
                    feat_anoms,
                    issue_idx,
                    u_pos,
                    str(umeta["subregion"]),
                    float(umeta["elev_mid_km"]),
                    target_date.month,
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

            wd_ok = ("wd_index" not in pre_launch_vars) and math.isfinite(
                float(feat_anoms["wd_index"][issue_idx, u_pos])
            )
            tele_ok = any(
                (v not in pre_launch_vars) and math.isfinite(float(feat_anoms[v][issue_idx, u_pos]))
                for v in ("nao_index", "enso_index")
            )
            moist_ok = any(
                (v not in pre_launch_vars) and math.isfinite(float(feat_anoms[v][issue_idx, u_pos]))
                for v in ("precip_mm", "rh_pct", "wind_ms")
            )

            modalities: list[str] = ["terrain_dem"]
            flags: list[str] = list(pre_launch_flags)
            if wd_ok:
                modalities.append("wd_synoptic")
            elif "wd_index" not in pre_launch_vars:
                flags.append("missing_modality:wd_synoptic")
            if wd_ok or tele_ok:
                modalities.append("synoptic_teleconnections")
            if moist_ok:
                modalities.append("era5_moisture_flux")

            per_unit_modalities.append(modalities)
            per_unit_flags.append(flags)

        preds = np.asarray(
            self._model.predict(np.asarray(x_rows, dtype=np.float64)), dtype=np.float64
        )

        forecasts: list[ExpertForecast] = []
        for u_pos, uid in enumerate(resolved_units):
            sub = str(unit_meta_ctx[uid]["subregion"])
            std = self._std_by_sub_season.get((sub, tgt_season), self._global_std)
            if per_unit_flags[u_pos]:
                std *= 1.15
            forecasts.append(
                self._build_forecast(
                    issuance_date=resolved_date,
                    target_date=target_date,
                    lead_months=lead_months,
                    unit_id=uid,
                    point_pred=float(preds[u_pos]),
                    pred_std=std,
                    available_modalities=per_unit_modalities[u_pos],
                    kg=kg,
                    extra_flags=per_unit_flags[u_pos],
                    physics_context=raw_contexts[u_pos],
                )
            )
        return forecasts


__all__ = ["AtmosphericExpert"]
