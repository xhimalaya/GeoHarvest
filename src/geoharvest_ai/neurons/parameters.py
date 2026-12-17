"""Stateless domain parameter neurons registered for GeoHarvest AI Phase 2+ pathways.

Every neuron slices strictly to ``time <= inp.issuance_date`` (resolving to the latest available
monthly timestamp without future-month bleed) and maintains zero mutable state across calls.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import xarray as xr

from geoharvest_ai.contracts.schemas import NeuronInput, NeuronOutput
from geoharvest_ai.data.cube import open_cube_zarr_v3
from geoharvest_ai.neurons.base import BaseNeuron
from geoharvest_ai.neurons.registry import register_neuron


def _load_causal_history(inp: NeuronInput) -> tuple[xr.Dataset, int, pd.Timestamp]:
    """Open cube and slice strictly to ``time <= inp.issuance_date``."""
    issue_ts = pd.Timestamp(inp.issuance_date)
    ds = open_cube_zarr_v3(inp.cube_path)
    try:
        ds_hist = ds.sel(time=slice(None, issue_ts)).load()
    finally:
        ds.close()

    if ds_hist.sizes["time"] < 1:
        raise ValueError(
            f"Cube contains no observations on or before issuance_date={inp.issuance_date}"
        )

    hist_times = pd.DatetimeIndex(ds_hist.coords["time"].values)
    issue_idx = int(len(hist_times) - 1)
    resolved_ts = hist_times[issue_idx]

    available_units = {str(u) for u in ds_hist.coords["unit_id"].values}
    missing_units = [u.unit_id for u in inp.spatial_units if u.unit_id not in available_units]
    if missing_units:
        raise KeyError(f"Requested spatial units not found in cube: {missing_units}")

    return ds_hist, issue_idx, resolved_ts


def _finite_std_or_default(series: np.ndarray, default: float = 0.25) -> float:
    """Compute sample standard deviation on finite elements, returning ``default`` if < 3 points."""
    finite = series[np.isfinite(series)]
    if len(finite) < 3:
        return default
    std = float(np.std(finite, ddof=1))
    return max(0.05, round(std, 6)) if np.isfinite(std) else default


@register_neuron
class ThermodynamicStateNeuron(BaseNeuron):
    """Computes a degree-day / radiative-thermal surface forcing index strictly at ``t <= t0``."""

    name = "thermodynamic_state"
    version = "1.0.0"
    required_vars = ("air_temp_c", "lst_c", "solar_rad_wm2", "soil_moisture")

    def run(self, inp: NeuronInput) -> NeuronOutput:
        """Compute per-unit thermodynamic forcing index without temporal leakage."""
        ds_hist, issue_idx, resolved_ts = _load_causal_history(inp)

        values_by_unit: dict[str, float | None] = {}
        uncertainty_by_unit: dict[str, float] = {}
        quality_score_by_unit: dict[str, float] = {}
        missing_fraction_by_unit: dict[str, float] = {}
        degree_day_by_unit: dict[str, float | None] = {}

        for unit in inp.spatial_units:
            uid = unit.unit_id
            air = ds_hist["air_temp_c"].sel(unit_id=uid).to_numpy().astype(np.float64)
            lst = ds_hist["lst_c"].sel(unit_id=uid).to_numpy().astype(np.float64)
            solar = ds_hist["solar_rad_wm2"].sel(unit_id=uid).to_numpy().astype(np.float64)
            sm = ds_hist["soil_moisture"].sel(unit_id=uid).to_numpy().astype(np.float64)

            cur_vals = (air[issue_idx], lst[issue_idx], solar[issue_idx], sm[issue_idx])
            n_missing = sum(1 for v in cur_vals if not np.isfinite(v))
            missing_frac = float(n_missing / len(self.required_vars))
            missing_fraction_by_unit[uid] = missing_frac

            pos_dd_series = np.maximum(0.0, air)
            idx_series = (
                0.45 * (air / 15.0)
                + 0.25 * (pos_dd_series / 15.0)
                + 0.20 * ((solar - 200.0) / 80.0)
                + 0.15 * ((lst - air) / 5.0)
                - 0.20 * (sm - 0.20)
            )
            cur_val = float(idx_series[issue_idx])
            if np.isfinite(cur_val):
                values_by_unit[uid] = round(cur_val, 6)
                degree_day_by_unit[uid] = round(float(pos_dd_series[issue_idx]), 4)
            else:
                values_by_unit[uid] = None
                degree_day_by_unit[uid] = None

            uncertainty_by_unit[uid] = _finite_std_or_default(idx_series[: issue_idx + 1])
            quality_score_by_unit[uid] = round(max(0.0, min(1.0, 1.0 - missing_frac)), 6)

        return NeuronOutput(
            neuron_name=self.name,
            version=self.version,
            variable="thermodynamic_forcing_index",
            values_by_unit=values_by_unit,
            uncertainty_by_unit=uncertainty_by_unit,
            quality_score_by_unit=quality_score_by_unit,
            missing_fraction_by_unit=missing_fraction_by_unit,
            flagged_units=[],
            metadata={
                "issuance_date": inp.issuance_date.isoformat(),
                "resolved_cube_date": resolved_ts.date().isoformat(),
                "positive_degree_day_c": degree_day_by_unit,
            },
        )


@register_neuron
class AtmosphericTeleconnectionNeuron(BaseNeuron):
    """Computes a synoptic Western Disturbance & moisture composite strictly at ``t <= t0``."""

    name = "atmospheric_teleconnection"
    version = "1.0.0"
    required_vars = ("wd_index", "nao_index", "enso_index", "precip_mm", "rh_pct", "wind_ms")

    def run(self, inp: NeuronInput) -> NeuronOutput:
        """Compute per-unit atmospheric synoptic/teleconnection composite without leakage."""
        ds_hist, issue_idx, resolved_ts = _load_causal_history(inp)

        values_by_unit: dict[str, float | None] = {}
        uncertainty_by_unit: dict[str, float] = {}
        quality_score_by_unit: dict[str, float] = {}
        missing_fraction_by_unit: dict[str, float] = {}

        for unit in inp.spatial_units:
            uid = unit.unit_id
            wd = ds_hist["wd_index"].sel(unit_id=uid).to_numpy().astype(np.float64)
            nao = ds_hist["nao_index"].sel(unit_id=uid).to_numpy().astype(np.float64)
            enso = ds_hist["enso_index"].sel(unit_id=uid).to_numpy().astype(np.float64)
            precip = ds_hist["precip_mm"].sel(unit_id=uid).to_numpy().astype(np.float64)
            rh = ds_hist["rh_pct"].sel(unit_id=uid).to_numpy().astype(np.float64)
            wind = ds_hist["wind_ms"].sel(unit_id=uid).to_numpy().astype(np.float64)

            cur_vals = (
                wd[issue_idx],
                nao[issue_idx],
                enso[issue_idx],
                precip[issue_idx],
                rh[issue_idx],
                wind[issue_idx],
            )
            n_missing = sum(1 for v in cur_vals if not np.isfinite(v))
            missing_frac = float(n_missing / len(self.required_vars))
            missing_fraction_by_unit[uid] = missing_frac

            wd_lag1 = np.empty_like(wd)
            wd_lag1[0] = wd[0]
            if len(wd) > 1:
                wd_lag1[1:] = wd[:-1]

            comp_series = (
                0.40 * wd
                + 0.20 * wd_lag1
                + 0.20 * ((precip - 25.0) / 30.0)
                + 0.10 * ((rh - 40.0) / 25.0)
                + 0.10 * nao
                - 0.05 * enso
                - 0.05 * ((wind - 4.5) / 3.0)
            )
            cur_val = float(comp_series[issue_idx])
            values_by_unit[uid] = round(cur_val, 6) if np.isfinite(cur_val) else None
            uncertainty_by_unit[uid] = _finite_std_or_default(comp_series[: issue_idx + 1])
            quality_score_by_unit[uid] = round(max(0.0, min(1.0, 1.0 - missing_frac)), 6)

        return NeuronOutput(
            neuron_name=self.name,
            version=self.version,
            variable="atmospheric_synoptic_composite",
            values_by_unit=values_by_unit,
            uncertainty_by_unit=uncertainty_by_unit,
            quality_score_by_unit=quality_score_by_unit,
            missing_fraction_by_unit=missing_fraction_by_unit,
            flagged_units=[],
            metadata={
                "issuance_date": inp.issuance_date.isoformat(),
                "resolved_cube_date": resolved_ts.date().isoformat(),
            },
        )


@register_neuron
class CryosphereOpticalSARNeuron(BaseNeuron):
    """Cloud-aware optical NDSI + microwave SAR cryosphere state neuron strictly at ``t <= t0``."""

    name = "cryosphere_optical_sar"
    version = "1.0.0"
    required_vars = ("ndsi", "sar_wet_snow", "snow_cover_pct", "cloud_fraction")

    def __init__(self, *, cloud_occlusion_threshold: float = 0.8) -> None:
        if not (0.0 < cloud_occlusion_threshold <= 1.0):
            raise ValueError(
                f"cloud_occlusion_threshold must be in (0, 1], got {cloud_occlusion_threshold}"
            )
        self._cloud_threshold = float(cloud_occlusion_threshold)

    def run(self, inp: NeuronInput) -> NeuronOutput:
        """Fuse optical NDSI and SAR wet-snow state with graceful cloud-occlusion fallback."""
        ds_hist, issue_idx, resolved_ts = _load_causal_history(inp)

        values_by_unit: dict[str, float | None] = {}
        uncertainty_by_unit: dict[str, float] = {}
        quality_score_by_unit: dict[str, float] = {}
        missing_fraction_by_unit: dict[str, float] = {}
        optical_occluded_by_unit: dict[str, bool] = {}
        active_modality_by_unit: dict[str, str] = {}

        for unit in inp.spatial_units:
            uid = unit.unit_id
            ndsi_arr = ds_hist["ndsi"].sel(unit_id=uid).to_numpy().astype(np.float64)
            sar_arr = ds_hist["sar_wet_snow"].sel(unit_id=uid).to_numpy().astype(np.float64)
            snow_arr = ds_hist["snow_cover_pct"].sel(unit_id=uid).to_numpy().astype(np.float64)
            cloud_arr = ds_hist["cloud_fraction"].sel(unit_id=uid).to_numpy().astype(np.float64)

            ndsi_val = float(ndsi_arr[issue_idx])
            sar_val = float(sar_arr[issue_idx])
            snow_val = float(snow_arr[issue_idx])
            cloud_val = float(cloud_arr[issue_idx])

            cur_vals = (ndsi_val, sar_val, snow_val, cloud_val)
            n_missing = sum(1 for v in cur_vals if not np.isfinite(v))
            missing_frac = float(n_missing / len(self.required_vars))
            missing_fraction_by_unit[uid] = missing_frac

            optical_occluded = (not np.isfinite(ndsi_val)) or (
                np.isfinite(cloud_val) and cloud_val > self._cloud_threshold
            )
            optical_occluded_by_unit[uid] = optical_occluded

            if not optical_occluded and np.isfinite(snow_val) and np.isfinite(sar_val):
                # Clear-sky multi-modal fusion: optical NDSI + fractional snow + SAR
                ndsi_norm = float(np.clip((ndsi_val + 0.25) / 1.15, 0.0, 1.0))
                fused = 0.50 * ndsi_norm + 0.35 * (snow_val / 100.0) + 0.15 * sar_val
                cloud_penalty = 0.12 * cloud_val if np.isfinite(cloud_val) else 0.05
                quality = max(0.75, min(1.0, 1.0 - cloud_penalty))
                uncertainty = 0.08 + 0.10 * (cloud_val if np.isfinite(cloud_val) else 0.2)
                active_modality_by_unit[uid] = "optical_and_sar"
                values_by_unit[uid] = round(float(fused), 6)
            else:
                # Optical occluded: seamless fallback to all-weather SAR + latest finite snow prior
                prior_snow_vals = snow_arr[: issue_idx + 1]
                finite_prior = prior_snow_vals[np.isfinite(prior_snow_vals)]
                prior_snow_norm = (
                    float(finite_prior[-1]) / 100.0 if len(finite_prior) > 0 else np.nan
                )
                if np.isfinite(sar_val) and np.isfinite(prior_snow_norm):
                    fused = 0.55 * sar_val + 0.45 * prior_snow_norm
                    values_by_unit[uid] = round(float(fused), 6)
                    active_modality_by_unit[uid] = "sar_plus_prior_fallback"
                elif np.isfinite(sar_val):
                    values_by_unit[uid] = round(float(sar_val), 6)
                    active_modality_by_unit[uid] = "sar_only_fallback"
                elif np.isfinite(prior_snow_norm):
                    values_by_unit[uid] = round(float(prior_snow_norm), 6)
                    active_modality_by_unit[uid] = "prior_only_fallback"
                else:
                    values_by_unit[uid] = None
                    active_modality_by_unit[uid] = "unavailable"

                quality = max(0.35, min(0.68, 0.65 - 0.30 * missing_frac))
                uncertainty = 0.32 + 0.15 * missing_frac

            quality_score_by_unit[uid] = round(float(quality), 6)
            uncertainty_by_unit[uid] = round(float(uncertainty), 6)

        any_occluded = any(optical_occluded_by_unit.values())
        return NeuronOutput(
            neuron_name=self.name,
            version=self.version,
            variable="cryosphere_snow_state_index",
            values_by_unit=values_by_unit,
            uncertainty_by_unit=uncertainty_by_unit,
            quality_score_by_unit=quality_score_by_unit,
            missing_fraction_by_unit=missing_fraction_by_unit,
            flagged_units=[],
            metadata={
                "issuance_date": inp.issuance_date.isoformat(),
                "resolved_cube_date": resolved_ts.date().isoformat(),
                "optical_occluded": any_occluded,
                "optical_occluded_by_unit": optical_occluded_by_unit,
                "active_modality_by_unit": active_modality_by_unit,
                "cloud_occlusion_threshold": self._cloud_threshold,
            },
        )


__all__ = [
    "AtmosphericTeleconnectionNeuron",
    "CryosphereOpticalSARNeuron",
    "ThermodynamicStateNeuron",
]
