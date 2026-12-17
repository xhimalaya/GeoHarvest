"""Abstract anti-leakage base class and shared feature/source helpers for scientific experts."""

from __future__ import annotations

import inspect
import math
from abc import ABC, abstractmethod
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any, ClassVar

import numpy as np
import pandas as pd
import xarray as xr

from geoharvest_ai.causal.pcmci_runner import SEASON_MONTHS, CausalDiscoveryArtifact
from geoharvest_ai.contracts.schemas import ExpertForecast, TargetVariable
from geoharvest_ai.data.cube import ANOMALY_VAR_MAP, compute_standardized_anomalies
from geoharvest_ai.knowledge.ontology import PhysicalKnowledgeGraph
from geoharvest_ai.ops.schemas import DataSourceConfig

TARGET_TO_PHYSICAL: dict[TargetVariable, str] = {
    "snow_cover_anomaly": "snow_cover_pct",
    "lst_anomaly": "lst_c",
}

CANONICAL_SUBREGIONS: tuple[str, ...] = ("Leh", "Nubra", "Zanskar", "Changthang")
MIN_PRED_STD: float = 1e-3


def month_to_season(month: int) -> str:
    """Map calendar month (1..12) to meteorological season string."""
    for season_name, months in SEASON_MONTHS.items():
        if month in months:
            return season_name
    raise ValueError(f"Invalid calendar month: {month}")


def resolve_source_availability(
    resolved_date: date,
    data_sources: Sequence[DataSourceConfig] | None,
) -> tuple[set[str], set[str]]:
    """Classify variables as active vs. pre-launch at ``resolved_date`` using Observatory metadata.

    Returns ``(active_variables, pre_launch_variables)``. Variables not mentioned by any enabled
    source are omitted from both sets so callers treat them as unconstrained.
    """
    if not data_sources:
        return set(), set()

    sources_by_var: dict[str, list[DataSourceConfig]] = {}
    for src in data_sources:
        if not src.enabled or src.archived:
            continue
        for var_name in src.variables:
            sources_by_var.setdefault(var_name, []).append(src)

    active: set[str] = set()
    pre_launch: set[str] = set()
    for var_name, srcs in sources_by_var.items():
        is_active = any(
            s.archive_start_date <= resolved_date
            and (s.archive_end_date is None or resolved_date <= s.archive_end_date)
            for s in srcs
        )
        if is_active:
            active.add(var_name)
        elif all(s.archive_start_date > resolved_date for s in srcs):
            pre_launch.add(var_name)
    return active, pre_launch


@dataclass(frozen=True)
class PreparedTrainingData:
    """Strictly time-sliced training tensors & climatology parameters fit on ``t <= fit_end``."""

    ds_train: xr.Dataset
    times: pd.DatetimeIndex
    unit_ids: list[str]
    target_anom: np.ndarray  # shape (T, U)
    feature_anoms: dict[str, np.ndarray]  # var -> shape (T, U)
    supervised_pairs: list[tuple[int, int]]  # (issuance_idx, target_idx) with target_time <= end
    target_clim_mean: dict[tuple[str, int], float]
    target_clim_std: dict[tuple[str, int], float]
    feature_clim_mean: dict[str, dict[tuple[str, int], float]]
    feature_clim_std: dict[str, dict[tuple[str, int], float]]
    unit_meta: dict[str, dict[str, Any]]


class BaseExpert(ABC):
    """Stateless-predict scientific expert enforcing strict temporal anti-leakage on ``fit()``."""

    name: ClassVar[str]
    pathway_type: ClassVar[str]
    required_variables: ClassVar[tuple[str, ...]]

    def __init__(self, *, seed: int = 42) -> None:
        self._seed = int(seed)
        self._is_fitted: bool = False
        self._target_var: TargetVariable = "snow_cover_anomaly"
        self._target_phys_var: str = "snow_cover_pct"
        self._lead_months: int = 1
        self._fit_end_date: date | None = None
        self._target_clim_mean: dict[tuple[str, int], float] = {}
        self._target_clim_std: dict[tuple[str, int], float] = {}
        self._feature_clim_mean: dict[str, dict[tuple[str, int], float]] = {}
        self._feature_clim_std: dict[str, dict[tuple[str, int], float]] = {}
        self._unit_meta: dict[str, dict[str, Any]] = {}
        self._subregion_order: tuple[str, ...] = CANONICAL_SUBREGIONS

    def __init_subclass__(cls, **kwargs: object) -> None:
        super().__init_subclass__(**kwargs)
        if inspect.isabstract(cls):
            return
        for attr in ("name", "pathway_type"):
            val = getattr(cls, attr, None)
            if not isinstance(val, str) or not val.strip():
                raise TypeError(f"{cls.__name__} must define a non-empty string '{attr}'")
        req = getattr(cls, "required_variables", None)
        if not isinstance(req, tuple) or not req or not all(isinstance(v, str) and v for v in req):
            raise TypeError(
                f"{cls.__name__} must define 'required_variables' as a non-empty tuple of strings"
            )

    @property
    def is_fitted(self) -> bool:
        """Whether this expert has been fitted on historical data."""
        return self._is_fitted

    def _require_fitted(self) -> None:
        if not self._is_fitted:
            raise RuntimeError(f"Expert {self.name!r} must be fitted before calling predict().")

    @staticmethod
    def _extract_unit_metadata(ds: xr.Dataset) -> dict[str, dict[str, Any]]:
        unit_ids = [str(u) for u in ds.coords["unit_id"].values]
        subregions = [str(s) for s in ds.coords["subregion"].values]
        elev_low = ds.coords["elev_low_m"].to_numpy().astype(np.float64)
        elev_high = ds.coords["elev_high_m"].to_numpy().astype(np.float64)
        lats = ds.coords["centroid_lat"].to_numpy().astype(np.float64)
        lons = ds.coords["centroid_lon"].to_numpy().astype(np.float64)

        meta: dict[str, dict[str, Any]] = {}
        for idx, uid in enumerate(unit_ids):
            low_m = int(elev_low[idx])
            high_m = int(elev_high[idx])
            meta[uid] = {
                "unit_idx": idx,
                "subregion": subregions[idx],
                "elev_low_m": low_m,
                "elev_high_m": high_m,
                "elev_band": f"{low_m}_{high_m}",
                "elev_mid_km": 0.5 * (low_m + high_m) / 1000.0,
                "centroid_lat": float(lats[idx]),
                "centroid_lon": float(lons[idx]),
            }
        return meta

    @staticmethod
    def _fit_monthly_climatology(
        ds_hist: xr.Dataset,
        var_name: str,
        unit_ids: list[str],
    ) -> tuple[dict[tuple[str, int], float], dict[tuple[str, int], float]]:
        """Fit per-(unit_id, month) climatology mean & std strictly on ``ds_hist``."""
        arr = ds_hist[var_name].to_numpy().astype(np.float64)
        months = pd.DatetimeIndex(ds_hist.coords["time"].values).month.to_numpy(dtype=np.int32)
        mean_map: dict[tuple[str, int], float] = {}
        std_map: dict[tuple[str, int], float] = {}

        for u_idx, uid in enumerate(unit_ids):
            col = arr[:, u_idx]
            finite_all = col[np.isfinite(col)]
            fallback_mean = float(np.mean(finite_all)) if len(finite_all) > 0 else 0.0
            fallback_std_raw = float(np.std(finite_all)) if len(finite_all) > 1 else 1.0
            fallback_std = fallback_std_raw if fallback_std_raw > 1e-6 else 1.0

            for m in range(1, 13):
                m_vals = col[months == m]
                m_finite = m_vals[np.isfinite(m_vals)]
                if len(m_finite) > 0:
                    m_mean = float(np.mean(m_finite))
                    m_std_raw = float(np.std(m_finite)) if len(m_finite) > 1 else 0.0
                    m_std = m_std_raw if m_std_raw > 1e-6 else 1.0
                else:
                    m_mean = fallback_mean
                    m_std = fallback_std
                mean_map[(uid, m)] = m_mean
                std_map[(uid, m)] = m_std

        return mean_map, std_map

    def _standardize_variable_using_fitted_clim(
        self,
        ds_slice: xr.Dataset,
        var_name: str,
        unit_ids: list[str],
    ) -> np.ndarray:
        """Apply training-period monthly climatology to ``ds_slice[var_name]`` without leakage."""
        arr = ds_slice[var_name].sel(unit_id=unit_ids).to_numpy().astype(np.float64)
        months = pd.DatetimeIndex(ds_slice.coords["time"].values).month.to_numpy(dtype=np.int32)
        mean_map = self._feature_clim_mean[var_name]
        std_map = self._feature_clim_std[var_name]

        out = np.full_like(arr, np.nan, dtype=np.float64)
        for u_idx, uid in enumerate(unit_ids):
            for t_idx, m in enumerate(months):
                val = arr[t_idx, u_idx]
                if np.isfinite(val):
                    mu = mean_map.get((uid, int(m)), 0.0)
                    sd = std_map.get((uid, int(m)), 1.0)
                    out[t_idx, u_idx] = (val - mu) / (sd if sd > 1e-6 else 1.0)
        return out

    def _prepare_training_data(
        self,
        ds_train: xr.Dataset,
        *,
        target_var: TargetVariable,
        lead_months: int,
        fit_end_date: date | str,
        feature_vars: Sequence[str],
    ) -> PreparedTrainingData:
        """Strictly slice ``ds_train <= fit_end_date`` and construct supervised pairs."""
        if lead_months < 1:
            raise ValueError(f"lead_months must be >= 1, got {lead_months}")
        if target_var not in TARGET_TO_PHYSICAL:
            raise ValueError(f"Unsupported target_var: {target_var!r}")

        cutoff = pd.Timestamp(fit_end_date)
        ds_hist = ds_train.sel(time=slice(None, cutoff)).load()
        if ds_hist.sizes["time"] < lead_months + 6:
            raise ValueError(
                f"Insufficient training timestamps <= {cutoff.date().isoformat()} "
                f"for lead_months={lead_months}: got {ds_hist.sizes['time']}"
            )

        phys_target = TARGET_TO_PHYSICAL[target_var]
        unit_ids = [str(u) for u in ds_hist.coords["unit_id"].values]
        times = pd.DatetimeIndex(ds_hist.coords["time"].values)
        unit_meta = self._extract_unit_metadata(ds_hist)

        # Compute target standardized anomalies strictly on time <= fit_end_date via Phase 1
        anom_ds = compute_standardized_anomalies(
            ds_hist, fit_end_date=cutoff, variables=(phys_target,)
        )
        anom_name = ANOMALY_VAR_MAP.get(phys_target, f"{phys_target}_anomaly")
        target_anom = anom_ds[anom_name].sel(unit_id=unit_ids).to_numpy().astype(np.float64)

        tgt_mean, tgt_std = self._fit_monthly_climatology(ds_hist, phys_target, unit_ids)

        all_feat_vars = list(dict.fromkeys([phys_target, *feature_vars]))
        feat_mean: dict[str, dict[tuple[str, int], float]] = {}
        feat_std: dict[str, dict[tuple[str, int], float]] = {}
        feat_anoms: dict[str, np.ndarray] = {}

        for var_name in all_feat_vars:
            if var_name not in ds_hist.data_vars:
                raise KeyError(f"Required variable {var_name!r} missing from dataset")
            m_map, s_map = self._fit_monthly_climatology(ds_hist, var_name, unit_ids)
            feat_mean[var_name] = m_map
            feat_std[var_name] = s_map

        # Store training-period climatology and target metadata on self during fit()
        self._target_var = target_var
        self._target_phys_var = phys_target
        self._lead_months = int(lead_months)
        self._fit_end_date = cutoff.date()
        self._target_clim_mean = tgt_mean
        self._target_clim_std = tgt_std
        self._feature_clim_mean = feat_mean
        self._feature_clim_std = feat_std
        self._unit_meta = unit_meta

        extra_subs = sorted(
            {str(m["subregion"]) for m in unit_meta.values()} - set(CANONICAL_SUBREGIONS)
        )
        self._subregion_order = CANONICAL_SUBREGIONS + tuple(extra_subs)

        for var_name in all_feat_vars:
            feat_anoms[var_name] = self._standardize_variable_using_fitted_clim(
                ds_hist, var_name, unit_ids
            )

        # Build supervised (t_issue -> t_target) pairs strictly where target_time <= fit_end_date
        ts_to_idx = {ts: idx for idx, ts in enumerate(times)}
        pairs: list[tuple[int, int]] = []
        for t_idx, ts in enumerate(times):
            target_ts = ts + pd.DateOffset(months=lead_months)
            if target_ts <= cutoff and target_ts in ts_to_idx:
                pairs.append((t_idx, ts_to_idx[target_ts]))

        if len(pairs) < 4:
            raise ValueError(
                f"Insufficient supervised pairs ({len(pairs)}) for lead_months={lead_months}"
            )

        return PreparedTrainingData(
            ds_train=ds_hist,
            times=times,
            unit_ids=unit_ids,
            target_anom=target_anom,
            feature_anoms=feat_anoms,
            supervised_pairs=pairs,
            target_clim_mean=tgt_mean,
            target_clim_std=tgt_std,
            feature_clim_mean=feat_mean,
            feature_clim_std=feat_std,
            unit_meta=unit_meta,
        )

    def _slice_prediction_context(
        self,
        ds_context: xr.Dataset,
        *,
        issuance_date: date | str,
        lead_months: int,
        unit_ids: Sequence[str] | None,
    ) -> tuple[xr.Dataset, int, date, date, list[str]]:
        """Slice ``ds_context`` strictly to ``time <= issuance_date`` and resolve target date."""
        self._require_fitted()
        if lead_months < 1:
            raise ValueError(f"lead_months must be >= 1, got {lead_months}")

        issue_ts = pd.Timestamp(issuance_date)
        ds_hist = ds_context.sel(time=slice(None, issue_ts)).load()
        if ds_hist.sizes["time"] < 1:
            raise ValueError(
                f"Context cube contains no observations on or before {issue_ts.date().isoformat()}"
            )

        hist_times = pd.DatetimeIndex(ds_hist.coords["time"].values)
        issue_idx = int(len(hist_times) - 1)
        resolved_ts = hist_times[issue_idx]
        resolved_date = resolved_ts.date()
        target_date = (resolved_ts + pd.DateOffset(months=lead_months)).date()

        available_units = [str(u) for u in ds_hist.coords["unit_id"].values]
        if unit_ids is None:
            resolved_units = available_units
        else:
            resolved_units = [str(u) for u in unit_ids]
            missing = [u for u in resolved_units if u not in available_units]
            if missing:
                raise KeyError(f"Requested unit_ids not found in cube: {missing}")

        return ds_hist, issue_idx, resolved_date, target_date, resolved_units

    def _subregion_onehot(self, subregion: str) -> list[float]:
        return [1.0 if subregion == s else 0.0 for s in self._subregion_order]

    @staticmethod
    def _month_sin_cos(month: int) -> tuple[float, float]:
        angle = 2.0 * math.pi * (month - 1) / 12.0
        return math.sin(angle), math.cos(angle)

    @staticmethod
    def _lag_value(arr_2d: np.ndarray, t_idx: int, u_idx: int, lag: int) -> float:
        """Read ``arr_2d[max(0, t_idx - lag), u_idx]``, returning ``0.0`` if non-finite."""
        idx = max(0, t_idx - lag)
        val = float(arr_2d[idx, u_idx])
        return val if math.isfinite(val) else 0.0

    def _build_forecast(
        self,
        *,
        issuance_date: date,
        target_date: date,
        lead_months: int,
        unit_id: str,
        point_pred: float,
        pred_std: float,
        available_modalities: Sequence[str],
        kg: PhysicalKnowledgeGraph | None = None,
        extra_flags: Sequence[str] = (),
        physics_context: Mapping[str, float] | None = None,
    ) -> ExpertForecast:
        """Construct a validated, physics-checked Phase 1 ``ExpertForecast``."""
        safe_pred = float(point_pred) if math.isfinite(point_pred) else 0.0
        safe_std = max(MIN_PRED_STD, float(pred_std)) if math.isfinite(pred_std) else 1.0

        flags: list[str] = list(extra_flags)
        if kg is not None:
            clim_mean = self._target_clim_mean.get((unit_id, target_date.month))
            clim_std = self._target_clim_std.get((unit_id, target_date.month))
            kg_flags = kg.validate_prediction_physics(
                self._target_var,
                safe_pred,
                clim_mean=clim_mean,
                clim_std=clim_std,
                context=physics_context,
            )
            flags.extend(kg_flags)

        deduped_flags = list(dict.fromkeys(flags))
        modalities = list(dict.fromkeys(available_modalities)) or ["climatology_prior"]

        return ExpertForecast(
            expert_name=self.name,
            pathway_type=self.pathway_type,
            issuance_date=issuance_date,
            target_date=target_date,
            lead_months=lead_months,
            unit_id=unit_id,
            target_variable=self._target_var,
            point_pred=round(safe_pred, 6),
            pred_std=round(safe_std, 6),
            available_modalities=modalities,
            physics_flags=deduped_flags,
        )

    @abstractmethod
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
    ) -> BaseExpert:
        """Fit expert strictly on timestamps ``<= fit_end_date``."""

    @abstractmethod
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
        """Emit stateless probabilistic forecasts strictly from ``time <= issuance_date``."""


__all__ = [
    "BaseExpert",
    "CANONICAL_SUBREGIONS",
    "MIN_PRED_STD",
    "PreparedTrainingData",
    "TARGET_TO_PHYSICAL",
    "month_to_season",
    "resolve_source_availability",
]
