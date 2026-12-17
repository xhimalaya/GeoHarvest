"""Upstream sensor quality-control neuron using hard physical bounds and coherence QC.

Isolation Forest is strictly confined to upstream raw sensor/station coherence QC and NEVER
alters, clips, or suppresses physically valid extreme climate anomalies.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import xarray as xr
from sklearn.ensemble import IsolationForest

from geoharvest_ai.contracts.schemas import NeuronInput, NeuronOutput
from geoharvest_ai.data.cube import CORE_VARIABLES, open_cube_zarr_v3
from geoharvest_ai.neurons.base import BaseNeuron
from geoharvest_ai.neurons.registry import register_neuron

PHYSICAL_BOUNDS: dict[str, tuple[float | None, float | None]] = {
    "snow_cover_pct": (0.0, 100.0),
    "rh_pct": (0.0, 100.0),
    "cloud_fraction": (0.0, 1.0),
    "ndsi": (-1.0, 1.0),
    "precip_mm": (0.0, None),
    "wind_ms": (0.0, None),
    "solar_rad_wm2": (0.0, None),
    "air_temp_c": (-65.0, 55.0),
    "lst_c": (-75.0, 70.0),
}

_LAPSE_RATE_C_PER_KM = 6.5
_MIN_HISTORY_SAMPLES = 24


def _find_hard_bound_violations(ds_slice: xr.Dataset, unit_id: str) -> list[str]:
    """Return all variables violating hard physical bounds for ``unit_id`` at a single timestamp."""
    violations: list[str] = []
    for var_name, (low, high) in PHYSICAL_BOUNDS.items():
        if var_name not in ds_slice.data_vars:
            continue
        val = float(ds_slice[var_name].sel(unit_id=unit_id).item())
        if np.isnan(val):
            continue
        if (low is not None and val < low) or (high is not None and val > high):
            violations.append(var_name)
    return violations


def _build_hard_bound_valid_mask(ds_hist: xr.Dataset) -> np.ndarray:
    """Return boolean mask of shape (time, unit_id) marking rows free of hard-bound violations."""
    n_time = ds_hist.sizes["time"]
    n_units = ds_hist.sizes["unit_id"]
    valid = np.ones((n_time, n_units), dtype=bool)
    for var_name, (low, high) in PHYSICAL_BOUNDS.items():
        if var_name not in ds_hist.data_vars:
            continue
        arr = ds_hist[var_name].to_numpy().astype(np.float64, copy=False)
        finite = np.isfinite(arr)
        if low is not None:
            valid &= ~finite | (arr >= low)
        if high is not None:
            valid &= ~finite | (arr <= high)
    return valid


def _compute_coherence_features(
    ds_hist: xr.Dataset,
    train_end_idx: int,
) -> tuple[np.ndarray, list[str]]:
    """Compute physical coherence residual features of shape ``(time, unit_id, 3)``.

    Features (fit strictly using timestamps ``< issuance_date``, i.e. ``[:train_end_idx]``):
      0. ``air_temp_c - lst_c`` surface-air thermal coupling residual
      1. Lapse-adjusted ``air_temp_c`` deviation from same-subregion peer elevation-band median
      2. Temperature-radiation residual from linear fit ``air_temp_c ~ solar_rad_wm2`` on history
    """
    unit_ids = [str(u) for u in ds_hist.coords["unit_id"].values]
    subregions = [str(s) for s in ds_hist.coords["subregion"].values]
    elev_low = ds_hist.coords["elev_low_m"].to_numpy().astype(np.float64)
    elev_high = ds_hist.coords["elev_high_m"].to_numpy().astype(np.float64)
    elev_mid_km = 0.5 * (elev_low + elev_high) / 1000.0

    air_temp = ds_hist["air_temp_c"].to_numpy().astype(np.float64)
    lst = ds_hist["lst_c"].to_numpy().astype(np.float64)
    solar = ds_hist["solar_rad_wm2"].to_numpy().astype(np.float64)

    n_time, n_units = air_temp.shape
    features = np.full((n_time, n_units, 3), np.nan, dtype=np.float64)

    # Feature 0: air_temp_c - lst_c
    features[:, :, 0] = air_temp - lst

    # Feature 1: lapse-adjusted deviation from same-subregion median (robust to 1 faulty band)
    lapse_adj_temp = air_temp + _LAPSE_RATE_C_PER_KM * (elev_mid_km[None, :] - 3.5)
    subregion_groups: dict[str, list[int]] = {}
    for idx, sub in enumerate(subregions):
        subregion_groups.setdefault(sub, []).append(idx)

    for indices in subregion_groups.values():
        group_vals = lapse_adj_temp[:, indices]
        has_any_finite = np.any(np.isfinite(group_vals), axis=1)
        group_median = np.full((n_time, 1), np.nan, dtype=np.float64)
        if bool(np.any(has_any_finite)):
            group_median[has_any_finite, 0] = np.nanmedian(group_vals[has_any_finite], axis=1)
        for local_pos, unit_idx in enumerate(indices):
            features[:, unit_idx, 1] = group_vals[:, local_pos] - group_median[:, 0]

    # Feature 2: air_temp_c residual vs. solar_rad_wm2 fit strictly on train timestamps (< issuance)
    bound_valid = _build_hard_bound_valid_mask(ds_hist)
    for j in range(n_units):
        x_hist = solar[:train_end_idx, j]
        y_hist = air_temp[:train_end_idx, j]
        mask = bound_valid[:train_end_idx, j] & np.isfinite(x_hist) & np.isfinite(y_hist)
        if int(np.sum(mask)) >= 2 and float(np.std(x_hist[mask])) > 1e-6:
            x_m = x_hist[mask]
            y_m = y_hist[mask]
            x_mean = float(np.mean(x_m))
            y_mean = float(np.mean(y_m))
            slope = float(np.sum((x_m - x_mean) * (y_m - y_mean)) / np.sum((x_m - x_mean) ** 2))
            intercept = y_mean - slope * x_mean
        else:
            slope = 0.0
            intercept = float(np.nanmean(y_hist)) if np.any(np.isfinite(y_hist)) else 0.0
        features[:, j, 2] = air_temp[:, j] - (slope * solar[:, j] + intercept)

    return features, unit_ids


@register_neuron
class SensorQCNeuron(BaseNeuron):
    """Two-stage upstream sensor QC neuron (hard bounds + cross-variable coherence IsolationForest).

    Strictly slices the input cube to ``time <= issuance_date`` and fits ``IsolationForest`` only
    on historical timestamps ``< issuance_date`` using cross-variable physical residual features.
    """

    name = "sensor_qc"
    version = "1.0.0"
    required_vars = (
        "snow_cover_pct",
        "lst_c",
        "air_temp_c",
        "precip_mm",
        "solar_rad_wm2",
        "wind_ms",
        "rh_pct",
        "ndsi",
        "cloud_fraction",
    )

    def __init__(self, *, contamination: float = 0.02, random_state: int = 42) -> None:
        if not (0.0 < contamination < 0.5):
            raise ValueError(f"contamination must be in (0.0, 0.5), got {contamination}")
        self._contamination = float(contamination)
        self._random_state = int(random_state)

    def run(self, inp: NeuronInput) -> NeuronOutput:
        """Run deterministic, anti-leakage upstream sensor QC for ``inp.issuance_date``."""
        issue_ts = pd.Timestamp(inp.issuance_date)

        ds = open_cube_zarr_v3(inp.cube_path)
        try:
            # STRICT ANTI-LEAKAGE: immediately discard all timestamps > issuance_date.
            ds_hist = ds.sel(time=slice(None, issue_ts)).load()
        finally:
            ds.close()

        if ds_hist.sizes["time"] < 1:
            raise ValueError(
                f"Cube contains no observations on or before issuance_date={inp.issuance_date}"
            )

        hist_times = pd.DatetimeIndex(ds_hist.coords["time"].values)
        # Resolve to the latest available monthly cube timestamp <= issuance_date
        # (handles both month-start dates like 2019-02-01 and mid-month dates like 2019-02-15
        # without ever bleeding future monthly timestamps).
        issue_idx = int(len(hist_times) - 1)
        resolved_ts = hist_times[issue_idx]
        issue_slice = ds_hist.isel(time=issue_idx)

        coherence_feats, cube_unit_ids = _compute_coherence_features(
            ds_hist, train_end_idx=issue_idx
        )
        cube_unit_to_idx = {uid: idx for idx, uid in enumerate(cube_unit_ids)}
        bound_valid = _build_hard_bound_valid_mask(ds_hist)

        requested_ids = [u.unit_id for u in inp.spatial_units]
        missing_requested = [uid for uid in requested_ids if uid not in cube_unit_to_idx]
        if missing_requested:
            raise KeyError(f"Requested spatial units not found in cube: {missing_requested}")

        values_by_unit: dict[str, float | None] = {}
        uncertainty_by_unit: dict[str, float] = {}
        quality_score_by_unit: dict[str, float] = {}
        missing_fraction_by_unit: dict[str, float] = {}
        flagged_units: list[str] = []
        hard_bound_violations: dict[str, list[str]] = {}
        coherence_flags: list[str] = []
        coherence_scores: dict[str, float | None] = {}

        for uid in requested_ids:
            u_idx = cube_unit_to_idx[uid]

            # Missingness across all core variables at issuance_date
            n_missing = sum(
                1
                for var_name in CORE_VARIABLES
                if np.isnan(float(issue_slice[var_name].sel(unit_id=uid).item()))
            )
            missing_frac = float(n_missing / len(CORE_VARIABLES))
            missing_fraction_by_unit[uid] = missing_frac

            # Stage 1: Hard physical bounds check
            violations = _find_hard_bound_violations(issue_slice, uid)
            if violations:
                hard_bound_violations[uid] = violations

            # Stage 2: Cross-variable coherence IsolationForest strictly fit on time < issuance_date
            coherence_flagged = False
            decision_score: float | None = None
            current_vec = coherence_feats[issue_idx, u_idx, :]

            if issue_idx >= _MIN_HISTORY_SAMPLES and bool(np.all(np.isfinite(current_vec))):
                hist_vecs = coherence_feats[:issue_idx, u_idx, :]
                valid_hist = bound_valid[:issue_idx, u_idx] & np.all(np.isfinite(hist_vecs), axis=1)
                train_x = hist_vecs[valid_hist]
                if len(train_x) >= _MIN_HISTORY_SAMPLES:
                    # Robust scaling strictly from historical training window (< issuance_date)
                    med = np.median(train_x, axis=0)
                    mad = np.median(np.abs(train_x - med), axis=0)
                    scale = np.where(mad > 1e-6, 1.4826 * mad, 1.0)
                    train_scaled = (train_x - med) / scale
                    curr_scaled = ((current_vec - med) / scale).reshape(1, -1)

                    iso = IsolationForest(
                        contamination=self._contamination,
                        random_state=self._random_state,
                    )
                    iso.fit(train_scaled)
                    pred = int(iso.predict(curr_scaled)[0])
                    decision_score = float(iso.decision_function(curr_scaled)[0])

                    # Require a genuine cross-variable physical incoherence (not minor 1D weather)
                    max_abs_z = float(np.max(np.abs(curr_scaled[0])))
                    if pred == -1 and max_abs_z >= 4.0:
                        coherence_flagged = True
                        coherence_flags.append(uid)

            coherence_scores[uid] = decision_score

            # Compute bounded quality score in [0.0, 1.0] without altering raw climate anomalies
            score = max(0.0, min(1.0, 1.0 - 0.5 * missing_frac))
            if violations:
                score = min(score, 0.1)
            if coherence_flagged:
                score = min(score, 0.2)

            if violations or coherence_flagged:
                flagged_units.append(uid)

            quality_score_by_unit[uid] = round(score, 6)
            values_by_unit[uid] = round(score, 6)
            uncertainty_by_unit[uid] = round(1.0 - score, 6)

        return NeuronOutput(
            neuron_name=self.name,
            version=self.version,
            variable="sensor_qc_quality",
            values_by_unit=values_by_unit,
            uncertainty_by_unit=uncertainty_by_unit,
            quality_score_by_unit=quality_score_by_unit,
            missing_fraction_by_unit=missing_fraction_by_unit,
            flagged_units=flagged_units,
            metadata={
                "issuance_date": inp.issuance_date.isoformat(),
                "resolved_cube_date": resolved_ts.date().isoformat(),
                "n_history_timestamps": issue_idx,
                "hard_bound_violations": hard_bound_violations,
                "coherence_flags": coherence_flags,
                "coherence_scores": coherence_scores,
                "upstream_qc_only": True,
            },
        )


__all__ = ["PHYSICAL_BOUNDS", "SensorQCNeuron"]
