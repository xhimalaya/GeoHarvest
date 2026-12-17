"""Pathway 4: Cloud-resilient satellite remote-sensing expert with modality dropout."""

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
    resolve_source_availability,
)
from geoharvest_ai.experts.registry import register_expert
from geoharvest_ai.knowledge.ontology import PhysicalKnowledgeGraph
from geoharvest_ai.ops.schemas import DataSourceConfig

_SAT_VARS: tuple[str, ...] = ("ndsi", "lst_c", "snow_cover_pct", "sar_wet_snow", "cloud_fraction")


@register_expert
class SatelliteRemoteSensingExpert(BaseExpert):
    """Multi-sensor EO pathway with stochastic optical/SAR modality dropout & cloud uncertainty.

    Distinguishes pre-launch satellite eras (via Phase 2.5 ``DataSourceConfig`` archive dates)
    from active-era optical cloud occlusion (``cloud_fraction > 0.8`` or ``NaN`` NDSI) and scales
    ``pred_std`` monotonically upward with cloud fraction.
    """

    name = "satellite"
    pathway_type = "satellite"
    required_variables = _SAT_VARS

    def __init__(
        self,
        *,
        cloud_occlusion_threshold: float = 0.8,
        cloud_uncertainty_alpha: float = 0.75,
        optical_dropout_prob: float = 0.35,
        sar_dropout_prob: float = 0.25,
        seed: int = 42,
    ) -> None:
        super().__init__(seed=seed)
        if cloud_uncertainty_alpha < 0.5:
            raise ValueError(
                f"cloud_uncertainty_alpha must be >= 0.5, got {cloud_uncertainty_alpha}"
            )
        self._cloud_threshold = float(cloud_occlusion_threshold)
        self._cloud_alpha = float(cloud_uncertainty_alpha)
        self._optical_dropout_prob = float(optical_dropout_prob)
        self._sar_dropout_prob = float(sar_dropout_prob)
        self._model: LGBMRegressor | Ridge | None = None
        self._base_std_by_sub: dict[str, float] = {}
        self._global_base_std: float = 0.75

    def _build_feature_row(
        self,
        *,
        ndsi_anom: float,
        lst_anom: float,
        snow_anom: float,
        sar_anom: float,
        cloud_frac: float,
        optical_avail: float,
        sar_avail: float,
        lst_avail: float,
        elev_mid_km: float,
        subregion: str,
        target_month: int,
    ) -> list[float]:
        sin_m, cos_m = self._month_sin_cos(target_month)
        row = [
            ndsi_anom if optical_avail > 0.5 else 0.0,
            lst_anom if lst_avail > 0.5 else 0.0,
            snow_anom if optical_avail > 0.5 else 0.0,
            sar_anom if sar_avail > 0.5 else 0.0,
            float(np.clip(cloud_frac, 0.0, 1.0)),
            optical_avail,
            sar_avail,
            lst_avail,
            elev_mid_km,
            sin_m,
            cos_m,
        ]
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
    ) -> SatelliteRemoteSensingExpert:
        """Fit cloud-resilient satellite model with stochastic optical & SAR modality dropout."""
        _ = (causal_artifact, kg, data_sources)
        prep = self._prepare_training_data(
            ds_train,
            target_var=target_var,
            lead_months=lead_months,
            fit_end_date=fit_end_date,
            feature_vars=_SAT_VARS,
        )
        rng = np.random.default_rng(self._seed)
        raw_cloud = prep.ds_train["cloud_fraction"].sel(unit_id=prep.unit_ids).to_numpy()

        x_rows: list[list[float]] = []
        y_vals: list[float] = []
        sub_labels: list[str] = []

        for t_src, t_tgt in prep.supervised_pairs:
            tgt_month = int(prep.times[t_tgt].month)
            for u_idx, uid in enumerate(prep.unit_ids):
                y_val = float(prep.target_anom[t_tgt, u_idx])
                if not math.isfinite(y_val):
                    continue

                umeta = prep.unit_meta[uid]
                sub = str(umeta["subregion"])
                elev_km = float(umeta["elev_mid_km"])

                ndsi_raw = float(prep.feature_anoms["ndsi"][t_src, u_idx])
                lst_raw = float(prep.feature_anoms["lst_c"][t_src, u_idx])
                snow_raw = float(prep.feature_anoms["snow_cover_pct"][t_src, u_idx])
                sar_raw = float(prep.feature_anoms["sar_wet_snow"][t_src, u_idx])
                cf_raw = float(raw_cloud[t_src, u_idx])
                cf = float(np.clip(cf_raw, 0.0, 1.0)) if math.isfinite(cf_raw) else 0.5

                opt_avail = (
                    1.0 if (math.isfinite(ndsi_raw) and cf <= self._cloud_threshold) else 0.0
                )
                sar_avail = 1.0 if math.isfinite(sar_raw) else 0.0
                lst_avail = 1.0 if math.isfinite(lst_raw) else 0.0

                # Base observed sample
                x_rows.append(
                    self._build_feature_row(
                        ndsi_anom=ndsi_raw if math.isfinite(ndsi_raw) else 0.0,
                        lst_anom=lst_raw if math.isfinite(lst_raw) else 0.0,
                        snow_anom=snow_raw if math.isfinite(snow_raw) else 0.0,
                        sar_anom=sar_raw if math.isfinite(sar_raw) else 0.0,
                        cloud_frac=cf,
                        optical_avail=opt_avail,
                        sar_avail=sar_avail,
                        lst_avail=lst_avail,
                        elev_mid_km=elev_km,
                        subregion=sub,
                        target_month=tgt_month,
                    )
                )
                y_vals.append(y_val)
                sub_labels.append(sub)

                # Stochastic optical cloud-occlusion dropout augmentation
                if opt_avail > 0.5 and float(rng.random()) < self._optical_dropout_prob:
                    x_rows.append(
                        self._build_feature_row(
                            ndsi_anom=0.0,
                            lst_anom=lst_raw if math.isfinite(lst_raw) else 0.0,
                            snow_anom=0.0,
                            sar_anom=sar_raw if math.isfinite(sar_raw) else 0.0,
                            cloud_frac=0.95,
                            optical_avail=0.0,
                            sar_avail=sar_avail,
                            lst_avail=lst_avail,
                            elev_mid_km=elev_km,
                            subregion=sub,
                            target_month=tgt_month,
                        )
                    )
                    y_vals.append(y_val)
                    sub_labels.append(sub)

                # Stochastic SAR / pre-launch dropout augmentation
                if sar_avail > 0.5 and float(rng.random()) < self._sar_dropout_prob:
                    x_rows.append(
                        self._build_feature_row(
                            ndsi_anom=ndsi_raw if opt_avail > 0.5 else 0.0,
                            lst_anom=lst_raw if math.isfinite(lst_raw) else 0.0,
                            snow_anom=snow_raw if opt_avail > 0.5 else 0.0,
                            sar_anom=0.0,
                            cloud_frac=cf,
                            optical_avail=opt_avail,
                            sar_avail=0.0,
                            lst_avail=lst_avail,
                            elev_mid_km=elev_km,
                            subregion=sub,
                            target_month=tgt_month,
                        )
                    )
                    y_vals.append(y_val)
                    sub_labels.append(sub)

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
        self._global_base_std = max(MIN_PRED_STD, global_std)

        buckets: dict[str, list[float]] = {}
        for sub_name, err in zip(sub_labels, resids, strict=True):
            buckets.setdefault(sub_name, []).append(float(err))
        self._base_std_by_sub = {
            sub_name: max(MIN_PRED_STD, float(np.std(vals, ddof=1)))
            if len(vals) >= 4
            else self._global_base_std
            for sub_name, vals in buckets.items()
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
        """Emit cloud-aware, source-archive-aware satellite forecasts strictly at ``t <= t0``."""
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
        optical_pre_launch = "ndsi" in pre_launch_vars
        sar_pre_launch = "sar_wet_snow" in pre_launch_vars
        lst_pre_launch = "lst_c" in pre_launch_vars

        feat_anoms = {
            v: self._standardize_variable_using_fitted_clim(ds_hist, v, resolved_units)
            for v in ("ndsi", "lst_c", "snow_cover_pct", "sar_wet_snow")
        }
        raw_cloud = (
            ds_hist["cloud_fraction"].sel(unit_id=resolved_units).to_numpy().astype(np.float64)
        )
        unit_meta_ctx = self._extract_unit_metadata(ds_hist)

        x_rows: list[list[float]] = []
        per_unit_info: list[tuple[list[str], list[str], float, bool]] = []

        for u_pos, uid in enumerate(resolved_units):
            umeta = unit_meta_ctx[uid]
            sub = str(umeta["subregion"])
            elev_km = float(umeta["elev_mid_km"])

            ndsi_val = float(feat_anoms["ndsi"][issue_idx, u_pos])
            lst_val = float(feat_anoms["lst_c"][issue_idx, u_pos])
            snow_val = float(feat_anoms["snow_cover_pct"][issue_idx, u_pos])
            sar_val = float(feat_anoms["sar_wet_snow"][issue_idx, u_pos])
            cf_raw = float(raw_cloud[issue_idx, u_pos])
            cloud_frac = float(np.clip(cf_raw, 0.0, 1.0)) if math.isfinite(cf_raw) else 0.5

            modalities: list[str] = []
            flags: list[str] = []

            if optical_pre_launch:
                opt_avail = 0.0
                flags.append("source_pre_launch:optical_ndsi")
            elif not math.isfinite(ndsi_val) or cloud_frac > self._cloud_threshold:
                opt_avail = 0.0
                flags.append("optical_cloud_occluded")
            else:
                opt_avail = 1.0
                modalities.append("optical_ndsi")

            if sar_pre_launch:
                sar_avail = 0.0
                flags.append("source_pre_launch:sar_wet_snow")
            elif math.isfinite(sar_val):
                sar_avail = 1.0
                modalities.append("sar_wet_snow")
            else:
                sar_avail = 0.0

            if lst_pre_launch:
                lst_avail = 0.0
                flags.append("source_pre_launch:thermal_lst")
            elif math.isfinite(lst_val):
                lst_avail = 1.0
                modalities.append("thermal_lst")
            else:
                lst_avail = 0.0

            modalities.append("terrain_dem")
            if opt_avail < 0.5 and sar_avail < 0.5 and lst_avail < 0.5:
                modalities.append("climatology_prior")

            effective_cloud = 1.0 if optical_pre_launch else cloud_frac
            x_rows.append(
                self._build_feature_row(
                    ndsi_anom=ndsi_val if math.isfinite(ndsi_val) else 0.0,
                    lst_anom=lst_val if math.isfinite(lst_val) else 0.0,
                    snow_anom=snow_val if math.isfinite(snow_val) else 0.0,
                    sar_anom=sar_val if math.isfinite(sar_val) else 0.0,
                    cloud_frac=effective_cloud,
                    optical_avail=opt_avail,
                    sar_avail=sar_avail,
                    lst_avail=lst_avail,
                    elev_mid_km=elev_km,
                    subregion=sub,
                    target_month=target_date.month,
                )
            )
            per_unit_info.append((modalities, flags, effective_cloud, sar_avail < 0.5))

        preds = np.asarray(
            self._model.predict(np.asarray(x_rows, dtype=np.float64)), dtype=np.float64
        )

        forecasts: list[ExpertForecast] = []
        for u_pos, uid in enumerate(resolved_units):
            sub = str(unit_meta_ctx[uid]["subregion"])
            modalities, flags, effective_cloud, sar_missing = per_unit_info[u_pos]
            base_std = self._base_std_by_sub.get(sub, self._global_base_std)
            # Monotonic cloud-fraction uncertainty scaling: base_std * (1 + alpha * cloud_fraction)
            pred_std = base_std * (1.0 + self._cloud_alpha * effective_cloud)
            if sar_missing:
                pred_std *= 1.25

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


__all__ = ["SatelliteRemoteSensingExpert"]
